"""
Leitor e escritor de PGN em Python puro (licença MIT).

Cobre o formato padrão usado em transmissões do Lichess, exportações de partidas e revisão:
- Cabeçalhos Seven Tag Roster (`Event`, `Site`, `Date`, `Round`, `White`, `Black`, `Result`)
  e cabeçalhos extras como `[SetUp "1"]` + `[FEN "..."]` quando a partida não sai da posição inicial;
- Comentários entre chaves `{ ... }` (ex.: `{ [%clk 0:03:00] }` ou notas da câmera) e de fim de linha `; ...`;
- Anotações de relógio, avaliação e setas (`node.clock()`, `node.eval()`, `node.arrows()`);
- Variantes entre parênteses `( ... )`, NAGs (`$1`, `$2`...) e múltiplas partidas seguidas no mesmo arquivo.
"""
from __future__ import annotations

from collections import OrderedDict
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator, TextIO
from weakref import WeakKeyDictionary

from .core import SQUARE_NAMES, STARTING_FEN, WHITE, Board, Color, Move, parse_square

if TYPE_CHECKING:
    from .engine import PovScore

SEVEN_TAG_ROSTER = ("Event", "Site", "Date", "Round", "White", "Black", "Result")
_RESULTADOS = {"1-0", "0-1", "1/2-1/2", "*"}

# Códigos NAG mais usados
NAG_NULL, NAG_GOOD_MOVE, NAG_MISTAKE, NAG_BRILLIANT_MOVE, NAG_BLUNDER, NAG_SPECULATIVE_MOVE, NAG_DUBIOUS_MOVE = range(7)
NAG_FORCED_MOVE, NAG_SINGULAR_MOVE, NAG_WORST_MOVE, NAG_DRAWISH_POSITION, NAG_QUIET_POSITION, NAG_ACTIVE_POSITION = range(7, 13)
NAG_UNCLEAR_POSITION, NAG_WHITE_SLIGHT_ADVANTAGE, NAG_BLACK_SLIGHT_ADVANTAGE = 13, 14, 15
NAG_WHITE_MODERATE_ADVANTAGE, NAG_BLACK_MODERATE_ADVANTAGE = 16, 17
NAG_WHITE_DECISIVE_ADVANTAGE, NAG_BLACK_DECISIVE_ADVANTAGE = 18, 19
NAG_WHITE_ZUGZWANG, NAG_BLACK_ZUGZWANG = 22, 23
NAG_NOVELTY = 146
_NAG_DE_SINAL = {"!": 1, "?": 2, "!!": 3, "??": 4, "!?": 5, "?!": 6}

_RE_TAG = re.compile(r'^\[\s*([A-Za-z0-9_]+)\s+"((?:\\.|[^"\\])*)"\s*\]\s*$')
_RE_TAG_NA_LINHA = re.compile(r'\[\s*([A-Za-z0-9_]+)\s+"((?:\\.|[^"\\])*)"\s*\]')

_RE_TOKEN = re.compile(
    r"""
    \{([^}]*)\}                      | # 1: comentário { ... }
    ;([^\n\r]*)                      | # 2: comentário ; até o fim da linha
    (\()                             | # 3: início de variante
    (\))                             | # 4: fim de variante
    (\$[0-9]+)                       | # 5: código NAG ($1, $20...)
    (1-0|0-1|1/2-1/2|\*)             | # 6: marcador de resultado
    ([0-9]+\.(?:\.\.)?|[0-9]+\.\.\.) | # 7: número do lance (1. ou 1...)
    ([^\s{}();]+)                      # 8: lance em SAN
    """,
    re.VERBOSE,
)


def _escapar_tag(valor: str) -> str:
    return str(valor).replace("\\", "\\\\").replace('"', '\\"')


def _desescapar_tag(valor: str) -> str:
    return valor.replace('\\"', '"').replace("\\\\", "\\")


def _quebrar_linhas_pgn(tokens: list[str], largura: int = 80) -> str:
    """Junta os tokens do texto da partida respeitando o limite clássico de 80 colunas do PGN."""
    linhas: list[str] = []
    atual = ""

    for tok in tokens:
        if not atual:
            atual = tok
        elif len(atual) + 1 + len(tok) <= largura:
            atual += " " + tok
        else:
            linhas.append(atual)
            atual = tok

    if atual:
        linhas.append(atual)
    return "\n".join(linhas)


# ---------- Árvore da partida: Headers, GameNode, ChildNode, Game ----------

class Headers(OrderedDict):
    """Cabeçalhos ordenados da partida, já inicializados com os 7 campos obrigatórios do PGN."""

    def __init__(self, dados: dict[str, str] | None = None):
        super().__init__()
        self["Event"] = "?"
        self["Site"] = "?"
        self["Date"] = "????.??.??"
        self["Round"] = "?"
        self["White"] = "?"
        self["Black"] = "?"
        self["Result"] = "*"

        if dados:
            for k, v in dados.items():
                self[k] = v

    def is_chess960(self) -> bool:
        return self.get("Variant", "").lower().replace(" ", "") in ("chess960", "fischerandom", "fischerrandom", "960")

    def board(self) -> Board:
        """A posição inicial que os cabeçalhos descrevem."""
        return Board(self.get("FEN") or STARTING_FEN, chess960=self.is_chess960())


# ---------- Anotações dentro do comentário: [%clk], [%emt], [%eval], [%csl], [%cal] ----------

_CORES_SETA = {"G": "green", "R": "red", "Y": "yellow", "B": "blue"}


@dataclass(frozen=True)
class Arrow:
    """Seta de `tail` até `head`; se forem iguais, é uma casa marcada."""
    tail: int
    head: int
    color: str = "green"

    def pgn(self) -> str:
        letra = next(k for k, v in _CORES_SETA.items() if v == self.color)
        fim = "" if self.tail == self.head else SQUARE_NAMES[self.head]
        return f"{letra}{SQUARE_NAMES[self.tail]}{fim}"


def _re_anotacao(nome: str) -> "re.Pattern[str]":
    return re.compile(r"\s*\[%" + nome + r"\s+([^\]]*)\]")


def _ler_tempo(texto: str) -> float | None:
    m = re.fullmatch(r"(-?)(\d+):(\d+):(\d+(?:\.\d+)?)", texto.strip())
    if not m:
        return None
    return (-1 if m[1] else 1) * (int(m[2]) * 3600 + int(m[3]) * 60 + float(m[4]))


def _texto_tempo(segundos: float) -> str:
    milis = round(max(0.0, segundos) * 1000)
    h, resto = divmod(milis, 3_600_000)
    m, resto = divmod(resto, 60_000)
    fracao = f".{resto % 1000:03d}".rstrip("0") if resto % 1000 else ""
    return f"{h}:{m:02d}:{resto // 1000:02d}{fracao}"


class GameNode:
    """Um ponto da partida: a raiz (`Game`) ou a posição logo após um lance (`ChildNode`)."""

    def __init__(self) -> None:
        self.parent: GameNode | None = None
        self.move: Move | None = None
        self.variations: list[ChildNode] = []
        self.comments: list[str] = []
        self.starting_comment: str = ""
        self.nags: set[int] = set()
        self._board_cache: Board | None = None

    @property
    def comment(self) -> str:
        return " ".join(self.comments)

    @comment.setter
    def comment(self, texto: str) -> None:
        self.comments = [texto] if texto else []

    def board(self) -> Board:
        if self._board_cache is not None:
            return self._board_cache.copy()

        # Se não tiver cache (nós montados manualmente com add_variation), reconstrói subindo até a raiz
        caminho: list[Move] = []
        no: GameNode | None = self
        while no is not None and no.parent is not None:
            if no.move is not None:
                caminho.append(no.move)
            no = no.parent

        b = no._tabuleiro_inicial() if isinstance(no, Game) else Board()
        for mv in reversed(caminho):
            b.push(mv)
        return b

    def add_variation(
        self,
        move: Move,
        *,
        comment: str = "",
        starting_comment: str = "",
        nags: Iterable[int] = (),
    ) -> "ChildNode":
        filho = ChildNode(self, move, comment=comment, starting_comment=starting_comment, nags=nags)
        self.variations.append(filho)
        return filho

    def _anotar(self, nome: str, texto: str | None) -> None:
        """Troca (ou tira) a anotação `[%nome ...]`, sem mexer no resto do comentário."""
        limpo = _re_anotacao(nome).sub("", self.comment).strip()
        self.comment = " ".join(x for x in (f"[%{nome} {texto}]" if texto is not None else "", limpo) if x)

    def _anotacao(self, nome: str) -> str | None:
        m = _re_anotacao(nome).search(self.comment)
        return m[1] if m else None

    def clock(self) -> float | None:
        """Segundos que restavam no relógio (`[%clk 0:03:00]`) de quem fez este lance."""
        texto = self._anotacao("clk")
        return None if texto is None else _ler_tempo(texto)

    def set_clock(self, seconds: float | None) -> None:
        self._anotar("clk", None if seconds is None else _texto_tempo(seconds))

    def emt(self) -> float | None:
        """Segundos gastos neste lance (`[%emt 0:00:05]`)."""
        texto = self._anotacao("emt")
        return None if texto is None else _ler_tempo(texto)

    def set_emt(self, seconds: float | None) -> None:
        self._anotar("emt", None if seconds is None else _texto_tempo(seconds))

    def eval(self) -> "PovScore | None":
        """Avaliação da posição (`[%eval 0.25]` ou `[%eval #-3]`)."""
        from .engine import Cp, Mate, PovScore
        m = re.match(r"\s*(?:#([+-]?\d+)|([+-]?\d*\.?\d+))", self._anotacao("eval") or "")
        if not m:
            return None
        brancas = Mate(int(m[1])) if m[1] else Cp(round(float(m[2]) * 100))
        vez = self.turn()
        return PovScore(brancas if vez == WHITE else -brancas, vez)

    def eval_depth(self) -> int | None:
        m = re.search(r",\s*(\d+)", self._anotacao("eval") or "")
        return int(m[1]) if m else None

    def set_eval(self, score: "PovScore | None", depth: int | None = None) -> None:
        if score is None:
            self._anotar("eval", None)
            return
        b = score.white()
        texto = f"#{b.mate()}" if b.is_mate() else f"{b.score() / 100:.2f}"
        self._anotar("eval", texto + (f",{depth}" if depth is not None else ""))

    def arrows(self) -> list[Arrow]:
        """Setas e casas coloridas (`[%cal Ge2e4]`, `[%csl Rd5]`)."""
        saida = []
        for nome, lista in re.findall(r"\[%(csl|cal)\s+([^\]]*)\]", self.comment):
            for t in lista.split(","):
                t = t.strip()
                if len(t) != (3 if nome == "csl" else 5) or t[0] not in _CORES_SETA:
                    continue
                try:
                    saida.append(Arrow(parse_square(t[1:3]), parse_square(t[-2:]), _CORES_SETA[t[0]]))
                except ValueError:
                    continue
        return saida

    def set_arrows(self, arrows: Iterable["Arrow | tuple[int, int]"]) -> None:
        setas = [a if isinstance(a, Arrow) else Arrow(*a) for a in arrows]
        self._anotar("cal", ",".join(a.pgn() for a in setas if a.tail != a.head) or None)
        self._anotar("csl", ",".join(a.pgn() for a in setas if a.tail == a.head) or None)

    # ---------- Lugar na árvore ----------

    def ply(self) -> int:
        return self.board().ply()

    def turn(self) -> Color:
        return self.board().turn

    def game(self) -> "Game":
        raiz = self.root()
        if not isinstance(raiz, Game):
            raise ValueError("este nó não pertence a uma partida")
        return raiz

    def _indice(self, variation: "int | Move | GameNode") -> int:
        for i, filho in enumerate(self.variations):
            if i == variation if isinstance(variation, int) else filho is variation or filho.move == variation:
                return i
        raise KeyError(variation)

    def variation(self, variation: "int | Move | GameNode") -> "ChildNode":
        return self.variations[self._indice(variation)]

    __getitem__ = variation

    def has_variation(self, variation: "int | Move | GameNode") -> bool:
        try:
            self._indice(variation)
        except KeyError:
            return False
        return True

    __contains__ = has_variation

    def promote_to_main(self, variation: "int | Move | GameNode") -> None:
        self.variations.insert(0, self.variations.pop(self._indice(variation)))

    def promote(self, variation: "int | Move | GameNode") -> None:
        i = self._indice(variation)
        if i > 0:
            self.variations[i - 1], self.variations[i] = self.variations[i], self.variations[i - 1]

    def demote(self, variation: "int | Move | GameNode") -> None:
        i = self._indice(variation)
        if i + 1 < len(self.variations):
            self.variations[i + 1], self.variations[i] = self.variations[i], self.variations[i + 1]

    def remove_variation(self, variation: "int | Move | GameNode") -> None:
        del self.variations[self._indice(variation)]

    def is_main_variation(self) -> bool:
        return self.parent is None or self.parent.variations[0] is self

    def is_mainline(self) -> bool:
        no: GameNode = self
        while no.parent is not None:
            if not no.is_main_variation():
                return False
            no = no.parent
        return True

    def starts_variation(self) -> bool:
        return self.parent is not None and not self.is_main_variation()

    def add_line(self, moves: Iterable[Move], *, comment: str = "", starting_comment: str = "", nags: Iterable[int] = ()) -> "GameNode":
        """Acrescenta uma sequência de lances; comentário e NAGs vão no último. Devolve o último nó."""
        no: GameNode = self
        for i, m in enumerate(moves):
            no = no.add_variation(m, starting_comment=starting_comment if i == 0 else "")
        if comment:
            no.comments.append(comment)
        no.nags.update(nags)
        return no

    def add_main_variation(self, move: Move, *, comment: str = "", nags: Iterable[int] = ()) -> "ChildNode":
        filho = self.add_variation(move, comment=comment, nags=nags)
        self.variations.insert(0, self.variations.pop())
        return filho

    def next(self) -> "ChildNode | None":
        return self.variations[0] if self.variations else None

    def is_end(self) -> bool:
        return not self.variations

    def end(self) -> "GameNode":
        no: GameNode = self
        while no.variations:
            no = no.variations[0]
        return no

    def root(self) -> "GameNode":
        no: GameNode = self
        while no.parent is not None:
            no = no.parent
        return no

    def mainline(self) -> Iterator["ChildNode"]:
        no: GameNode = self
        while no.variations:
            principal = no.variations[0]
            yield principal
            no = principal

    def mainline_moves(self) -> Iterator[Move]:
        for no in self.mainline():
            yield no.move


class ChildNode(GameNode):
    def __init__(
        self,
        parent: GameNode,
        move: Move,
        *,
        comment: str = "",
        starting_comment: str = "",
        nags: Iterable[int] = (),
    ) -> None:
        super().__init__()
        self.parent = parent
        self.move: Move = move
        if comment:
            self.comments = [comment]
        self.starting_comment = starting_comment
        self.nags = set(nags)

    def san(self) -> str:
        return self.parent.board().san(self.move)

    def uci(self) -> str:
        return self.parent.board().uci(self.move)


class Game(GameNode):
    """Partida completa em PGN (cabeçalhos + árvore de lances + lista de erros de leitura, se houver)."""

    def __init__(self, headers: dict[str, str] | None = None) -> None:
        super().__init__()
        self.headers: Headers = Headers(headers)
        self.errors: list[Exception] = []

    def _tabuleiro_inicial(self) -> Board:
        return self.headers.board()

    def board(self) -> Board:
        return self._tabuleiro_inicial()

    @classmethod
    def from_board(cls, board: Board) -> "Game":
        """Partida com a posição inicial, os lances e o resultado de um tabuleiro."""
        jogo = cls()
        jogo.setup(board.root())
        jogo.add_line(board.move_stack)
        jogo.headers["Result"] = board.result()
        return jogo

    def setup(self, board: Board | str) -> None:
        """Configura posição inicial customizada gravando `[SetUp "1"]` e `[FEN "..."]`."""
        b = Board(board) if isinstance(board, str) else board.copy(stack=False)
        fen = b.fen()

        if fen == STARTING_FEN:
            self.headers.pop("SetUp", None)
            self.headers.pop("FEN", None)
        else:
            self.headers["SetUp"] = "1"
            self.headers["FEN"] = fen
        if b.chess960:
            self.headers["Variant"] = "Chess960"

    def accept(self, visitor: "BaseVisitor") -> Any:
        """Percorre a partida chamando os métodos do visitante; devolve `visitor.result()`."""
        visitor.begin_game()
        visitor.begin_headers()
        for tag in SEVEN_TAG_ROSTER:
            visitor.visit_header(tag, self.headers.get(tag, "*" if tag == "Result" else "?"))
        for tag, valor in self.headers.items():
            if tag not in SEVEN_TAG_ROSTER:
                visitor.visit_header(tag, valor)
        visitor.end_headers()

        try:
            board = self._tabuleiro_inicial()
        except ValueError as e:
            self.errors.append(e)
            board = Board()
        for c in self.comments:
            visitor.visit_comment(c)

        # Pilha em vez de recursão: partidas longas passariam do limite do Python
        pilha: list[Callable[[], None]] = [lambda: self._visitar_filhos(self, board, visitor, pilha)]
        while pilha:
            pilha.pop()()

        visitor.visit_result(self.headers.get("Result", "*"))
        visitor.end_game()
        return visitor.result()

    @staticmethod
    def _visitar_filhos(no: GameNode, board: Board, visitor: "BaseVisitor", pilha: list) -> None:
        if not no.variations:
            return

        def lance(filho: ChildNode) -> Board:
            if filho.starting_comment:
                visitor.visit_comment(filho.starting_comment)
            visitor.visit_move(board, filho.move)
            for nag in sorted(filho.nags):
                visitor.visit_nag(nag)
            for c in filho.comments:
                visitor.visit_comment(c)
            depois = board.copy(stack=False)
            depois.push(filho.move)
            return depois

        def alternativa(filho: ChildNode) -> None:
            visitor.begin_variation()
            depois = lance(filho)
            pilha.append(visitor.end_variation)
            pilha.append(lambda: Game._visitar_filhos(filho, depois, visitor, pilha))

        principal, *outras = no.variations
        depois = lance(principal)
        pilha.append(lambda: Game._visitar_filhos(principal, depois, visitor, pilha))
        for filho in reversed(outras):
            pilha.append(lambda filho=filho: alternativa(filho))

    def __str__(self) -> str:
        return self.accept(StringExporter())


# ---------- Visitantes e escrita ----------

class BaseVisitor:
    """Herde e troque só o que interessa. `board` em `visit_move` é a posição antes do lance."""

    def begin_game(self) -> None: ...
    def begin_headers(self) -> None: ...
    def visit_header(self, tagname: str, tagvalue: str) -> None: ...
    def end_headers(self) -> None: ...
    def visit_move(self, board: Board, move: Move) -> None: ...
    def visit_comment(self, comment: str) -> None: ...
    def visit_nag(self, nag: int) -> None: ...
    def begin_variation(self) -> None: ...
    def end_variation(self) -> None: ...
    def visit_result(self, result: str) -> None: ...
    def end_game(self) -> None: ...

    def result(self) -> Any:
        return True


class StringExporter(BaseVisitor):
    """Escreve a partida em PGN. `columns=None` deixa os lances em uma linha só."""

    def __init__(self, *, columns: int | None = 80, headers: bool = True, comments: bool = True, variations: bool = True):
        self.columns, self.headers, self.comments, self.variations = columns, headers, comments, variations
        self.begin_game()

    def begin_game(self) -> None:
        self._cabecalhos: list[str] = []
        self._tokens: list[str] = []
        self._numerar = True                # o próximo lance precisa do número, mesmo se for das pretas
        self._abrir = ""
        self._fora = 0                      # dentro de variante que não será escrita

    def visit_header(self, tagname: str, tagvalue: str) -> None:
        if self.headers:
            self._cabecalhos.append(f'[{tagname} "{_escapar_tag(tagvalue)}"]')

    def _por(self, token: str) -> None:
        self._tokens.append(self._abrir + token)
        self._abrir = ""

    def visit_move(self, board: Board, move: Move) -> None:
        if self._fora:
            return
        if board.turn == WHITE:
            self._por(f"{board.fullmove_number}.")
        elif self._numerar:
            self._por(f"{board.fullmove_number}...")
        self._por(board.san(move))
        self._numerar = False

    def visit_comment(self, comment: str) -> None:
        if self.comments and not self._fora:
            self._por(f"{{ {comment.replace('}', ')')} }}")      # "}" fecharia o comentário antes da hora
            self._numerar = True

    def visit_nag(self, nag: int) -> None:
        if self.comments and not self._fora:
            self._por(f"${nag}")

    def begin_variation(self) -> None:
        if self._fora or not self.variations:
            self._fora += 1
        else:
            self._abrir += "("
            self._numerar = True

    def end_variation(self) -> None:
        if self._fora:
            self._fora -= 1
        else:
            self._tokens[-1] += ")"
            self._numerar = True

    def visit_result(self, result: str) -> None:
        self._por(result if result in _RESULTADOS else "*")

    def result(self) -> str:
        corpo = _quebrar_linhas_pgn(self._tokens, self.columns) if self.columns else " ".join(self._tokens)
        return "\n".join(self._cabecalhos) + "\n\n" + corpo if self._cabecalhos else corpo

    __str__ = result


class FileExporter(StringExporter):
    """Como `StringExporter`, mas escreve em um arquivo aberto, com uma linha em branco entre partidas."""

    def __init__(self, handle: TextIO, **opcoes):
        self.handle = handle
        super().__init__(**opcoes)

    def result(self) -> int:
        return self.handle.write(super().result() + "\n\n")


# ---------- Leitor de stream PGN (`read_game`) ----------

class _Varredura:
    """Acompanha comentários e variantes linha a linha, para saber onde a partida termina."""

    def __init__(self) -> None:
        self.em_comentario = False
        self.nivel = 0
        self.ultimo = ""                    # último texto fora de comentário

    def linha(self, texto: str) -> None:
        fora = []
        for pedaco in re.split(r"([{};()])", texto):
            if self.em_comentario:
                self.em_comentario = pedaco != "}"
            elif pedaco == "{":
                self.em_comentario = True
            elif pedaco == ";":
                break
            elif pedaco == "(":
                self.nivel += 1
                fora.append("(")
            elif pedaco == ")":
                self.nivel = max(0, self.nivel - 1)
                fora.append(")")
            else:
                fora.append(pedaco)
        palavras = " ".join(fora).split()
        if palavras:
            self.ultimo = palavras[-1]

    def acabou(self) -> bool:
        return not self.em_comentario and self.nivel == 0 and self.ultimo in _RESULTADOS


# Linha lida a mais de um arquivo que não volta atrás (entrada padrão, por exemplo)
_devolvidas: "WeakKeyDictionary[Any, str]" = WeakKeyDictionary()


def _ler_bruto(handle: TextIO) -> tuple["OrderedDict[str, str]", str] | None:
    """Cabeçalhos e texto dos lances da próxima partida, sem interpretar os lances."""
    tags: OrderedDict[str, str] = OrderedDict()
    linhas: list[str] = []
    achou = False
    varredura = _Varredura()

    while True:
        try:
            pos = handle.tell()
        except (AttributeError, OSError):
            pos = None
        linha = _devolvidas.pop(handle, None) if pos is None else None
        if linha is None:
            linha = handle.readline()
        if linha == "":
            break
        if not achou and linha.startswith("\ufeff"):
            linha = linha[1:]
        limpa = linha.strip()

        # Linha em branco ou diretiva '%'
        if not limpa or limpa.startswith("%"):
            if linhas:
                linhas.append("\n")
            continue

        if limpa.startswith("[") and not varredura.em_comentario:
            pares = _RE_TAG_NA_LINHA.findall(limpa)
            if pares and not _RE_TAG_NA_LINHA.sub("", limpa).strip():
                # Cabeçalho depois dos lances, ou repetido, já é da próxima partida
                if linhas or pares[0][0] in tags:
                    if pos is None:
                        _devolvidas[handle] = linha
                    else:
                        handle.seek(pos)
                    break
                achou = True
                tags.update((k, _desescapar_tag(v)) for k, v in pares)
                continue

        achou = True
        linhas.append(linha)
        varredura.linha(linha)
        if varredura.acabou():
            break

    return (tags, "".join(linhas)) if achou else None


def read_headers(handle: TextIO) -> Headers | None:
    """Só os cabeçalhos da próxima partida (bem mais rápido que `read_game`); None no fim."""
    bruto = _ler_bruto(handle)
    return None if bruto is None else Headers(bruto[0])


def skip_game(handle: TextIO) -> bool:
    """Pula uma partida; False no fim do arquivo."""
    return _ler_bruto(handle) is not None


def read_game(handle: TextIO, *, Visitor: Callable[[], BaseVisitor] | None = None) -> Any:
    """Lê a próxima partida de um arquivo ou `io.StringIO`; devolve `None` no fim.

    Com `Visitor`, devolve o resultado de `game.accept(Visitor())` em vez da partida.
    """
    bruto = _ler_bruto(handle)
    if bruto is None:
        return None

    jogo = Game(bruto[0])
    try:
        board = jogo._tabuleiro_inicial()
    except ValueError as e:
        jogo.errors.append(e)
    else:
        _interpretar_lances(jogo, board, bruto[1])
    return jogo if Visitor is None else jogo.accept(Visitor())


def _interpretar_lances(jogo: Game, board_inicial: Board, texto: str) -> None:
    no: GameNode = jogo
    board = board_inicial.copy(stack=False)

    # Quando entra numa variante `(`, empilhamos onde a linha anterior parou para voltar no `)`
    pilha_variantes: list[tuple[GameNode, Board]] = []
    comentarios_inicio_var: list[str] = []
    acabou_de_abrir_var = False

    for match in _RE_TOKEN.finditer(texto):
        c_chave, c_linha, abre_par, fecha_par, nag_tok, res_tok, num_tok, san_tok = match.groups()

        if c_chave is not None or c_linha is not None:
            bruto = c_chave if c_chave is not None else c_linha
            comentario = bruto.replace("\r\n", " ").replace("\n", " ").strip()
            if acabou_de_abrir_var:
                comentarios_inicio_var.append(comentario)
            else:
                no.comments.append(comentario)
            continue

        if abre_par is not None:
            if no.parent is None:
                pilha_variantes.append((no, board.copy(stack=False)))
            else:
                pilha_variantes.append((no, board.copy(stack=False)))
                no = no.parent
                board = no.board()
                acabou_de_abrir_var = True
            continue

        if fecha_par is not None:
            comentarios_inicio_var.clear()
            acabou_de_abrir_var = False
            if pilha_variantes:
                no, board = pilha_variantes.pop()
            continue

        if nag_tok is not None:
            try:
                no.nags.add(int(nag_tok[1:]))
            except ValueError:
                pass
            continue

        if res_tok is not None:
            if not pilha_variantes:
                if jogo.headers.get("Result") in (None, "*", "?"):
                    jogo.headers["Result"] = res_tok
                break
            continue

        if num_tok is not None:
            continue

        if san_tok is not None:
            tok = san_tok.strip()

            # Caso o número do lance venha colado sem espaço (ex.: "1.e4" ou "14...Nxd5")
            colado = re.match(r"^[0-9]+\.(?:\.\.)?(.*)$", tok)
            if colado:
                tok = colado.group(1).strip()
            if not tok or tok in ("e.p.", "ep"):
                continue

            # "Nf3!?" ou "!?" solto: vira NAG
            sinal = re.search(r"[!?]+$", tok)
            nag = _NAG_DE_SINAL.get(sinal[0]) if sinal else None
            if sinal and sinal[0] == tok:
                if nag:
                    no.nags.add(nag)
                continue

            if tok in _RESULTADOS:
                if not pilha_variantes:
                    if jogo.headers.get("Result") in (None, "*", "?"):
                        jogo.headers["Result"] = tok
                    break
                continue

            try:
                mv = board.parse_san(tok)
            except ValueError as e:
                jogo.errors.append(e)
                if pilha_variantes:
                    continue
                break

            comentario_abertura = " ".join(comentarios_inicio_var) if comentarios_inicio_var else ""
            comentarios_inicio_var.clear()
            acabou_de_abrir_var = False

            board.push(mv)
            filho = no.add_variation(mv, starting_comment=comentario_abertura, nags=(nag,) if nag else ())
            filho._board_cache = board.copy(stack=False)
            no = filho

"""
Leitor e escritor de PGN em Python puro (licença MIT).

Cobre o formato padrão usado em transmissões do Lichess, exportações de partidas e revisão:
- Cabeçalhos Seven Tag Roster (`Event`, `Site`, `Date`, `Round`, `White`, `Black`, `Result`)
  e cabeçalhos extras como `[SetUp "1"]` + `[FEN "..."]` quando a partida não sai da posição inicial;
- Comentários entre chaves `{ ... }` (ex.: `{ [%clk 0:03:00] }` ou notas da câmera) e de fim de linha `; ...`;
- Variantes entre parênteses `( ... )`, NAGs (`$1`, `$2`...) e múltiplas partidas seguidas no mesmo arquivo.
"""
from __future__ import annotations

from collections import OrderedDict
import re
from typing import Iterable, Iterator, TextIO

from .core import STARTING_FEN, WHITE, Board, Move

SEVEN_TAG_ROSTER = ("Event", "Site", "Date", "Round", "White", "Black", "Result")
_RESULTADOS = {"1-0", "0-1", "1/2-1/2", "*"}

_RE_TAG = re.compile(r'^\[\s*([A-Za-z0-9_]+)\s+"((?:\\.|[^"\\])*)"\s*\]\s*$')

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


class Game(GameNode):
    """Partida completa em PGN (cabeçalhos + árvore de lances + lista de erros de leitura, se houver)."""

    def __init__(self, headers: dict[str, str] | None = None) -> None:
        super().__init__()
        self.headers: Headers = Headers(headers)
        self.errors: list[Exception] = []

    def _tabuleiro_inicial(self) -> Board:
        fen = self.headers.get("FEN")
        return Board(fen) if fen else Board()

    def board(self) -> Board:
        return self._tabuleiro_inicial()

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

    def _formatar_cabecalhos(self) -> list[str]:
        linhas: list[str] = []
        ja_escritos: set[str] = set()

        for tag in SEVEN_TAG_ROSTER:
            padrao = "*" if tag == "Result" else "?"
            linhas.append(f'[{tag} "{_escapar_tag(self.headers.get(tag, padrao))}"]')
            ja_escritos.add(tag)

        for tag, val in self.headers.items():
            if tag not in ja_escritos:
                linhas.append(f'[{tag} "{_escapar_tag(val)}"]')

        return linhas

    def _formatar_lances(self, no: GameNode, board: Board, repetir_numero: bool = False) -> list[str]:
        if not no.variations:
            return []

        tokens: list[str] = []
        principal = no.variations[0]

        if principal.starting_comment:
            tokens.append(f"{{ {principal.starting_comment} }}")

        if board.turn == WHITE:
            tokens.append(f"{board.fullmove_number}.")
        elif repetir_numero:
            tokens.append(f"{board.fullmove_number}...")

        depois = board.copy(stack=False)
        tokens.append(depois.san_and_push(principal.move))

        for nag in sorted(principal.nags):
            tokens.append(f"${nag}")

        interrompeu_fluxo = False
        for comentario in principal.comments:
            tokens.append(f"{{ {comentario} }}")
            interrompeu_fluxo = True

        # Variantes alternativas saem da mesma posição `board` (antes do lance principal)
        for alternativa in no.variations[1:]:
            sub: list[str] = []
            if alternativa.starting_comment:
                sub.append(f"{{ {alternativa.starting_comment} }}")

            sub.append(f"{board.fullmove_number}." if board.turn == WHITE else f"{board.fullmove_number}...")

            b_alt = board.copy(stack=False)
            sub.append(b_alt.san_and_push(alternativa.move))

            for nag in sorted(alternativa.nags):
                sub.append(f"${nag}")

            teve_comentario = False
            for comentario in alternativa.comments:
                sub.append(f"{{ {comentario} }}")
                teve_comentario = True

            sub.extend(self._formatar_lances(alternativa, b_alt, repetir_numero=teve_comentario))
            tokens.append("(" + " ".join(sub) + ")")
            interrompeu_fluxo = True

        tokens.extend(self._formatar_lances(principal, depois, repetir_numero=interrompeu_fluxo))
        return tokens

    def __str__(self) -> str:
        cabecalhos = self._formatar_cabecalhos()
        tokens: list[str] = [f"{{ {c} }}" for c in self.comments]

        try:
            b = self._tabuleiro_inicial()
        except ValueError as e:
            self.errors.append(e)
            b = Board()

        precisa_num = (b.turn != WHITE) or bool(self.comments)
        tokens.extend(self._formatar_lances(self, b, repetir_numero=precisa_num))

        res = self.headers.get("Result", "*")
        tokens.append(res if res in _RESULTADOS else "*")

        corpo = _quebrar_linhas_pgn(tokens, largura=80)
        return "\n".join(cabecalhos) + "\n\n" + corpo if cabecalhos else corpo


# ---------- Leitor de stream PGN (`read_game`) ----------

def _chaves_abertas(linhas: list[str]) -> int:
    abertas = 0
    for ch in "".join(linhas):
        if ch == "{" and abertas == 0:
            abertas = 1
        elif ch == "}" and abertas == 1:
            abertas = 0
    return abertas


def _parenteses_abertos_fora_de_comentario(texto: str) -> int:
    em_chave = False
    em_ponto_virgula = False
    nivel = 0

    for ch in texto:
        if em_chave:
            if ch == "}":
                em_chave = False
            continue
        if em_ponto_virgula:
            if ch in ("\n", "\r"):
                em_ponto_virgula = False
            continue

        if ch == "{":
            em_chave = True
        elif ch == ";":
            em_ponto_virgula = True
        elif ch == "(":
            nivel += 1
        elif ch == ")":
            nivel = max(0, nivel - 1)

    return nivel


def _termina_com_resultado(texto: str) -> bool:
    sem_comentarios = re.sub(r"\{[^}]*\}|;[^\n\r]*", " ", texto).strip()
    if not sem_comentarios:
        return False
    return sem_comentarios.rsplit(None, 1)[-1] in _RESULTADOS


def read_game(handle: TextIO) -> Game | None:
    """Lê a próxima partida de um arquivo ou `io.StringIO`; devolve `None` no fim do stream."""
    tags: OrderedDict[str, str] = OrderedDict()
    achou_conteudo = False
    lendo_tags = False
    linhas_lances: list[str] = []

    while True:
        pos = handle.tell() if hasattr(handle, "tell") else None
        linha = handle.readline()
        if linha == "":
            break

        if not achou_conteudo and linha.startswith("\ufeff"):
            linha = linha[1:]

        limpa = linha.strip()

        # Linhas em branco ou diretivas '%' de início de linha PGN
        if not limpa or limpa.startswith("%"):
            if achou_conteudo and not lendo_tags and linhas_lances:
                linhas_lances.append("\n")
            continue

        # Bloco inicial de cabeçalhos [Tag "Valor"]
        if limpa.startswith("[") and not linhas_lances:
            m = _RE_TAG.match(limpa)
            if m:
                achou_conteudo = True
                lendo_tags = True
                tags[m.group(1)] = _desescapar_tag(m.group(2))
                continue

        # Se já estamos nos lances e aparece uma nova tag fora de '{...}', começou a próxima partida!
        if limpa.startswith("[") and linhas_lances and _chaves_abertas(linhas_lances) == 0:
            if _RE_TAG.match(limpa):
                if pos is not None:
                    handle.seek(pos)
                break

        achou_conteudo = True
        lendo_tags = False
        linhas_lances.append(linha)

        # Assim que um resultado ('1-0', '0-1', '1/2-1/2', '*') fecha a linha principal, encerramos esta partida
        texto_acumulado = "".join(linhas_lances)
        if (
            _chaves_abertas(linhas_lances) == 0
            and _parenteses_abertos_fora_de_comentario(texto_acumulado) == 0
            and _termina_com_resultado(texto_acumulado)
        ):
            break

    if not achou_conteudo:
        return None

    jogo = Game()
    for k, v in tags.items():
        jogo.headers[k] = v

    try:
        board = jogo._tabuleiro_inicial()
    except ValueError as e:
        jogo.errors.append(e)
        return jogo

    _interpretar_lances(jogo, board, "".join(linhas_lances))
    return jogo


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
            if not tok:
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
            filho = no.add_variation(mv, starting_comment=comentario_abertura)
            filho._board_cache = board.copy(stack=False)
            no = filho

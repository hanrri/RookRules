"""
Motor próprio de regras de xadrez em Python puro (licença MIT, zero dependências externas).

Escrito para substituir o python-chess (GPL) nos projetos do ecossistema RookHub mantendo a
mesma convenção de índices e nomes de métodos:

- Casas de 0 (a1) a 63 (h8): `casa = (fileira << 3) | coluna`.
- Grade interna de 64 inteiros: `0` = vazia, `+1..+6` = peça branca, `-1..-6` = peça preta.
- Raios e saltos pré-calculados na carga do módulo, evitando contas de coordenada no laço quente.
- Validação de legalidade fazendo e desfazendo o lance direto na lista `_grid` (sem copiar Board),
  o que deixa o Perft rápido e garante zero vazamento em casos chatos como a cravada horizontal
  dupla do en passant.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum
from typing import Callable, Iterable, Iterator, Mapping

from . import bits
from .bits import BB_ALL, BB_EMPTY, BB_RANKS, BB_SQUARES

__version__ = "0.2.0"


# ---------- Cores, peças e casas ----------

Color = bool
WHITE: Color = True
BLACK: Color = False
COLORS = [WHITE, BLACK]

PieceType = int
PAWN: PieceType = 1
KNIGHT: PieceType = 2
BISHOP: PieceType = 3
ROOK: PieceType = 4
QUEEN: PieceType = 5
KING: PieceType = 6

PIECE_TYPES = [PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING]
PIECE_SYMBOLS = [None, "p", "n", "b", "r", "q", "k"]
PIECE_NAMES = [None, "pawn", "knight", "bishop", "rook", "queen", "king"]
COLOR_NAMES = ["black", "white"]
UNICODE_PIECE_SYMBOLS = {
    "K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙",
    "k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟",
}

FILE_NAMES = ["a", "b", "c", "d", "e", "f", "g", "h"]
RANK_NAMES = ["1", "2", "3", "4", "5", "6", "7", "8"]

STARTING_BOARD_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
STARTING_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

Square = int
SQUARES: list[Square] = list(range(64))
SQUARE_NAMES: list[str] = [f"{col}{fil}" for fil in RANK_NAMES for col in FILE_NAMES]

(
    A1, B1, C1, D1, E1, F1, G1, H1,
    A2, B2, C2, D2, E2, F2, G2, H2,
    A3, B3, C3, D3, E3, F3, G3, H3,
    A4, B4, C4, D4, E4, F4, G4, H4,
    A5, B5, C5, D5, E5, F5, G5, H5,
    A6, B6, C6, D6, E6, F6, G6, H6,
    A7, B7, C7, D7, E7, F7, G7, H7,
    A8, B8, C8, D8, E8, F8, G8, H8,
) = SQUARES

# Máscaras de bits das casas das torres (usadas para guardar direitos de roque num único int)
BB_A1, BB_H1 = BB_SQUARES[A1], BB_SQUARES[H1]
BB_A8, BB_H8 = BB_SQUARES[A8], BB_SQUARES[H8]

# Flags devolvidas por Board.status() quando um FEN tem posição ilegal
STATUS_VALID = 0
STATUS_NO_WHITE_KING = 1 << 0
STATUS_NO_BLACK_KING = 1 << 1
STATUS_TOO_MANY_KINGS = 1 << 2
STATUS_TOO_MANY_WHITE_PAWNS = 1 << 3
STATUS_TOO_MANY_BLACK_PAWNS = 1 << 4
STATUS_PAWNS_ON_BACKRANK = 1 << 5
STATUS_TOO_MANY_WHITE_PIECES = 1 << 6
STATUS_TOO_MANY_BLACK_PIECES = 1 << 7
STATUS_BAD_CASTLING_RIGHTS = 1 << 8
STATUS_INVALID_EP_SQUARE = 1 << 9
STATUS_OPPOSITE_CHECK = 1 << 10
STATUS_EMPTY = 1 << 11
STATUS_TOO_MANY_CHECKERS = 1 << 15
STATUS_IMPOSSIBLE_CHECK = 1 << 16


# Todos são ValueError: quem já captura ValueError continua funcionando
class InvalidMoveError(ValueError):
    """O texto não é um lance (UCI ou SAN malformado)."""


class IllegalMoveError(ValueError):
    """O lance está bem escrito, mas não é legal na posição."""


class AmbiguousMoveError(ValueError):
    """O SAN serve para mais de um lance legal."""


def piece_symbol(piece_type: PieceType) -> str:
    return PIECE_SYMBOLS[piece_type]


def piece_name(piece_type: PieceType) -> str:
    return PIECE_NAMES[piece_type]


def square(file_index: int, rank_index: int) -> Square:
    """Índice da casa (0..63) a partir da coluna (0..7, a..h) e da fileira (0..7, 1..8)."""
    return (rank_index << 3) | file_index


def square_file(sq: Square) -> int:
    return sq & 7


def square_rank(sq: Square) -> int:
    return sq >> 3


def square_name(sq: Square) -> str:
    return SQUARE_NAMES[sq]


def parse_square(name: str) -> Square:
    if not isinstance(name, str) or len(name) != 2:
        raise ValueError(f"casa inválida: {name!r}")

    f = ord(name[0]) - ord("a")
    r = ord(name[1]) - ord("1")
    if not (0 <= f < 8 and 0 <= r < 8):
        raise ValueError(f"casa inválida: {name!r}")

    return (r << 3) | f


def square_distance(a: Square, b: Square) -> int:
    return max(abs(square_file(a) - square_file(b)), abs(square_rank(a) - square_rank(b)))


# ---------- Tabelas geométricas pré-calculadas ----------

def _montar_tabelas_ataque():
    """Pré-calcula, para cada uma das 64 casas, os saltos de cavalo/rei e os raios de torre/bispo/dama.

    Cada raio guarda as casas em ordem do mais perto para o mais longe: assim basta parar no primeiro
    bloqueio (`if grid[t] != 0: break`).
    """
    saltos_cavalo = ((-2, -1), (-2, 1), (-1, -2), (-1, 2), (1, -2), (1, 2), (2, -1), (2, 1))
    saltos_rei = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
    dirs_retas = ((0, 1), (0, -1), (1, 0), (-1, 0))
    dirs_diags = ((1, 1), (1, -1), (-1, 1), (-1, -1))

    cavalo, rei = [], []
    raios_torre, raios_bispo, raios_dama = [], [], []

    for sq in SQUARES:
        f0, r0 = sq & 7, sq >> 3

        cavalo.append(tuple(
            (r0 + dr) << 3 | (f0 + df)
            for df, dr in saltos_cavalo
            if 0 <= f0 + df < 8 and 0 <= r0 + dr < 8
        ))

        rei.append(tuple(
            (r0 + dr) << 3 | (f0 + df)
            for df, dr in saltos_rei
            if 0 <= f0 + df < 8 and 0 <= r0 + dr < 8
        ))

        retas = []
        for df, dr in dirs_retas:
            raio, f, r = [], f0 + df, r0 + dr
            while 0 <= f < 8 and 0 <= r < 8:
                raio.append((r << 3) | f)
                f += df
                r += dr
            if raio:
                retas.append(tuple(raio))

        diags = []
        for df, dr in dirs_diags:
            raio, f, r = [], f0 + df, r0 + dr
            while 0 <= f < 8 and 0 <= r < 8:
                raio.append((r << 3) | f)
                f += df
                r += dr
            if raio:
                diags.append(tuple(raio))

        raios_torre.append(tuple(retas))
        raios_bispo.append(tuple(diags))
        raios_dama.append(tuple(retas + diags))

    return (
        tuple(cavalo),
        tuple(rei),
        tuple(raios_torre),
        tuple(raios_bispo),
        tuple(raios_dama),
    )


_DESTINOS_CAVALO, _DESTINOS_REI, _RAIOS_TORRE, _RAIOS_BISPO, _RAIOS_DAMA = _montar_tabelas_ataque()


# As mesmas tabelas como máscara; em BB_PAWN_ATTACKS o primeiro índice é a cor
BB_KNIGHT_ATTACKS = [sum(1 << t for t in casas) for casas in _DESTINOS_CAVALO]
BB_KING_ATTACKS = [sum(1 << t for t in casas) for casas in _DESTINOS_REI]
BB_PAWN_ATTACKS = [
    [sum(1 << t for t in casas if (t >> 3) == (sq >> 3) + passo and t & 7 != sq & 7) for sq, casas in enumerate(_DESTINOS_REI)]
    for passo in (-1, 1)
]


# ---------- Tipos básicos: Piece, Move, Outcome, SquareSet ----------

@dataclass(frozen=True)
class Piece:
    piece_type: PieceType
    color: Color

    def symbol(self) -> str:
        s = PIECE_SYMBOLS[self.piece_type]
        return s.upper() if self.color else s

    def __str__(self) -> str:
        return self.symbol()

    def unicode_symbol(self, *, invert_color: bool = False) -> str:
        s = self.symbol()
        return UNICODE_PIECE_SYMBOLS[s.swapcase() if invert_color else s]

    @classmethod
    def from_symbol(cls, symbol: str) -> "Piece":
        if not isinstance(symbol, str) or len(symbol) != 1:
            raise ValueError(f"símbolo de peça inválido: {symbol!r}")

        low = symbol.lower()
        if low not in PIECE_SYMBOLS[1:]:
            raise ValueError(f"símbolo de peça inválido: {symbol!r}")

        return cls(PIECE_SYMBOLS.index(low), symbol.isupper())


# Cache das 12 peças possíveis (evita instanciar Piece a cada consulta de casa)
_PECA_POR_CODIGO: dict[int, Piece] = {
    (pt if cor else -pt): Piece(pt, cor)
    for cor in (WHITE, BLACK)
    for pt in PIECE_TYPES
}
_SIMBOLO_PARA_CODIGO: dict[str, int] = {p.symbol(): cod for cod, p in _PECA_POR_CODIGO.items()}
_CODIGO_PARA_SIMBOLO: dict[int, str] = {cod: p.symbol() for cod, p in _PECA_POR_CODIGO.items()}


@dataclass(frozen=True)
class Move:
    from_square: Square
    to_square: Square
    promotion: PieceType | None = None
    drop: PieceType | None = None

    def uci(self) -> str:
        if self.from_square == self.to_square and self.promotion is None and self.drop is None:
            return "0000"
        promo = PIECE_SYMBOLS[self.promotion] if self.promotion else ""
        return f"{SQUARE_NAMES[self.from_square]}{SQUARE_NAMES[self.to_square]}{promo}"

    def __str__(self) -> str:
        return self.uci()

    def __bool__(self) -> bool:
        return not (
            self.from_square == 0
            and self.to_square == 0
            and self.promotion is None
            and self.drop is None
        )

    @classmethod
    def from_uci(cls, uci: str) -> "Move":
        if not isinstance(uci, str):
            raise InvalidMoveError(f"UCI inválido: {uci!r}")

        s = uci.strip()
        if s == "0000":
            return cls(0, 0)
        if len(s) not in (4, 5):
            raise InvalidMoveError(f"UCI inválido: {uci!r}")

        try:
            de, para = parse_square(s[0:2]), parse_square(s[2:4])
        except ValueError as e:
            raise InvalidMoveError(f"UCI inválido: {uci!r}") from e
        if de == para:
            raise InvalidMoveError(f"UCI inválido (origem == destino): {uci!r}")

        promo = None
        if len(s) == 5:
            ch = s[4].lower()
            if ch not in ("n", "b", "r", "q", "k"):
                raise InvalidMoveError(f"peça de promoção UCI inválida em {uci!r}")
            promo = PIECE_SYMBOLS.index(ch)

        return cls(de, para, promotion=promo)

    @classmethod
    def null(cls) -> "Move":
        return cls(0, 0)


class Termination(IntEnum):
    CHECKMATE = 1
    STALEMATE = 2
    INSUFFICIENT_MATERIAL = 3
    SEVENTYFIVE_MOVES = 4
    FIVEFOLD_REPETITION = 5
    FIFTY_MOVES = 6
    THREEFOLD_REPETITION = 7


@dataclass(frozen=True)
class Outcome:
    termination: Termination
    winner: Color | None

    def result(self) -> str:
        if self.winner is None:
            return "1/2-1/2"
        return "1-0" if self.winner == WHITE else "0-1"


def _mascara(casas) -> int:
    if hasattr(casas, "__int__"):
        return int(casas) & BB_ALL
    mascara = 0
    for sq in casas:
        mascara |= BB_SQUARES[sq]
    return mascara


class SquareSet:
    """Conjunto de casas guardado num inteiro de 64 bits (bitboard).

    Permite `len(tab.pieces(...))`, `if tab.attackers(...):`, `casa in conj` e operações de conjunto.
    """

    __slots__ = ("mask",)

    def __init__(self, squares: "int | SquareSet | Iterable[Square]" = 0):
        """Aceita uma máscara (int), outro SquareSet ou qualquer sequência de casas."""
        self.mask = _mascara(squares)

    def __iter__(self) -> Iterator[Square]:
        m = self.mask
        while m:
            lsb = m & -m
            yield lsb.bit_length() - 1
            m ^= lsb

    def __len__(self) -> int:
        return self.mask.bit_count()

    def __bool__(self) -> bool:
        return self.mask != 0

    def __contains__(self, sq: object) -> bool:
        if not isinstance(sq, int) or not (0 <= sq < 64):
            return False
        return bool(self.mask & (1 << sq))

    def __eq__(self, other: object) -> bool:
        if isinstance(other, SquareSet):
            return self.mask == other.mask
        if isinstance(other, int):
            return self.mask == other
        if isinstance(other, (set, frozenset)):
            return set(self) == other
        return NotImplemented

    def __int__(self) -> int:
        return self.mask

    def __index__(self) -> int:
        return self.mask

    def __reversed__(self) -> Iterator[Square]:
        return bits.scan_reversed(self.mask)

    def union(self, *outros) -> "SquareSet":
        m = self.mask
        for o in outros:
            m |= _mascara(o)
        return SquareSet(m)

    def intersection(self, *outros) -> "SquareSet":
        m = self.mask
        for o in outros:
            m &= _mascara(o)
        return SquareSet(m)

    def difference(self, *outros) -> "SquareSet":
        m = self.mask
        for o in outros:
            m &= ~_mascara(o)
        return SquareSet(m)

    def symmetric_difference(self, outro) -> "SquareSet":
        return SquareSet(self.mask ^ _mascara(outro))

    __or__ = __ror__ = union
    __and__ = __rand__ = intersection
    __xor__ = __rxor__ = symmetric_difference
    __sub__ = difference

    def __rsub__(self, outro) -> "SquareSet":
        return SquareSet(_mascara(outro) & ~self.mask)

    def __invert__(self) -> "SquareSet":
        return SquareSet(BB_ALL ^ self.mask)

    def __ior__(self, outro) -> "SquareSet":
        self.mask |= _mascara(outro)
        return self

    def __iand__(self, outro) -> "SquareSet":
        self.mask &= _mascara(outro)
        return self

    def __isub__(self, outro) -> "SquareSet":
        self.mask &= ~_mascara(outro)
        return self

    def __ixor__(self, outro) -> "SquareSet":
        self.mask ^= _mascara(outro)
        return self

    def update(self, *outros) -> None:
        self.mask = self.union(*outros).mask

    def isdisjoint(self, outro) -> bool:
        return not self.mask & _mascara(outro)

    def issubset(self, outro) -> bool:
        return not self.mask & ~_mascara(outro)

    def issuperset(self, outro) -> bool:
        return not _mascara(outro) & ~self.mask

    __le__, __ge__ = issubset, issuperset

    def copy(self) -> "SquareSet":
        return SquareSet(self.mask)

    def clear(self) -> None:
        self.mask = 0

    def remove(self, sq: Square) -> None:
        if sq not in self:
            raise KeyError(sq)
        self.mask ^= 1 << sq

    def pop(self) -> Square:
        if not self.mask:
            raise KeyError("pop em SquareSet vazio")
        sq = bits.lsb(self.mask)
        self.mask ^= 1 << sq
        return sq

    def mirror(self) -> "SquareSet":
        return SquareSet(bits.flip_vertical(self.mask))

    @classmethod
    def between(cls, a: Square, b: Square) -> "SquareSet":
        return cls(bits.between(a, b))

    @classmethod
    def ray(cls, a: Square, b: Square) -> "SquareSet":
        return cls(bits.ray(a, b))

    @classmethod
    def from_square(cls, sq: Square) -> "SquareSet":
        return cls(1 << sq)

    def add(self, sq: Square) -> None:
        if 0 <= sq < 64:
            self.mask |= 1 << sq

    def discard(self, sq: Square) -> None:
        if 0 <= sq < 64:
            self.mask &= ~(1 << sq)

    def tolist(self) -> list[Square]:
        return list(self)

    def __repr__(self) -> str:
        return f"SquareSet({[SQUARE_NAMES[q] for q in self]})"

    def __str__(self) -> str:
        return "\n".join(" ".join("1" if (r << 3 | f) in self else "." for f in range(8)) for r in range(7, -1, -1))


class LegalMoveGenerator:
    """Visão preguiçosa dos lances legais da posição atual (calcula uma vez e reaproveita até o próximo push/pop)."""

    __slots__ = ("_board", "_cache")

    def __init__(self, board: "Board"):
        self._board = board
        self._cache: list[Move] | None = None

    def _lista(self) -> list[Move]:
        if self._cache is None:
            self._cache = self._board._gerar_lances_legais()
        return self._cache

    def __iter__(self) -> Iterator[Move]:
        return iter(self._lista())

    def __len__(self) -> int:
        return len(self._lista())

    def __bool__(self) -> bool:
        return bool(self._lista())

    def __contains__(self, move: object) -> bool:
        return isinstance(move, Move) and move in self._lista()

    def count(self) -> int:
        return len(self._lista())

    def __repr__(self) -> str:
        sans = ", ".join(self._board.san(m) for m in self._lista())
        return f"<LegalMoveGenerator ({sans})>"


class PseudoLegalMoveGenerator(LegalMoveGenerator):
    """Como `LegalMoveGenerator`, mas inclui lances que deixam o próprio rei em xeque."""

    __slots__ = ()

    def _lista(self) -> list[Move]:
        if self._cache is None:
            b = self._board
            self._cache = [m for m in b._gerar_pseudo_legais() if not b.is_castling(m) or b._rei_seguro_apos(m)]
        return self._cache

    def __repr__(self) -> str:
        return f"<PseudoLegalMoveGenerator ({', '.join(m.uci() for m in self._lista())})>"


@dataclass
class _EstadoDesfazer:
    """Fotografia mínima do que mudou num `push()`, usada para restaurar tudo em O(1) no `pop()`."""
    move: Move
    casa_capturada: int
    codigo_capturado: int
    codigo_movido: int
    castling_rights: int
    ep_square: int | None
    halfmove_clock: int
    fullmove_number: int
    rei_branco: int
    rei_preto: int
    torre_de: int = -1
    torre_para: int = -1
    rei_para: int = -1          # no Chess960 o lance aponta para a torre, não para o destino do rei


def _fila_960(n: int) -> str:
    """Primeira fileira das brancas pela numeração de Scharnagl."""
    if not 0 <= n < 960:
        raise ValueError(f"posição de Chess960 deve ir de 0 a 959: {n!r}")
    fila: list[str | None] = [None] * 8
    n, resto = divmod(n, 4)
    fila[2 * resto + 1] = "B"                    # bispo das casas claras
    n, resto = divmod(n, 4)
    fila[2 * resto] = "B"                        # bispo das casas escuras
    cavalos, dama = divmod(n, 6)
    livres = [i for i in range(8) if fila[i] is None]
    fila[livres.pop(dama)] = "Q"
    pares = [(a, b) for a in range(5) for b in range(a + 1, 5)]
    for i in pares[cavalos]:
        fila[livres[i]] = "N"
    for peca, i in zip("RKR", [i for i in range(8) if fila[i] is None]):
        fila[i] = peca
    return "".join(fila)


# ---------- Tabuleiro principal ----------

class Board:
    """Posição de xadrez com histórico de lances, leitura/escrita de FEN, SAN/UCI e regras de empate/mate."""

    def __init__(self, fen: str | None = STARTING_FEN, *, chess960: bool = False):
        self.chess960 = bool(chess960)
        self._grid: list[int] = [0] * 64
        self.turn: Color = WHITE
        self.castling_rights: int = 0
        self.ep_square: Square | None = None
        self.halfmove_clock: int = 0
        self.fullmove_number: int = 1

        self._rei_sq: list[int] = [-1, -1]       # [BLACK (0), WHITE (1)]
        self.move_stack: list[Move] = []
        self._pilha_undo: list[_EstadoDesfazer] = []
        self._hist_posicoes: list[tuple] = []    # chaves canônicas para repetição tripla/quíntupla
        self._cache_legais: LegalMoveGenerator | None = None

        if fen is None:
            self.clear()
        elif fen == STARTING_FEN:
            self.reset()
        else:
            self.set_fen(fen)

    @classmethod
    def empty(cls, *, chess960: bool = False) -> "Board":
        return cls(None, chess960=chess960)

    def _invalidar_cache(self) -> None:
        self._cache_legais = None

    def _recalcular_reis(self) -> None:
        kw, kb = -1, -1
        for sq, cod in enumerate(self._grid):
            if cod == KING:
                kw = sq
            elif cod == -KING:
                kb = sq
        self._rei_sq[1] = kw
        self._rei_sq[0] = kb

    def _chave_posicao(self) -> tuple:
        """Identidade FIDE de uma posição para repetição: peças, vez, roques válidos e en passant realmente jogável."""
        return (
            tuple(self._grid),
            self.turn,
            self.clean_castling_rights(),
            self._ep_legal(),
        )

    # Nome interno do python-chess que muito código usa como chave de dicionário
    _transposition_key = _chave_posicao

    def clear(self) -> None:
        self._grid = [0] * 64
        self.turn = WHITE
        self.castling_rights = 0
        self.ep_square = None
        self.halfmove_clock = 0
        self.fullmove_number = 1
        self._rei_sq = [-1, -1]
        self.move_stack.clear()
        self._pilha_undo.clear()
        self._hist_posicoes = [self._chave_posicao()]
        self._invalidar_cache()

    def clear_stack(self) -> None:
        self.move_stack.clear()
        self._pilha_undo.clear()
        self._hist_posicoes = [self._chave_posicao()]

    def reset(self) -> None:
        self.set_fen(STARTING_FEN)

    def copy(self, *, stack: bool | int = True) -> "Board":
        b = Board.__new__(Board)
        b.chess960 = self.chess960
        b._grid = self._grid.copy()
        b.turn = self.turn
        b.castling_rights = self.castling_rights
        b.ep_square = self.ep_square
        b.halfmove_clock = self.halfmove_clock
        b.fullmove_number = self.fullmove_number
        b._rei_sq = self._rei_sq.copy()
        b._cache_legais = None

        if stack is True:
            b.move_stack = self.move_stack.copy()
            b._pilha_undo = self._pilha_undo.copy()
            b._hist_posicoes = self._hist_posicoes.copy()
        elif isinstance(stack, int) and not isinstance(stack, bool) and stack > 0:
            b.move_stack = self.move_stack[-stack:]
            b._pilha_undo = self._pilha_undo[-stack:]
            b._hist_posicoes = self._hist_posicoes[-(stack + 1):]
        else:
            b.move_stack = []
            b._pilha_undo = []
            b._hist_posicoes = [b._chave_posicao()]

        return b

    def ply(self) -> int:
        return 2 * (self.fullmove_number - 1) + (0 if self.turn == WHITE else 1)

    # ---------- Consulta e edição direta de casas ----------

    def piece_at(self, sq: Square) -> Piece | None:
        if not (0 <= sq < 64):
            return None
        cod = self._grid[sq]
        return None if cod == 0 else _PECA_POR_CODIGO[cod]

    def piece_type_at(self, sq: Square) -> PieceType | None:
        if not (0 <= sq < 64):
            return None
        cod = self._grid[sq]
        return None if cod == 0 else abs(cod)

    def color_at(self, sq: Square) -> Color | None:
        if not (0 <= sq < 64):
            return None
        cod = self._grid[sq]
        if cod == 0:
            return None
        return WHITE if cod > 0 else BLACK

    def king(self, color: Color) -> Square | None:
        alvo = KING if color else -KING
        idx = 1 if color else 0
        sq = self._rei_sq[idx]
        if 0 <= sq < 64 and self._grid[sq] == alvo:
            return sq

        for i, cod in enumerate(self._grid):
            if cod == alvo:
                self._rei_sq[idx] = i
                return i
        return None

    def piece_map(self) -> dict[Square, Piece]:
        g = self._grid
        return {sq: _PECA_POR_CODIGO[g[sq]] for sq in range(64) if g[sq] != 0}

    def pieces(self, piece_type: PieceType, color: Color) -> SquareSet:
        alvo = piece_type if color else -piece_type
        mascara = 0
        for sq, cod in enumerate(self._grid):
            if cod == alvo:
                mascara |= 1 << sq
        return SquareSet(mascara)

    def pieces_mask(self, piece_type: PieceType, color: Color) -> int:
        return self.pieces(piece_type, color).mask

    def set_piece_at(self, sq: Square, piece: Piece | None, promoted: bool = False) -> None:
        if not (0 <= sq < 64):
            raise ValueError(f"casa fora de 0..63: {sq!r}")

        if piece is None:
            self._grid[sq] = 0
        else:
            self._grid[sq] = piece.piece_type if piece.color else -piece.piece_type

        self._recalcular_reis()
        self._hist_posicoes = [self._chave_posicao()]
        self._invalidar_cache()

    def remove_piece_at(self, sq: Square) -> Piece | None:
        if not (0 <= sq < 64):
            raise ValueError(f"casa fora de 0..63: {sq!r}")

        antigo = self._grid[sq]
        if antigo == 0:
            return None

        self._grid[sq] = 0
        self._recalcular_reis()
        self._hist_posicoes = [self._chave_posicao()]
        self._invalidar_cache()
        return _PECA_POR_CODIGO[antigo]

    def set_piece_map(self, pieces: Mapping[Square, Piece]) -> None:
        self._grid = [0] * 64
        for sq, p in pieces.items():
            self._grid[sq] = p.piece_type if p.color else -p.piece_type
        self._recalcular_reis()
        self.clear_stack()
        self._invalidar_cache()

    def clear_board(self) -> None:
        """Tira todas as peças, sem mexer em vez, roques e contadores."""
        self.set_piece_map({})

    def reset_board(self) -> None:
        """Põe as peças na posição inicial, sem mexer em vez, roques e contadores."""
        self.set_board_fen(STARTING_BOARD_FEN)
        self.clear_stack()

    def root(self) -> "Board":
        """A posição de onde o histórico começou."""
        b = self.copy()
        while b.move_stack:
            b.pop()
        return b

    def apply_transform(self, f: Callable[[int], int]) -> None:
        """Move as peças por uma função de máscara, como `flip_vertical` ou `rotate_180`."""
        nova = [0] * 64
        for sq, cod in enumerate(self._grid):
            if cod:
                nova[bits.lsb(f(1 << sq))] = cod
        self._grid = nova
        self.castling_rights = f(self.castling_rights)
        if self.ep_square is not None:
            self.ep_square = bits.lsb(f(1 << self.ep_square))
        self._recalcular_reis()
        self.clear_stack()
        self._invalidar_cache()

    def transform(self, f: Callable[[int], int]) -> "Board":
        b = self.copy(stack=False)
        b.apply_transform(f)
        return b

    def apply_mirror(self) -> None:
        """Troca os lados: vira o tabuleiro, inverte as cores e a vez. A avaliação da posição é a mesma."""
        self._grid = [-cod for cod in self._grid]
        self.turn = not self.turn
        self.apply_transform(bits.flip_vertical)

    def mirror(self) -> "Board":
        b = self.copy(stack=False)
        b.apply_mirror()
        return b

    # ---------- Chess960 ----------

    def set_chess960_pos(self, scharnagl: int) -> None:
        """Posição inicial do Chess960 pelo número oficial, de 0 a 959 (518 é a do xadrez comum)."""
        fila = _fila_960(scharnagl)
        self.chess960 = True
        self.set_fen(f"{fila.lower()}/pppppppp/8/8/8/8/PPPPPPPP/{fila} w KQkq - 0 1")

    @classmethod
    def from_chess960_pos(cls, scharnagl: int) -> "Board":
        b = cls(None, chess960=True)
        b.set_chess960_pos(scharnagl)
        return b

    def chess960_pos(self) -> int | None:
        """Número da posição inicial do Chess960, ou None se não for uma."""
        fila = "".join(_CODIGO_PARA_SIMBOLO.get(c, ".") for c in self._grid[:8])
        if self.board_fen() != f"{fila.lower()}/pppppppp/8/8/8/8/PPPPPPPP/{fila}" or self.turn != WHITE:
            return None
        torres = self._mascara_de(lambda c: abs(c) == ROOK)
        if self.clean_castling_rights() != torres:
            return None
        return next((n for n in range(960) if _fila_960(n) == fila), None)

    # ---------- FEN e EPD ----------

    def set_board_fen(self, fen: str) -> None:
        linhas = fen.strip().split("/")
        if len(linhas) != 8:
            raise ValueError(f"FEN de peças deve ter 8 fileiras: {fen!r}")

        nova_grade = [0] * 64
        for idx, texto_fileira in enumerate(linhas):
            rank = 7 - idx
            col = 0
            digito_antes = False

            for ch in texto_fileira:
                if "1" <= ch <= "8":
                    if digito_antes:
                        raise ValueError(f"dígitos seguidos inválidos no FEN: {fen!r}")
                    col += ord(ch) - ord("0")
                    digito_antes = True
                elif ch in _SIMBOLO_PARA_CODIGO:
                    if col >= 8:
                        raise ValueError(f"fileira {rank + 1} passa de 8 casas no FEN: {fen!r}")
                    nova_grade[(rank << 3) | col] = _SIMBOLO_PARA_CODIGO[ch]
                    col += 1
                    digito_antes = False
                else:
                    raise ValueError(f"caractere inválido no FEN: {ch!r}")

            if col != 8:
                raise ValueError(f"fileira {rank + 1} não fecha 8 casas no FEN: {fen!r}")

        self._grid = nova_grade
        self._recalcular_reis()
        self._invalidar_cache()

    def set_fen(self, fen: str) -> None:
        if not isinstance(fen, str) or not fen.strip():
            raise ValueError("FEN vazio")

        partes = fen.strip().split()
        if not (1 <= len(partes) <= 6):
            raise ValueError(f"FEN com quantidade inválida de campos ({len(partes)}): {fen!r}")

        pecas_str = partes[0]
        vez_str = partes[1] if len(partes) >= 2 else "w"
        roque_str = partes[2] if len(partes) >= 3 else "-"
        ep_str = partes[3] if len(partes) >= 4 else "-"
        meio_lance_str = partes[4] if len(partes) >= 5 else "0"
        lance_cheio_str = partes[5] if len(partes) >= 6 else "1"

        if vez_str == "w":
            vez = WHITE
        elif vez_str == "b":
            vez = BLACK
        else:
            raise ValueError(f"turno inválido no FEN (esperado 'w' ou 'b'): {vez_str!r}")

        if roque_str != "-":
            vistos = set()
            for ch in roque_str:
                if ch in vistos:
                    raise ValueError(f"flag de roque repetida no FEN: {roque_str!r}")
                vistos.add(ch)

                if ch not in "KQkqABCDEFGHabcdefgh":
                    raise ValueError(f"flag de roque inválida no FEN: {roque_str!r}")

        if ep_str == "-":
            ep_sq = None
        else:
            ep_sq = parse_square(ep_str)
            if square_rank(ep_sq) not in (2, 5):
                raise ValueError(f"casa en passant deve ficar na 3ª ou 6ª fileira: {ep_str!r}")

        try:
            meio_lance = int(meio_lance_str)
            lance_cheio = int(lance_cheio_str)
        except ValueError as e:
            raise ValueError(f"contadores inválidos no FEN: {fen!r}") from e

        if meio_lance < 0 or lance_cheio < 0:
            raise ValueError(f"contadores negativos no FEN: {fen!r}")

        self.set_board_fen(pecas_str)
        self.turn = vez
        self.castling_rights = self._ler_roques(roque_str)
        self.ep_square = ep_sq
        self.halfmove_clock = meio_lance
        self.fullmove_number = max(1, lance_cheio)

        self.move_stack.clear()
        self._pilha_undo.clear()
        self._hist_posicoes = [self._chave_posicao()]
        self._invalidar_cache()

    def _ler_roques(self, texto: str) -> int:
        """Direitos de roque como máscara das casas das torres, com as peças já no tabuleiro."""
        direitos = 0
        for ch in texto.replace("-", ""):
            cor = ch.isupper()
            fileira = 0 if cor else 7
            letra = ch.lower()
            if letra not in "kq":
                direitos |= BB_SQUARES[square(ord(letra) - ord("a"), fileira)]
                continue
            coluna = 7 if letra == "k" else 0
            if self.chess960:           # K e Q valem para a torre mais de fora daquele lado do rei
                rei, torre = self.king(cor), ROOK if cor else -ROOK
                if rei is not None and rei >> 3 == fileira:
                    lado = range(7, rei & 7, -1) if letra == "k" else range(0, rei & 7)
                    coluna = next((f for f in lado if self._grid[fileira << 3 | f] == torre), coluna)
            direitos |= BB_SQUARES[square(coluna, fileira)]
        return direitos

    def set_castling_fen(self, castling_fen: str) -> None:
        letras = castling_fen.replace("-", "")
        if len(set(letras)) != len(letras) or any(c not in "KQkqABCDEFGHabcdefgh" for c in letras):
            raise ValueError(f"roque inválido: {castling_fen!r}")
        self.castling_rights = self._ler_roques(castling_fen)
        self.clear_stack()
        self._invalidar_cache()

    def board_fen(self) -> str:
        linhas = []
        g = self._grid

        for rank in range(7, -1, -1):
            base = rank << 3
            vazias = 0
            pedacos = []

            for f in range(8):
                cod = g[base | f]
                if cod == 0:
                    vazias += 1
                else:
                    if vazias:
                        pedacos.append(str(vazias))
                        vazias = 0
                    pedacos.append(_CODIGO_PARA_SIMBOLO[cod])

            if vazias:
                pedacos.append(str(vazias))
            linhas.append("".join(pedacos))

        return "/".join(linhas)

    def clean_castling_rights(self) -> int:
        """Mantém apenas os direitos de roque cujos reis e torres ainda estão nas casas de origem."""
        cr = self.castling_rights
        if not cr:
            return 0

        limpos = 0
        if self.chess960:
            for cor, fileira in ((WHITE, 0), (BLACK, 7)):
                rei, torre = self.king(cor), ROOK if cor else -ROOK
                if rei is None or rei >> 3 != fileira:
                    continue
                torres = [sq for sq in bits.scan_forward(cr & BB_RANKS[fileira]) if self._grid[sq] == torre]
                if torres and torres[0] < rei:
                    limpos |= BB_SQUARES[torres[0]]
                if torres and torres[-1] > rei:
                    limpos |= BB_SQUARES[torres[-1]]
            return limpos

        if self._grid[E1] == KING:
            if (cr & BB_H1) and self._grid[H1] == ROOK:
                limpos |= BB_H1
            if (cr & BB_A1) and self._grid[A1] == ROOK:
                limpos |= BB_A1

        if self._grid[E8] == -KING:
            if (cr & BB_H8) and self._grid[H8] == -ROOK:
                limpos |= BB_H8
            if (cr & BB_A8) and self._grid[A8] == -ROOK:
                limpos |= BB_A8

        return limpos

    def castling_xfen(self) -> str:
        """Roques no formato do FEN: `KQkq`; no Chess960, a letra da coluna quando há outra torre mais de fora."""
        letras = []
        direitos = self.clean_castling_rights()
        for cor, fileira in ((WHITE, 0), (BLACK, 7)):
            rei, torre = self.king(cor), ROOK if cor else -ROOK
            for sq in bits.scan_reversed(direitos & BB_RANKS[fileira]):
                curto = sq > rei
                de_fora = range(sq + 1, (fileira << 3) + 8) if curto else range(fileira << 3, sq)
                if any(self._grid[t] == torre for t in de_fora):
                    letra = FILE_NAMES[sq & 7]
                else:
                    letra = "k" if curto else "q"
                letras.append(letra.upper() if cor else letra)
        return "".join(letras) or "-"

    def castling_shredder_fen(self) -> str:
        """Roques sempre pela coluna da torre (`HAha`)."""
        direitos = self.clean_castling_rights()
        brancas = [FILE_NAMES[sq & 7].upper() for sq in bits.scan_reversed(direitos & BB_RANKS[0])]
        pretas = [FILE_NAMES[sq & 7] for sq in bits.scan_reversed(direitos & BB_RANKS[7])]
        return "".join(brancas + pretas) or "-"

    def has_castling_rights(self, color: Color) -> bool:
        return bool(self.clean_castling_rights() & BB_RANKS[0 if color else 7])

    def has_kingside_castling_rights(self, color: Color) -> bool:
        rei = self.king(color)
        return rei is not None and (self.clean_castling_rights() & BB_RANKS[0 if color else 7]) >> rei != 0

    def has_queenside_castling_rights(self, color: Color) -> bool:
        rei = self.king(color)
        return rei is not None and self.clean_castling_rights() & BB_RANKS[0 if color else 7] & ((1 << rei) - 1) != 0

    def has_pseudo_legal_en_passant(self) -> bool:
        return self._ep_xfen() is not None

    def has_legal_en_passant(self) -> bool:
        return self._ep_legal() is not None

    def _ep_legal(self) -> Square | None:
        """Devolve `ep_square` somente se existir ao menos uma captura en passant estritamente legal.

        Pelo padrão X-FEN / python-chess (`en_passant='legal'`) e pelas regras FIDE de repetição, um avanço
        duplo de peão não marca casa en passant se não houver peão adversário ao lado — ou se o peão ao lado
        estiver cravado e não puder capturar.
        """
        ep = self.ep_square
        if ep is None:
            return None

        ep_rank = square_rank(ep)
        ep_file = square_file(ep)

        if self.turn == WHITE:
            if ep_rank != 5 or self._grid[ep] != 0 or self._grid[ep - 8] != -PAWN:
                return None
            meu_peao, fileira_origem = PAWN, 4
        else:
            if ep_rank != 2 or self._grid[ep] != 0 or self._grid[ep + 8] != PAWN:
                return None
            meu_peao, fileira_origem = -PAWN, 3

        for df in (-1, 1):
            nf = ep_file + df
            if 0 <= nf < 8:
                origem = (fileira_origem << 3) | nf
                if self._grid[origem] == meu_peao and self._rei_seguro_apos(Move(origem, ep)):
                    return ep

        return None

    def _ep_xfen(self) -> Square | None:
        """Variante X-FEN: exige peão adversário vizinho, sem testar se está cravado."""
        ep = self.ep_square
        if ep is None:
            return None

        ep_file = square_file(ep)
        if self.turn == WHITE and square_rank(ep) == 5 and self._grid[ep - 8] == -PAWN and self._grid[ep] == 0:
            for df in (-1, 1):
                if 0 <= ep_file + df < 8 and self._grid[(4 << 3) | (ep_file + df)] == PAWN:
                    return ep
        elif self.turn == BLACK and square_rank(ep) == 2 and self._grid[ep + 8] == PAWN and self._grid[ep] == 0:
            for df in (-1, 1):
                if 0 <= ep_file + df < 8 and self._grid[(3 << 3) | (ep_file + df)] == -PAWN:
                    return ep
        return None

    def fen(self, *, shredder: bool = False, en_passant: str = "legal") -> str:
        return f"{self.epd(shredder=shredder, en_passant=en_passant)} {self.halfmove_clock} {self.fullmove_number}"

    def shredder_fen(self, *, en_passant: str = "legal") -> str:
        return self.fen(shredder=True, en_passant=en_passant)

    def epd(self, *, shredder: bool = False, en_passant: str = "legal", **operations) -> str:
        """Os 4 primeiros campos do FEN; `operations` vira operações EPD (`bm=[lance]`, `id="nome"`)."""
        if en_passant == "fen":
            ep = self.ep_square
        elif en_passant == "xfen":
            ep = self._ep_xfen()
        else:
            ep = self._ep_legal()

        ep_txt = "-" if ep is None else SQUARE_NAMES[ep]
        vez_txt = "w" if self.turn == WHITE else "b"
        roque = self.castling_shredder_fen() if shredder else self.castling_xfen()
        partes = [f"{self.board_fen()} {vez_txt} {roque} {ep_txt}"]
        for nome, valor in operations.items():
            partes.append(self._operacao_epd(nome, valor))
        return " ".join(partes)

    def _operacao_epd(self, nome: str, valor) -> str:
        if valor is None:
            return f"{nome};"
        if isinstance(valor, Move):
            return f"{nome} {self.san(valor)};"
        if isinstance(valor, (int, float)):
            return f"{nome} {valor};"
        if isinstance(valor, str):
            texto = valor.replace("\\", "\\\\").replace('"', '\\"')
            return f'{nome} "{texto}";'
        sans, b = [], self.copy(stack=False)
        for m in valor:                          # pv é uma sequência; bm e am são opções da mesma posição
            sans.append(b.san(m))
            if nome == "pv":
                b.push(m)
        return f"{nome} {' '.join(sans)};"

    def set_epd(self, epd: str) -> dict:
        """Carrega a posição de um EPD e devolve as operações lidas."""
        partes = epd.strip().rstrip(";").split(None, 4)
        if len(partes) < 4:
            raise ValueError(f"EPD deve ter ao menos 4 campos: {epd!r}")
        self.set_fen(" ".join(partes[:4]))
        ops: dict = {}
        texto = partes[4] if len(partes) > 4 else ""
        for op in re.findall(r'(?:"(?:\\.|[^"\\])*"|[^;"])+', texto):
            if not op.strip():
                continue
            nome, _, resto = op.strip().partition(" ")
            ops[nome] = self._ler_operacao_epd(nome, resto.strip())
        if isinstance(ops.get("hmvc"), int):
            self.halfmove_clock = ops["hmvc"]
        if isinstance(ops.get("fmvn"), int):
            self.fullmove_number = max(1, ops["fmvn"])
        return ops

    def _ler_operacao_epd(self, nome: str, texto: str):
        if not texto:
            return None
        if nome in ("bm", "am"):
            return [self.parse_san(t) for t in texto.split()]
        if nome == "pv":
            b = self.copy(stack=False)
            return [b.push_san(t) for t in texto.split()]
        if texto.startswith('"') and texto.endswith('"') and len(texto) >= 2:
            return re.sub(r"\\(.)", r"\1", texto[1:-1])
        for tipo in (int, float):
            try:
                return tipo(texto)
            except ValueError:
                pass
        try:
            return self.parse_san(texto)
        except ValueError:
            return texto

    @classmethod
    def from_epd(cls, epd: str, *, chess960: bool = False) -> "tuple[Board, dict]":
        b = cls(None, chess960=chess960)
        return b, b.set_epd(epd)

    # ---------- Detecção de ataques e xeque ----------

    def is_attacked_by(self, color: Color, sq: Square) -> bool:
        return self._casa_atacada(self._grid, sq, color)

    @staticmethod
    def _casa_atacada(grid: list[int], sq: Square, por_cor: Color) -> bool:
        """Olha de `sq` para fora e para assim que acha a primeira peça atacante de `por_cor`."""
        sinal = 1 if por_cor else -1
        f0, r0 = sq & 7, sq >> 3

        # Peões atacantes vêm da fileira de trás na perspectiva de quem ataca
        peao = PAWN * sinal
        if por_cor == WHITE:
            if r0 > 0:
                base = (r0 - 1) << 3
                if (f0 > 0 and grid[base | (f0 - 1)] == peao) or (f0 < 7 and grid[base | (f0 + 1)] == peao):
                    return True
        else:
            if r0 < 7:
                base = (r0 + 1) << 3
                if (f0 > 0 and grid[base | (f0 - 1)] == peao) or (f0 < 7 and grid[base | (f0 + 1)] == peao):
                    return True

        cavalo = KNIGHT * sinal
        for t in _DESTINOS_CAVALO[sq]:
            if grid[t] == cavalo:
                return True

        rei = KING * sinal
        for t in _DESTINOS_REI[sq]:
            if grid[t] == rei:
                return True

        torre, dama = ROOK * sinal, QUEEN * sinal
        for raio in _RAIOS_TORRE[sq]:
            for t in raio:
                c = grid[t]
                if c != 0:
                    if c == torre or c == dama:
                        return True
                    break

        bispo = BISHOP * sinal
        for raio in _RAIOS_BISPO[sq]:
            for t in raio:
                c = grid[t]
                if c != 0:
                    if c == bispo or c == dama:
                        return True
                    break

        return False

    def attackers_mask(self, color: Color, sq: Square) -> int:
        """Bitboard de todas as peças da cor `color` que atacam/defendem a casa `sq`."""
        grid = self._grid
        sinal = 1 if color else -1
        mascara = 0
        f0, r0 = sq & 7, sq >> 3

        peao = PAWN * sinal
        if color == WHITE and r0 > 0:
            base = (r0 - 1) << 3
            if f0 > 0 and grid[base | (f0 - 1)] == peao:
                mascara |= 1 << (base | (f0 - 1))
            if f0 < 7 and grid[base | (f0 + 1)] == peao:
                mascara |= 1 << (base | (f0 + 1))
        elif color == BLACK and r0 < 7:
            base = (r0 + 1) << 3
            if f0 > 0 and grid[base | (f0 - 1)] == peao:
                mascara |= 1 << (base | (f0 - 1))
            if f0 < 7 and grid[base | (f0 + 1)] == peao:
                mascara |= 1 << (base | (f0 + 1))

        cavalo = KNIGHT * sinal
        for t in _DESTINOS_CAVALO[sq]:
            if grid[t] == cavalo:
                mascara |= 1 << t

        rei = KING * sinal
        for t in _DESTINOS_REI[sq]:
            if grid[t] == rei:
                mascara |= 1 << t

        torre, dama = ROOK * sinal, QUEEN * sinal
        for raio in _RAIOS_TORRE[sq]:
            for t in raio:
                c = grid[t]
                if c != 0:
                    if c == torre or c == dama:
                        mascara |= 1 << t
                    break

        bispo = BISHOP * sinal
        for raio in _RAIOS_BISPO[sq]:
            for t in raio:
                c = grid[t]
                if c != 0:
                    if c == bispo or c == dama:
                        mascara |= 1 << t
                    break

        return mascara

    def attackers(self, color: Color, sq: Square) -> SquareSet:
        return SquareSet(self.attackers_mask(color, sq))

    def is_check(self) -> bool:
        ksq = self.king(self.turn)
        return ksq is not None and self._casa_atacada(self._grid, ksq, not self.turn)

    def attacks_mask(self, sq: Square) -> int:
        """Casas atacadas ou defendidas pela peça que está em `sq` (0 se a casa estiver vazia)."""
        cod = self._grid[sq]
        pt, mascara = abs(cod), 0
        if pt == PAWN:
            f, r = sq & 7, (sq >> 3) + (1 if cod > 0 else -1)
            if 0 <= r < 8:
                for nf in (f - 1, f + 1):
                    if 0 <= nf < 8:
                        mascara |= 1 << (r << 3 | nf)
        elif pt in (KNIGHT, KING):
            for t in (_DESTINOS_CAVALO if pt == KNIGHT else _DESTINOS_REI)[sq]:
                mascara |= 1 << t
        elif pt:
            for raio in (_RAIOS_BISPO if pt == BISHOP else _RAIOS_TORRE if pt == ROOK else _RAIOS_DAMA)[sq]:
                for t in raio:
                    mascara |= 1 << t
                    if self._grid[t]:
                        break
        return mascara

    def attacks(self, sq: Square) -> SquareSet:
        return SquareSet(self.attacks_mask(sq))

    def checkers_mask(self) -> int:
        """Peças que estão dando xeque em quem tem a vez."""
        rei = self.king(self.turn)
        return 0 if rei is None else self.attackers_mask(not self.turn, rei)

    def checkers(self) -> SquareSet:
        return SquareSet(self.checkers_mask())

    def pin_mask(self, color: Color, sq: Square) -> int:
        """Linha em que a peça de `sq` está cravada contra o rei de `color` (todas as casas se não estiver)."""
        rei = self.king(color)
        passo = None if rei is None else bits._passo(rei, sq)
        if passo is None:
            return BB_ALL
        inimigas = (ROOK, QUEEN) if 0 in passo else (BISHOP, QUEEN)
        f, r, passou = rei & 7, rei >> 3, False
        while 0 <= (f := f + passo[0]) < 8 and 0 <= (r := r + passo[1]) < 8:
            t = r << 3 | f
            if t == sq:
                passou = True
            elif cod := self._grid[t]:
                if passou and (cod > 0) != color and abs(cod) in inimigas:
                    return bits.ray(rei, sq)
                break
        return BB_ALL

    def pin(self, color: Color, sq: Square) -> SquareSet:
        return SquareSet(self.pin_mask(color, sq))

    def is_pinned(self, color: Color, sq: Square) -> bool:
        return self.pin_mask(color, sq) != BB_ALL

    def _mascara_de(self, teste: Callable[[int], bool]) -> int:
        mascara = 0
        for sq, cod in enumerate(self._grid):
            if cod and teste(cod):
                mascara |= 1 << sq
        return mascara

    # Máscaras de ocupação, calculadas na hora a partir da grade
    occupied = property(lambda self: self._mascara_de(lambda c: True))
    occupied_co = property(lambda self: [self._mascara_de(lambda c: c < 0), self._mascara_de(lambda c: c > 0)])
    pawns = property(lambda self: self._mascara_de(lambda c: abs(c) == PAWN))
    knights = property(lambda self: self._mascara_de(lambda c: abs(c) == KNIGHT))
    bishops = property(lambda self: self._mascara_de(lambda c: abs(c) == BISHOP))
    rooks = property(lambda self: self._mascara_de(lambda c: abs(c) == ROOK))
    queens = property(lambda self: self._mascara_de(lambda c: abs(c) == QUEEN))
    kings = property(lambda self: self._mascara_de(lambda c: abs(c) == KING))

    def was_into_check(self) -> bool:
        ksq = self.king(not self.turn)
        return ksq is not None and self._casa_atacada(self._grid, ksq, self.turn)

    # ---------- Classificação de um lance na posição atual ----------

    def is_en_passant(self, move: Move) -> bool:
        if self.ep_square is None or move.to_square != self.ep_square:
            return False
        if abs(self._grid[move.from_square]) != PAWN:
            return False
        return abs(move.to_square - move.from_square) in (7, 9) and self._grid[move.to_square] == 0

    def is_capture(self, move: Move) -> bool:
        de, para = move.from_square, move.to_square
        movida = self._grid[de]
        if movida == 0:
            return False

        alvo = self._grid[para]
        if alvo != 0:
            # Em roque estilo Lichess ("rei vai na própria torre"), as cores são iguais -> não é captura
            return (movida > 0) != (alvo > 0)

        return self.is_en_passant(move)

    def is_castling(self, move: Move) -> bool:
        cod = self._grid[move.from_square]
        if abs(cod) != KING:
            return False

        if abs(square_file(move.to_square) - square_file(move.from_square)) > 1:
            return True

        alvo = self._grid[move.to_square]
        return alvo != 0 and abs(alvo) == ROOK and ((cod > 0) == (alvo > 0))

    def is_kingside_castling(self, move: Move) -> bool:
        return self.is_castling(move) and square_file(move.to_square) > square_file(move.from_square)

    def is_queenside_castling(self, move: Move) -> bool:
        return self.is_castling(move) and square_file(move.to_square) < square_file(move.from_square)

    def is_zeroing(self, move: Move) -> bool:
        """Lance de peão ou captura: zera a contagem dos 50 lances."""
        return abs(self._grid[move.from_square]) == PAWN or self.is_capture(move)

    def is_irreversible(self, move: Move) -> bool:
        """Depois deste lance, nenhuma posição anterior pode se repetir."""
        if self.is_zeroing(move) or self.has_legal_en_passant():
            return True
        direitos = self.clean_castling_rights()
        if not direitos:
            return False
        self.push(move)
        depois = self.clean_castling_rights()
        self.pop()
        return depois != direitos

    def is_into_check(self, move: Move) -> bool:
        """O lance deixaria o próprio rei em xeque."""
        return self.king(self.turn) is not None and not self._rei_seguro_apos(self._ajustar_roque(move))

    def gives_check(self, move: Move) -> bool:
        self.push(move)
        try:
            return self.is_check()
        finally:
            self.pop()

    def gives_checkmate(self, move: Move) -> bool:
        self.push(move)
        try:
            return self.is_checkmate()
        finally:
            self.pop()

    def _ajustar_roque(self, move: Move) -> Move:
        """Passa o roque para o formato deste tabuleiro: `e1g1` no xadrez comum, `e1h1` (rei na torre) no Chess960."""
        de, para = move.from_square, move.to_square
        rei = self._grid[de]
        if abs(rei) != KING or move.promotion is not None or de >> 3 != para >> 3:
            return move
        torre = ROOK if rei > 0 else -ROOK
        fileira = de >> 3
        if self._grid[para] == torre:
            return move if self.chess960 else Move(de, square(6 if para > de else 2, fileira))
        if self.chess960 and de & 7 == 4 and abs(para - de) == 2:
            canto = square(7 if para > de else 0, fileira)
            if self._grid[canto] == torre:
                return Move(de, canto)
        return move

    # ---------- Geração de lances pseudo-legais e filtro de legalidade ----------

    @property
    def pseudo_legal_moves(self) -> PseudoLegalMoveGenerator:
        return PseudoLegalMoveGenerator(self)

    def is_pseudo_legal(self, move: Move) -> bool:
        return move in self.pseudo_legal_moves

    @staticmethod
    def _filtrar(lances: Iterable[Move], de: int, para: int) -> Iterator[Move]:
        de, para = _mascara(de), _mascara(para)
        return (m for m in lances if de >> m.from_square & 1 and para >> m.to_square & 1)

    def generate_legal_moves(self, from_mask: int = BB_ALL, to_mask: int = BB_ALL) -> Iterator[Move]:
        """Lances legais que saem de `from_mask` e chegam em `to_mask`."""
        return self._filtrar(self.legal_moves, from_mask, to_mask)

    def generate_legal_captures(self, from_mask: int = BB_ALL, to_mask: int = BB_ALL) -> Iterator[Move]:
        return (m for m in self.generate_legal_moves(from_mask, to_mask) if self.is_capture(m))

    def generate_legal_ep(self, from_mask: int = BB_ALL, to_mask: int = BB_ALL) -> Iterator[Move]:
        return (m for m in self.generate_legal_moves(from_mask, to_mask) if self.is_en_passant(m))

    def generate_castling_moves(self, from_mask: int = BB_ALL, to_mask: int = BB_ALL) -> Iterator[Move]:
        return (m for m in self.generate_legal_moves(from_mask, to_mask) if self.is_castling(m))

    def generate_pseudo_legal_moves(self, from_mask: int = BB_ALL, to_mask: int = BB_ALL) -> Iterator[Move]:
        return self._filtrar(self.pseudo_legal_moves, from_mask, to_mask)

    def generate_pseudo_legal_captures(self, from_mask: int = BB_ALL, to_mask: int = BB_ALL) -> Iterator[Move]:
        return (m for m in self.generate_pseudo_legal_moves(from_mask, to_mask) if self.is_capture(m))

    def find_move(self, from_square: Square, to_square: Square, promotion: PieceType | None = None) -> Move:
        """O lance legal entre duas casas; peão na última fileira vira dama se `promotion` não for dado."""
        if promotion is None and abs(self._grid[from_square]) == PAWN and to_square >> 3 in (0, 7):
            promotion = QUEEN
        m = self._ajustar_roque(Move(from_square, to_square, promotion))
        if m not in self.legal_moves:
            raise IllegalMoveError(f"não há lance legal de {SQUARE_NAMES[from_square]} para {SQUARE_NAMES[to_square]} em {self.fen()}")
        return m

    @property
    def legal_moves(self) -> LegalMoveGenerator:
        if self._cache_legais is None:
            self._cache_legais = LegalMoveGenerator(self)
        return self._cache_legais

    def _gerar_pseudo_legais(self) -> list[Move]:
        """Gera todos os candidatos antes de filtrar xeque no próprio rei.

        A ordem (peças h8->a1, depois roques, depois capturas/avanços/en-passant de peão) espelha a
        varredura por bitboard reverso, mantendo desempates determinísticos nos pipelines de visão.
        """
        lances: list[Move] = []
        grid = self._grid
        vez = self.turn
        ep = self.ep_square

        # 1. Peças (cavalo, bispo, torre, dama, rei)
        for sq in range(63, -1, -1):
            cod = grid[sq]
            if cod == 0 or (cod > 0) != vez:
                continue

            pt = cod if cod > 0 else -cod
            if pt == PAWN:
                continue

            destinos: list[int] = []
            if pt == KNIGHT:
                for t in _DESTINOS_CAVALO[sq]:
                    tc = grid[t]
                    if tc == 0 or (tc > 0) != vez:
                        destinos.append(t)

            elif pt in (BISHOP, ROOK, QUEEN):
                raios = _RAIOS_BISPO[sq] if pt == BISHOP else (_RAIOS_TORRE[sq] if pt == ROOK else _RAIOS_DAMA[sq])
                for raio in raios:
                    for t in raio:
                        tc = grid[t]
                        if tc == 0:
                            destinos.append(t)
                        else:
                            if (tc > 0) != vez:
                                destinos.append(t)
                            break

            elif pt == KING:
                for t in _DESTINOS_REI[sq]:
                    tc = grid[t]
                    if tc == 0 or (tc > 0) != vez:
                        destinos.append(t)

            destinos.sort(reverse=True)
            for t in destinos:
                lances.append(Move(sq, t))

        # 2. Roques (o filtro de casas atacadas no caminho fica em `_rei_seguro_apos`)
        cr = self.clean_castling_rights()
        if self.chess960:
            lances.extend(self._roques_960(cr))
        elif vez == WHITE and cr and grid[E1] == KING:
            if (cr & BB_H1) and grid[F1] == 0 and grid[G1] == 0:
                lances.append(Move(E1, G1))
            if (cr & BB_A1) and grid[D1] == 0 and grid[C1] == 0 and grid[B1] == 0:
                lances.append(Move(E1, C1))
        elif vez == BLACK and cr and grid[E8] == -KING:
            if (cr & BB_H8) and grid[F8] == 0 and grid[G8] == 0:
                lances.append(Move(E8, G8))
            if (cr & BB_A8) and grid[D8] == 0 and grid[C8] == 0 and grid[B8] == 0:
                lances.append(Move(E8, C8))

        # 3. Peões: capturas -> avanço simples -> avanço duplo -> en passant
        meu_peao = PAWN if vez else -PAWN
        casas_peao = [sq for sq in range(63, -1, -1) if grid[sq] == meu_peao]
        if not casas_peao:
            return lances

        promocoes = (QUEEN, ROOK, BISHOP, KNIGHT)

        for sq in casas_peao:
            f0, r0 = sq & 7, sq >> 3
            if vez == WHITE and r0 < 7:
                for df, cap in ((1, sq + 9), (-1, sq + 7)):
                    if 0 <= f0 + df < 8 and grid[cap] < 0:
                        if r0 == 6:
                            lances.extend(Move(sq, cap, p) for p in promocoes)
                        else:
                            lances.append(Move(sq, cap))
            elif vez == BLACK and r0 > 0:
                for df, cap in ((1, sq - 7), (-1, sq - 9)):
                    if 0 <= f0 + df < 8 and grid[cap] > 0:
                        if r0 == 1:
                            lances.extend(Move(sq, cap, p) for p in promocoes)
                        else:
                            lances.append(Move(sq, cap))

        for sq in casas_peao:
            r0 = sq >> 3
            if vez == WHITE and r0 < 7 and grid[sq + 8] == 0:
                if r0 == 6:
                    lances.extend(Move(sq, sq + 8, p) for p in promocoes)
                else:
                    lances.append(Move(sq, sq + 8))
            elif vez == BLACK and r0 > 0 and grid[sq - 8] == 0:
                if r0 == 1:
                    lances.extend(Move(sq, sq - 8, p) for p in promocoes)
                else:
                    lances.append(Move(sq, sq - 8))

        for sq in casas_peao:
            r0 = sq >> 3
            if vez == WHITE and r0 == 1 and grid[sq + 8] == 0 and grid[sq + 16] == 0:
                lances.append(Move(sq, sq + 16))
            elif vez == BLACK and r0 == 6 and grid[sq - 8] == 0 and grid[sq - 16] == 0:
                lances.append(Move(sq, sq - 16))

        if ep is not None:
            for sq in casas_peao:
                f0, r0 = sq & 7, sq >> 3
                if vez == WHITE and r0 == 4 and grid[ep - 8] == -PAWN:
                    for df, cap in ((1, sq + 9), (-1, sq + 7)):
                        if 0 <= f0 + df < 8 and cap == ep:
                            lances.append(Move(sq, cap))
                elif vez == BLACK and r0 == 3 and grid[ep + 8] == PAWN:
                    for df, cap in ((1, sq - 7), (-1, sq - 9)):
                        if 0 <= f0 + df < 8 and cap == ep:
                            lances.append(Move(sq, cap))

        return lances

    def _roques_960(self, direitos: int) -> Iterator[Move]:
        fileira = 0 if self.turn else 7
        rei = self.king(self.turn)
        for torre in bits.scan_reversed(direitos & BB_RANKS[fileira]):
            rei_para, torre_para = self._destinos_roque(rei, torre)
            caminho = {*range(min(rei, rei_para), max(rei, rei_para) + 1), *range(min(torre, torre_para), max(torre, torre_para) + 1)}
            if not any(self._grid[sq] for sq in caminho - {rei, torre}):
                yield Move(rei, torre)

    @staticmethod
    def _destinos_roque(rei: Square, torre: Square) -> tuple[Square, Square]:
        fileira = rei & 56
        return (fileira | 6, fileira | 5) if torre > rei else (fileira | 2, fileira | 3)

    def _roque_960_seguro(self, rei: Square, torre: Square) -> bool:
        grid, inimigo = self._grid, not self.turn
        rei_para, torre_para = self._destinos_roque(rei, torre)
        salvo = {sq: grid[sq] for sq in (rei, torre, rei_para, torre_para)}
        grid[rei] = 0
        seguro = not any(self._casa_atacada(grid, sq, inimigo) for sq in range(min(rei, rei_para), max(rei, rei_para) + 1))
        if seguro:                       # a torre que sai pode abrir a fileira para um ataque
            grid[torre] = 0
            grid[rei_para], grid[torre_para] = salvo[rei], salvo[torre]
            seguro = not self._casa_atacada(grid, rei_para, inimigo)
        for sq, cod in salvo.items():
            grid[sq] = cod
        return seguro

    def _rei_seguro_apos(self, move: Move) -> bool:
        """Simula o lance direto em `_grid`, testa se o próprio rei ficou sob ataque e desfaz na hora."""
        grid = self._grid
        vez = self.turn
        inimigo = not vez
        de, para = move.from_square, move.to_square
        pt = abs(grid[de])

        if pt == KING and self.chess960 and grid[para] == (ROOK if vez else -ROOK):
            return self._roque_960_seguro(de, para)

        # No roque, o rei não pode sair em xeque, nem passar pela casa do meio atacada, nem pousar em xeque
        if pt == KING and abs((para & 7) - (de & 7)) == 2:
            meio = (de + para) >> 1
            return (
                not self._casa_atacada(grid, de, inimigo)
                and not self._casa_atacada(grid, meio, inimigo)
                and not self._casa_atacada(grid, para, inimigo)
            )

        # No en passant, dois peões saem da mesma fileira horizontal ao mesmo tempo
        eh_ep = (
            pt == PAWN
            and self.ep_square is not None
            and para == self.ep_square
            and grid[para] == 0
            and abs(para - de) in (7, 9)
        )
        casa_ep_tomada = (para - 8 if vez == WHITE else para + 8) if eh_ep else -1

        salvo_de = grid[de]
        salvo_para = grid[para]
        salvo_ep = grid[casa_ep_tomada] if eh_ep else 0

        grid[de] = 0
        grid[para] = (move.promotion if move.promotion else pt) * (1 if vez else -1)
        if eh_ep:
            grid[casa_ep_tomada] = 0

        casa_rei = para if pt == KING else self.king(vez)
        seguro = casa_rei is not None and not self._casa_atacada(grid, casa_rei, inimigo)

        grid[de] = salvo_de
        grid[para] = salvo_para
        if eh_ep:
            grid[casa_ep_tomada] = salvo_ep

        return seguro

    def _gerar_lances_legais(self) -> list[Move]:
        if self.king(self.turn) is None:
            return []
        return [m for m in self._gerar_pseudo_legais() if self._rei_seguro_apos(m)]

    def is_legal(self, move: Move) -> bool:
        return move in self.legal_moves

    # ---------- Aplicar e desfazer lances (push / pop) ----------

    def push(self, move: Move) -> None:
        if not isinstance(move, Move):
            raise TypeError(f"esperado Move, recebido {type(move).__name__}")

        de, para = move.from_square, move.to_square
        grid = self._grid

        # Lance nulo ("0000"): só passa a vez e limpa en passant
        if de == para and move.promotion is None and move.drop is None:
            self._pilha_undo.append(_EstadoDesfazer(
                move=move,
                casa_capturada=-1,
                codigo_capturado=0,
                codigo_movido=0,
                castling_rights=self.castling_rights,
                ep_square=self.ep_square,
                halfmove_clock=self.halfmove_clock,
                fullmove_number=self.fullmove_number,
                rei_branco=self._rei_sq[1],
                rei_preto=self._rei_sq[0],
            ))
            self.move_stack.append(move)
            self.ep_square = None
            self.halfmove_clock += 1
            if self.turn == BLACK:
                self.fullmove_number += 1
            self.turn = not self.turn
            self._hist_posicoes.append(self._chave_posicao())
            self._invalidar_cache()
            return

        movida = grid[de]
        if movida == 0:
            raise ValueError(f"casa de origem vazia para lance {move.uci()} em {self.fen()}")

        vez = self.turn
        pt = abs(movida)

        torre_de, torre_para, rei_para = -1, -1, -1
        if pt == KING:
            ajustado = self._ajustar_roque(move)
            if ajustado is not move:
                move, para = ajustado, ajustado.to_square
            if self.chess960 and grid[para] == (ROOK if vez else -ROOK):
                torre_de = para
                rei_para, torre_para = self._destinos_roque(de, para)
            elif abs((para & 7) - (de & 7)) == 2:
                rank = square_rank(de)
                rei_para = para
                torre_de, torre_para = (square(7, rank), square(5, rank)) if para > de else (square(0, rank), square(3, rank))

        eh_ep = (
            pt == PAWN
            and self.ep_square is not None
            and para == self.ep_square
            and grid[para] == 0
            and abs(para - de) in (7, 9)
        )
        if eh_ep:
            casa_cap = para - 8 if vez == WHITE else para + 8
            cod_cap = grid[casa_cap]
        else:
            casa_cap = para
            cod_cap = 0 if torre_de >= 0 else grid[para]

        self._pilha_undo.append(_EstadoDesfazer(
            move=move,
            casa_capturada=casa_cap if cod_cap != 0 else -1,
            codigo_capturado=cod_cap,
            codigo_movido=movida,
            castling_rights=self.castling_rights,
            ep_square=self.ep_square,
            halfmove_clock=self.halfmove_clock,
            fullmove_number=self.fullmove_number,
            rei_branco=self._rei_sq[1],
            rei_preto=self._rei_sq[0],
            torre_de=torre_de,
            torre_para=torre_para,
            rei_para=rei_para,
        ))
        self.move_stack.append(move)

        # Move a peça (e a torre, se for roque)
        grid[de] = 0
        if eh_ep:
            grid[casa_cap] = 0
        if torre_de >= 0:
            torre = grid[torre_de]
            grid[torre_de] = 0
            grid[rei_para], grid[torre_para] = movida, torre
        else:
            grid[para] = (move.promotion if move.promotion else pt) * (1 if vez else -1)

        if pt == KING:
            self._rei_sq[1 if vez else 0] = rei_para if torre_de >= 0 else para

        # Mexer o rei ou mexer/capturar numa casa de torre derruba o respectivo direito de roque
        if self.castling_rights:
            self.castling_rights &= ~(BB_SQUARES[de] | BB_SQUARES[para])
            if pt == KING:
                self.castling_rights &= ~BB_RANKS[0 if vez else 7]

        self.ep_square = ((de + para) >> 1) if (pt == PAWN and abs(para - de) == 16) else None
        self.halfmove_clock = 0 if (pt == PAWN or cod_cap != 0) else (self.halfmove_clock + 1)

        if vez == BLACK:
            self.fullmove_number += 1
        self.turn = not vez

        self._hist_posicoes.append(self._chave_posicao())
        self._invalidar_cache()

    def pop(self) -> Move:
        if not self._pilha_undo:
            raise IndexError("pop em tabuleiro sem lances no histórico")

        u = self._pilha_undo.pop()
        self.move_stack.pop()
        self._hist_posicoes.pop()

        self.turn = not self.turn
        self.castling_rights = u.castling_rights
        self.ep_square = u.ep_square
        self.halfmove_clock = u.halfmove_clock
        self.fullmove_number = u.fullmove_number
        self._rei_sq[1] = u.rei_branco
        self._rei_sq[0] = u.rei_preto

        if u.codigo_movido != 0:
            grid = self._grid
            de, para = u.move.from_square, u.move.to_square
            if u.torre_de >= 0:
                torre = grid[u.torre_para]
                grid[u.torre_para] = grid[u.rei_para] = 0
                grid[u.torre_de] = torre
            else:
                grid[para] = 0
            grid[de] = u.codigo_movido
            if u.casa_capturada >= 0:
                grid[u.casa_capturada] = u.codigo_capturado

        self._invalidar_cache()
        return u.move

    def peek(self) -> Move:
        return self.move_stack[-1]

    # ---------- Conversão UCI <-> SAN ----------

    def parse_uci(self, uci: str) -> Move:
        """Lê um lance UCI validando legalidade; aceita também o roque da Board API do Lichess (`e1h1` -> `e1g1`)."""
        m = Move.from_uci(uci)
        if m == Move.null():
            return m

        m = self._ajustar_roque(m)
        if m not in self.legal_moves:
            raise IllegalMoveError(f"lance UCI ilegal {uci!r} em {self.fen()}")
        return m

    def uci(self, move: Move) -> str:
        """UCI no formato deste tabuleiro (importa no roque: `e1g1` ou, no Chess960, `e1h1`)."""
        return self._ajustar_roque(move).uci()

    def push_uci(self, uci: str) -> Move:
        m = self.parse_uci(uci)
        self.push(m)
        return m

    def _san_base(self, move: Move, legais: list[Move]) -> str:
        """Corpo do SAN sem o sufixo `+` ou `#`."""
        if move == Move.null():
            return "--"
        if self.is_castling(move):
            return "O-O" if self.is_kingside_castling(move) else "O-O-O"

        de, para = move.from_square, move.to_square
        pt = abs(self._grid[de])
        captura = self.is_capture(move)

        if pt == PAWN:
            prefixo = f"{FILE_NAMES[de & 7]}x" if captura else ""
            promo = f"={PIECE_SYMBOLS[move.promotion].upper()}" if move.promotion else ""
            return f"{prefixo}{SQUARE_NAMES[para]}{promo}"

        letra = PIECE_SYMBOLS[pt].upper()

        # Só peças do mesmo tipo que TAMBÉM podem ir legalmente para `para` obrigam desambiguação
        concorrentes = [
            outro.from_square
            for outro in legais
            if outro.to_square == para
            and outro.from_square != de
            and abs(self._grid[outro.from_square]) == pt
        ]

        desamb = ""
        if concorrentes:
            minha_col, minha_fil = de & 7, de >> 3
            mesma_col = any((sq & 7) == minha_col for sq in concorrentes)
            mesma_fil = any((sq >> 3) == minha_fil for sq in concorrentes)

            if not mesma_col:
                desamb = FILE_NAMES[minha_col]
            elif not mesma_fil:
                desamb = RANK_NAMES[minha_fil]
            else:
                desamb = SQUARE_NAMES[de]

        x = "x" if captura else ""
        return f"{letra}{desamb}{x}{SQUARE_NAMES[para]}"

    def lan(self, move: Move) -> str:
        """Notação longa: `Ng1-f3`, `e4xd5`, `e7-e8=Q+`."""
        san = self.san(move)
        if move == Move.null() or self.is_castling(move):
            return san
        pt = abs(self._grid[move.from_square])
        letra = "" if pt == PAWN else PIECE_SYMBOLS[pt].upper()
        promo = f"={PIECE_SYMBOLS[move.promotion].upper()}" if move.promotion else ""
        sufixo = san[-1] if san[-1] in "+#" else ""
        liga = "x" if self.is_capture(move) else "-"
        return f"{letra}{SQUARE_NAMES[move.from_square]}{liga}{SQUARE_NAMES[move.to_square]}{promo}{sufixo}"

    def variation_san(self, variation: Iterable[Move]) -> str:
        """Linha numerada a partir desta posição: `12. Nf3 Nc6 13. d4` (ou `12...Nc6 13. d4`)."""
        b, partes = self.copy(stack=False), []
        for m in variation:
            if m != Move.null() and m not in b.legal_moves:
                raise IllegalMoveError(f"lance ilegal {m.uci()} em {b.fen()}")
            numero = f"{b.fullmove_number}. " if b.turn else "" if partes else f"{b.fullmove_number}..."
            partes.append(numero + b.san_and_push(m))
        return " ".join(partes)

    def san(self, move: Move) -> str:
        move = self._ajustar_roque(move)
        legais = list(self.legal_moves)
        base = self._san_base(move, legais)
        if move == Move.null():
            return base

        self.push(move)
        try:
            sufixo = ("#" if not self.legal_moves else "+") if self.is_check() else ""
        finally:
            self.pop()
        return base + sufixo

    def san_and_push(self, move: Move) -> str:
        move = self._ajustar_roque(move)
        legais = list(self.legal_moves)
        base = self._san_base(move, legais)
        self.push(move)
        if move != Move.null() and self.is_check():
            sufixo = "#" if not self.legal_moves else "+"
        else:
            sufixo = ""
        return base + sufixo

    def parse_san(self, san: str) -> Move:
        if not isinstance(san, str) or not san.strip():
            raise InvalidMoveError(f"SAN vazio: {san!r}")

        token = san.strip()
        while token.endswith(("+", "#", "!", "?")):
            token = token[:-1].strip()

        if token in ("--", "Z0", "0000"):
            return Move.null()

        legais = list(self.legal_moves)

        # Roques escritos com letra O ou dígito 0
        roque_norm = token.replace("0", "O").replace("o", "O")
        if roque_norm in ("O-O", "O-O-O"):
            curto = roque_norm == "O-O"
            for m in legais:
                if self.is_castling(m) and (self.is_kingside_castling(m) == curto):
                    return m
            raise IllegalMoveError(f"roque ilegal {san!r} em {self.fen()}")

        # Atalho rápido: bate direto com o SAN canônico de algum lance legal
        for m in legais:
            if self._san_base(m, legais) == token:
                return m

        # Caminho tolerante: aceita desambiguação redundante ('Ng1f3'), promoção sem '=' ('e8Q'), etc.
        s = token
        promo: int | None = None

        if "=" in s:
            idx = s.index("=")
            ch_p = s[idx + 1:].strip().lower()
            if len(ch_p) != 1 or ch_p not in ("q", "r", "b", "n"):
                raise InvalidMoveError(f"promoção inválida no SAN {san!r}")
            promo = PIECE_SYMBOLS.index(ch_p)
            s = s[:idx]
        elif len(s) >= 3 and s[-1] in ("Q", "R", "B", "N", "q", "r", "b", "n") and s[-2] in ("1", "8"):
            promo = PIECE_SYMBOLS.index(s[-1].lower())
            s = s[:-1]

        s = s.replace("x", "").replace(":", "").replace("-", "")
        if len(s) < 2:
            raise InvalidMoveError(f"SAN malformado: {san!r}")

        if s[0] in ("N", "B", "R", "Q", "K"):
            pt = PIECE_SYMBOLS.index(s[0].lower())
            resto = s[1:]
        elif s[0] == "P":
            pt, resto = PAWN, s[1:]
        else:
            pt, resto = PAWN, s

        if len(resto) < 2:
            raise InvalidMoveError(f"casa de destino ausente no SAN {san!r}")
        try:
            para = parse_square(resto[-2:])
        except ValueError as e:
            raise InvalidMoveError(f"SAN inválido: {san!r}") from e
        origem_dica = resto[:-2]

        col_origem: int | None = None
        fil_origem: int | None = None
        if len(origem_dica) == 1:
            if "a" <= origem_dica <= "h":
                col_origem = ord(origem_dica) - ord("a")
            elif "1" <= origem_dica <= "8":
                fil_origem = ord(origem_dica) - ord("1")
            else:
                raise InvalidMoveError(f"desambiguação inválida no SAN {san!r}")
        elif len(origem_dica) == 2:
            try:
                casa_de = parse_square(origem_dica)
            except ValueError as e:
                raise InvalidMoveError(f"SAN inválido: {san!r}") from e
            col_origem, fil_origem = square_file(casa_de), square_rank(casa_de)
        elif len(origem_dica) > 2:
            raise InvalidMoveError(f"SAN inválido: {san!r}")

        if pt == PAWN and col_origem is None:
            col_origem = square_file(para)        # "d5" é avanço; captura de peão precisa dizer a coluna

        candidatos = [
            m for m in legais
            if m.to_square == para
            and abs(self._grid[m.from_square]) == pt
            and m.promotion == promo
            and (col_origem is None or square_file(m.from_square) == col_origem)
            and (fil_origem is None or square_rank(m.from_square) == fil_origem)
        ]

        if len(candidatos) == 1:
            return candidatos[0]
        if len(candidatos) > 1:
            raise AmbiguousMoveError(f"SAN ambíguo {san!r} em {self.fen()}")
        raise IllegalMoveError(f"SAN ilegal {san!r} em {self.fen()}")

    def push_san(self, san: str) -> Move:
        m = self.parse_san(san)
        self.push(m)
        return m

    # ---------- Fim de jogo, empates FIDE e validação de FEN ----------

    def is_checkmate(self) -> bool:
        return not self.legal_moves and self.is_check()

    def is_stalemate(self) -> bool:
        return not self.legal_moves and not self.is_check() and self.king(self.turn) is not None

    def is_insufficient_material(self) -> bool:
        """Posição morta por falta de material (FIDE): K vs K, K+N vs K, ou só bispos em casas da mesma cor."""
        cavalos = 0
        cores_bispos = set()

        for sq, cod in enumerate(self._grid):
            if cod == 0:
                continue
            pt = abs(cod)
            if pt in (PAWN, ROOK, QUEEN):
                return False
            if pt == KNIGHT:
                cavalos += 1
                if cavalos > 1:
                    return False
            elif pt == BISHOP:
                cores_bispos.add(((sq & 7) + (sq >> 3)) & 1)

        if cavalos == 1 and cores_bispos:
            return False
        return len(cores_bispos) <= 1

    def has_insufficient_material(self, color: Color) -> bool:
        """`color` não consegue dar mate nem com a pior defesa (decide quem perde no tempo ou empata)."""
        sinal = 1 if color else -1
        minhas = [abs(c) for c in self._grid if c * sinal > 0 and abs(c) != KING]
        delas = [abs(c) for c in self._grid if c * sinal < 0 and abs(c) != KING]
        if any(pt in (PAWN, ROOK, QUEEN) for pt in minhas):
            return False
        if KNIGHT in minhas:
            # um cavalo só dá mate com a ajuda de uma peça do outro lado que tire a fuga do rei; dama não serve
            return len(minhas) == 1 and all(pt == QUEEN for pt in delas)
        if BISHOP in minhas:
            casas = {((sq & 7) + (sq >> 3)) & 1 for sq, c in enumerate(self._grid) if abs(c) == BISHOP}
            return len(casas) == 1 and PAWN not in delas and KNIGHT not in delas
        return True

    def is_repetition(self, count: int = 3) -> bool:
        if count <= 1:
            return True
        if len(self._hist_posicoes) < count:
            return False

        atual = self._hist_posicoes[-1]
        vezes = 0
        for chave in reversed(self._hist_posicoes):
            if chave == atual:
                vezes += 1
                if vezes >= count:
                    return True
        return False

    def is_fivefold_repetition(self) -> bool:
        return self.is_repetition(5)

    def can_claim_threefold_repetition(self) -> bool:
        if self.is_repetition(3):
            return True

        # Pela regra da FIDE, o jogador também pode reclamar empate anunciando um lance legal que atinja a 3ª repetição
        for m in list(self.legal_moves):
            self.push(m)
            repetiu = self.is_repetition(3)
            self.pop()
            if repetiu:
                return True
        return False

    def is_fifty_moves(self) -> bool:
        return self.halfmove_clock >= 100 and bool(self.legal_moves)

    def is_seventyfive_moves(self) -> bool:
        return self.halfmove_clock >= 150 and bool(self.legal_moves)

    def can_claim_fifty_moves(self) -> bool:
        if self.is_fifty_moves():
            return True

        if self.halfmove_clock == 99:
            for m in list(self.legal_moves):
                if abs(self._grid[m.from_square]) != PAWN and not self.is_capture(m):
                    self.push(m)
                    nao_deu_mate = bool(self.legal_moves) or not self.is_check()
                    self.pop()
                    if nao_deu_mate:
                        return True
        return False

    def can_claim_draw(self) -> bool:
        return self.can_claim_fifty_moves() or self.can_claim_threefold_repetition()

    def outcome(self, *, claim_draw: bool = False) -> Outcome | None:
        if self.is_checkmate():
            return Outcome(Termination.CHECKMATE, not self.turn)
        if self.is_insufficient_material():
            return Outcome(Termination.INSUFFICIENT_MATERIAL, None)
        if not self.legal_moves:
            return Outcome(Termination.STALEMATE, None)
        if self.is_seventyfive_moves():
            return Outcome(Termination.SEVENTYFIVE_MOVES, None)
        if self.is_fivefold_repetition():
            return Outcome(Termination.FIVEFOLD_REPETITION, None)

        if claim_draw:
            if self.can_claim_fifty_moves():
                return Outcome(Termination.FIFTY_MOVES, None)
            if self.can_claim_threefold_repetition():
                return Outcome(Termination.THREEFOLD_REPETITION, None)
        return None

    def is_game_over(self, *, claim_draw: bool = False) -> bool:
        return self.outcome(claim_draw=claim_draw) is not None

    def result(self, *, claim_draw: bool = False) -> str:
        out = self.outcome(claim_draw=claim_draw)
        return out.result() if out is not None else "*"

    def status(self) -> int:
        """Devolve `STATUS_VALID` (0) se a posição é legal ou uma máscara com os problemas encontrados."""
        erros = STATUS_VALID
        g = self._grid

        if all(c == 0 for c in g):
            erros |= STATUS_EMPTY

        reis_b = sum(1 for c in g if c == KING)
        reis_p = sum(1 for c in g if c == -KING)
        if reis_b == 0:
            erros |= STATUS_NO_WHITE_KING
        if reis_p == 0:
            erros |= STATUS_NO_BLACK_KING
        if reis_b > 1 or reis_p > 1:
            erros |= STATUS_TOO_MANY_KINGS

        if sum(1 for c in g if c == PAWN) > 8:
            erros |= STATUS_TOO_MANY_WHITE_PAWNS
        if sum(1 for c in g if c == -PAWN) > 8:
            erros |= STATUS_TOO_MANY_BLACK_PAWNS

        if any(abs(g[sq]) == PAWN for sq in range(8)) or any(abs(g[sq]) == PAWN for sq in range(56, 64)):
            erros |= STATUS_PAWNS_ON_BACKRANK

        if sum(1 for c in g if c > 0) > 16:
            erros |= STATUS_TOO_MANY_WHITE_PIECES
        if sum(1 for c in g if c < 0) > 16:
            erros |= STATUS_TOO_MANY_BLACK_PIECES

        if self.castling_rights != self.clean_castling_rights():
            erros |= STATUS_BAD_CASTLING_RIGHTS

        if self.ep_square is not None:
            ep = self.ep_square
            r = square_rank(ep)
            if self.turn == WHITE:
                if r != 5 or g[ep] != 0 or g[ep - 8] != -PAWN or g[ep + 8] != 0:
                    erros |= STATUS_INVALID_EP_SQUARE
            else:
                if r != 2 or g[ep] != 0 or g[ep + 8] != PAWN or g[ep - 8] != 0:
                    erros |= STATUS_INVALID_EP_SQUARE

        if self.checkers_mask().bit_count() > 2:
            erros |= STATUS_TOO_MANY_CHECKERS
        if self._xeque_impossivel(ep_valido=self.ep_square is not None and not erros & STATUS_INVALID_EP_SQUARE):
            erros |= STATUS_IMPOSSIBLE_CHECK

        # Quem acabou de jogar não pode ter deixado o próprio rei em xeque
        rei_adversario = self.king(not self.turn)
        if rei_adversario is not None and reis_b == 1 and reis_p == 1:
            if self._casa_atacada(g, rei_adversario, self.turn):
                erros |= STATUS_OPPOSITE_CHECK

        return erros

    def _xeque_impossivel(self, *, ep_valido: bool) -> bool:
        """Nenhum último lance explicaria os xeques que estão no tabuleiro."""
        rei, xeques = self.king(self.turn), list(self.checkers())
        if rei is None or not xeques:
            return False
        if ep_valido:
            # O último lance foi o avanço duplo: sem ele, só o próprio peão podia não estar dando xeque
            passo = -8 if self.turn else 8
            chegou, saiu = self.ep_square + passo, self.ep_square - passo
            grid = self._grid
            grid[saiu], grid[chegou] = grid[chegou], 0
            ja_estava = self._casa_atacada(grid, rei, not self.turn)
            grid[chegou], grid[saiu] = grid[saiu], 0
            return ja_estava
        # Dois xeques na mesma linha do rei: um deles já existia antes do lance
        return len(xeques) == 2 and bool(bits.ray(*xeques) >> rei & 1)

    def is_valid(self) -> bool:
        return self.status() == STATUS_VALID

    # ---------- Perft e representação em texto ----------

    def perft(self, depth: int) -> int:
        """Contagem exata de posições folha até `depth` lances (teste clássico de geradores de xadrez)."""
        if depth <= 0:
            return 1

        lances = list(self.legal_moves)
        if depth == 1:
            return len(lances)

        nos = 0
        for m in lances:
            self.push(m)
            nos += self.perft(depth - 1)
            self.pop()
        return nos

    # O pacote só tem o xadrez normal e o Chess960; estes existem para código escrito para variantes
    def is_variant_end(self) -> bool:
        return False

    is_variant_win = is_variant_loss = is_variant_draw = is_variant_end

    def unicode(self, *, invert_color: bool = False, empty_square: str = "·", orientation: Color = WHITE) -> str:
        """Tabuleiro em texto com ♔♕♖♗♘♙; `orientation=BLACK` mostra do lado das pretas."""
        linhas = []
        for r in range(7, -1, -1) if orientation else range(8):
            pecas = [self.piece_at(r << 3 | f) for f in (range(8) if orientation else range(7, -1, -1))]
            linhas.append(" ".join(p.unicode_symbol(invert_color=invert_color) if p else empty_square for p in pecas))
        return "\n".join(linhas)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Board):
            return NotImplemented
        return (
            self._grid == other._grid
            and self.turn == other.turn
            and self.clean_castling_rights() == other.clean_castling_rights()
            and self._ep_legal() == other._ep_legal()
            and self.halfmove_clock == other.halfmove_clock
            and self.fullmove_number == other.fullmove_number
        )

    def __str__(self) -> str:
        linhas = []
        for rank in range(7, -1, -1):
            base = rank << 3
            linhas.append(" ".join(
                "." if self._grid[base | f] == 0 else _CODIGO_PARA_SIMBOLO[self._grid[base | f]]
                for f in range(8)
            ))
        return "\n".join(linhas)

    def __repr__(self) -> str:
        return f"Board({self.fen()!r})"

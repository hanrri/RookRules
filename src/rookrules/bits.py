"""
Máscaras de 64 bits (1 bit por casa, a1 = bit 0), geometria do tabuleiro e espelhamentos.

Não depende do resto do pacote: `core.py` usa estas funções, nunca o contrário.
"""
from __future__ import annotations

from typing import Callable, Iterator

BB_EMPTY = 0
BB_ALL = 0xFFFF_FFFF_FFFF_FFFF
BB_SQUARES = [1 << sq for sq in range(64)]
BB_FILES = [sum(1 << (r * 8 + f) for r in range(8)) for f in range(8)]
BB_RANKS = [0xFF << (8 * r) for r in range(8)]
(BB_FILE_A, BB_FILE_B, BB_FILE_C, BB_FILE_D, BB_FILE_E, BB_FILE_F, BB_FILE_G, BB_FILE_H) = BB_FILES
(BB_RANK_1, BB_RANK_2, BB_RANK_3, BB_RANK_4, BB_RANK_5, BB_RANK_6, BB_RANK_7, BB_RANK_8) = BB_RANKS
BB_BACKRANKS = BB_RANK_1 | BB_RANK_8
BB_DARK_SQUARES = sum(1 << sq for sq in range(64) if ((sq & 7) + (sq >> 3)) % 2 == 0)      # a1 é escura
BB_LIGHT_SQUARES = BB_ALL ^ BB_DARK_SQUARES
BB_CORNERS = 1 | 1 << 7 | 1 << 56 | 1 << 63
BB_CENTER = 1 << 27 | 1 << 28 | 1 << 35 | 1 << 36                                           # d4 e4 d5 e5


def lsb(mascara: int) -> int:
    """Casa do bit mais baixo (-1 se vazia)."""
    return (mascara & -mascara).bit_length() - 1


def msb(mascara: int) -> int:
    """Casa do bit mais alto (-1 se vazia)."""
    return mascara.bit_length() - 1


def popcount(mascara: int) -> int:
    return mascara.bit_count()


def scan_forward(mascara: int) -> Iterator[int]:
    while mascara:
        baixo = mascara & -mascara
        yield baixo.bit_length() - 1
        mascara ^= baixo


def scan_reversed(mascara: int) -> Iterator[int]:
    while mascara:
        sq = mascara.bit_length() - 1
        yield sq
        mascara ^= 1 << sq


# ---------- Linhas entre duas casas ----------

def _passo(a: int, b: int) -> tuple[int, int] | None:
    """Direção (coluna, fileira) de `a` para `b` se estiverem na mesma fileira, coluna ou diagonal."""
    df, dr = (b & 7) - (a & 7), (b >> 3) - (a >> 3)
    if a == b or not (df == 0 or dr == 0 or abs(df) == abs(dr)):
        return None
    return (df > 0) - (df < 0), (dr > 0) - (dr < 0)


def between(a: int, b: int) -> int:
    """Casas estritamente entre `a` e `b` (vazio se não estiverem alinhadas)."""
    passo = _passo(a, b)
    if passo is None:
        return 0
    delta, mascara, sq = passo[1] * 8 + passo[0], 0, a
    while (sq := sq + delta) != b:
        mascara |= 1 << sq
    return mascara


def ray(a: int, b: int) -> int:
    """A linha inteira, de borda a borda, que passa por `a` e `b` (vazio se não estiverem alinhadas)."""
    passo = _passo(a, b)
    if passo is None:
        return 0
    mascara = 1 << a
    for sinal in (1, -1):
        f, r = (a & 7) + sinal * passo[0], (a >> 3) + sinal * passo[1]
        while 0 <= f < 8 and 0 <= r < 8:
            mascara |= 1 << (r * 8 + f)
            f, r = f + sinal * passo[0], r + sinal * passo[1]
    return mascara


# ---------- Espelhamentos e rotações, por casa e por máscara ----------

def square_mirror(sq: int) -> int:
    """Troca a1 por a8: a mesma casa vista pelo outro lado."""
    return sq ^ 56


square_flip_vertical = square_mirror


def square_flip_horizontal(sq: int) -> int:
    return sq ^ 7


def square_flip_diagonal(sq: int) -> int:
    """Espelha na diagonal a1-h8."""
    return (sq & 7) << 3 | sq >> 3


def square_flip_anti_diagonal(sq: int) -> int:
    """Espelha na diagonal a8-h1."""
    return square_flip_diagonal(sq) ^ 63


def square_rotate_180(sq: int) -> int:
    return sq ^ 63


def square_rotate_90(sq: int) -> int:
    """Gira 90° no sentido horário."""
    return square_mirror(square_flip_diagonal(sq))


def square_rotate_270(sq: int) -> int:
    return square_flip_horizontal(square_flip_diagonal(sq))


def _na_mascara(casa: Callable[[int], int]) -> Callable[[int], int]:
    tabela = [1 << casa(sq) for sq in range(64)]

    def aplicar(mascara: int) -> int:
        return sum(tabela[sq] for sq in scan_forward(mascara))
    return aplicar


flip_vertical = _na_mascara(square_mirror)
flip_horizontal = _na_mascara(square_flip_horizontal)
flip_diagonal = _na_mascara(square_flip_diagonal)
flip_anti_diagonal = _na_mascara(square_flip_anti_diagonal)
rotate_90 = _na_mascara(square_rotate_90)
rotate_180 = _na_mascara(square_rotate_180)
rotate_270 = _na_mascara(square_rotate_270)


# ---------- Distâncias ----------

def square_manhattan_distance(a: int, b: int) -> int:
    return abs((a & 7) - (b & 7)) + abs((a >> 3) - (b >> 3))


def square_knight_distance(a: int, b: int) -> int:
    """Quantos lances um cavalo leva de `a` até `b` no tabuleiro vazio."""
    vistas, fronteira, n = {a}, {a}, 0
    while b not in vistas:
        n += 1
        fronteira = {
            r * 8 + f
            for sq in fronteira
            for df, dr in ((1, 2), (2, 1), (2, -1), (1, -2), (-1, -2), (-2, -1), (-2, 1), (-1, 2))
            if 0 <= (f := (sq & 7) + df) < 8 and 0 <= (r := (sq >> 3) + dr) < 8
        } - vistas
        vistas |= fronteira
    return n


# BB_A1 .. BB_H8
globals().update({f"BB_{'ABCDEFGH'[sq & 7]}{(sq >> 3) + 1}": 1 << sq for sq in range(64)})

__all__ = [n for n in dir() if not n.startswith("_") and n not in ("annotations", "Callable", "Iterator")]

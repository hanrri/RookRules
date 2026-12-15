"""
rookrules — Regras de xadrez, FEN/EPD, SAN/UCI e PGN em Python puro (licença MIT).

Uso direto:
    import rookrules as chess
    tab = chess.Board()
    tab.push_san("e4")
"""
from . import pgn
from .core import (
    # Casas a1..h8 (0..63)
    A1, B1, C1, D1, E1, F1, G1, H1,
    A2, B2, C2, D2, E2, F2, G2, H2,
    A3, B3, C3, D3, E3, F3, G3, H3,
    A4, B4, C4, D4, E4, F4, G4, H4,
    A5, B5, C5, D5, E5, F5, G5, H5,
    A6, B6, C6, D6, E6, F6, G6, H6,
    A7, B7, C7, D7, E7, F7, G7, H7,
    A8, B8, C8, D8, E8, F8, G8, H8,

    # Máscaras de bits básicas
    BB_EMPTY, BB_SQUARES, BB_A1, BB_H1, BB_A8, BB_H8,

    # Cores, peças e nomes
    Color, WHITE, BLACK, COLORS,
    PieceType, PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING,
    PIECE_TYPES, PIECE_SYMBOLS, PIECE_NAMES,
    FILE_NAMES, RANK_NAMES, SQUARE_NAMES, SQUARES,
    STARTING_BOARD_FEN, STARTING_FEN,

    # Flags de validação de posição (Board.status())
    STATUS_VALID,
    STATUS_NO_WHITE_KING, STATUS_NO_BLACK_KING, STATUS_TOO_MANY_KINGS,
    STATUS_TOO_MANY_WHITE_PAWNS, STATUS_TOO_MANY_BLACK_PAWNS,
    STATUS_PAWNS_ON_BACKRANK,
    STATUS_TOO_MANY_WHITE_PIECES, STATUS_TOO_MANY_BLACK_PIECES,
    STATUS_BAD_CASTLING_RIGHTS, STATUS_INVALID_EP_SQUARE,
    STATUS_OPPOSITE_CHECK, STATUS_EMPTY,

    # Funções de coordenada
    Square, square, square_file, square_rank, square_name, parse_square, square_distance,

    # Classes principais
    Piece, Move, Termination, Outcome, SquareSet, LegalMoveGenerator, Board,
    __version__,
)

__all__ = [
    "__version__", "pgn",
    "Color", "WHITE", "BLACK", "COLORS",
    "PieceType", "PAWN", "KNIGHT", "BISHOP", "ROOK", "QUEEN", "KING",
    "PIECE_TYPES", "PIECE_SYMBOLS", "PIECE_NAMES",
    "FILE_NAMES", "RANK_NAMES", "SQUARE_NAMES", "SQUARES",
    "STARTING_FEN", "STARTING_BOARD_FEN",
    "A1", "B1", "C1", "D1", "E1", "F1", "G1", "H1",
    "A2", "B2", "C2", "D2", "E2", "F2", "G2", "H2",
    "A3", "B3", "C3", "D3", "E3", "F3", "G3", "H3",
    "A4", "B4", "C4", "D4", "E4", "F4", "G4", "H4",
    "A5", "B5", "C5", "D5", "E5", "F5", "G5", "H5",
    "A6", "B6", "C6", "D6", "E6", "F6", "G6", "H6",
    "A7", "B7", "C7", "D7", "E7", "F7", "G7", "H7",
    "A8", "B8", "C8", "D8", "E8", "F8", "G8", "H8",
    "BB_EMPTY", "BB_SQUARES", "BB_A1", "BB_H1", "BB_A8", "BB_H8",
    "STATUS_VALID", "STATUS_NO_WHITE_KING", "STATUS_NO_BLACK_KING",
    "STATUS_TOO_MANY_KINGS", "STATUS_TOO_MANY_WHITE_PAWNS",
    "STATUS_TOO_MANY_BLACK_PAWNS", "STATUS_PAWNS_ON_BACKRANK",
    "STATUS_TOO_MANY_WHITE_PIECES", "STATUS_TOO_MANY_BLACK_PIECES",
    "STATUS_BAD_CASTLING_RIGHTS", "STATUS_INVALID_EP_SQUARE",
    "STATUS_OPPOSITE_CHECK", "STATUS_EMPTY",
    "Square", "square", "square_file", "square_rank", "square_name",
    "parse_square", "square_distance",
    "Piece", "Move", "Termination", "Outcome", "SquareSet",
    "LegalMoveGenerator", "Board",
]

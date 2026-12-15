"""
Testes unitários completos da API usada por RookSync, RookSyncApp (ponte.py) e DeltaChess:
  - FEN / EPD (com en passant legal vs pseudo-legal);
  - SAN com desambiguação (coluna, fileira, casa inteira, peças cravadas que não desambiguam!), '+' e '#';
  - Roque Lichess Board API ('e1h1', 'e1a1', 'e8h8', 'e8a8') em parse_uci;
  - Término de jogo (mate, afogamento, material insuficiente FIDE, repetição tripla/quíntupla, 50/75 lances);
  - Validação de FEN ilegal (`board.status()`);
  - Ataques (`attackers`), contagem de peças (`pieces`, `piece_map`) e edição (`set_piece_at`, `remove_piece_at`);
  - Leitura e escrita de PGN com comentários `[%clk ...]`, `[SetUp "1"]` / `[FEN "..."]`, variantes e múltiplas partidas.
"""
import io
import pytest
import rookrules as chess
import rookrules.pgn


def test_starting_fen_and_squares():
    b = chess.Board()
    assert b.fen() == chess.STARTING_FEN
    assert chess.parse_square("a1") == chess.A1 == 0
    assert chess.parse_square("h8") == chess.H8 == 63
    assert chess.square(4, 3) == chess.E4
    assert chess.square_name(chess.E4) == "e4"
    assert chess.square_file(chess.E4) == 4
    assert chess.square_rank(chess.E4) == 3
    assert len(list(b.legal_moves)) == 20


def test_en_passant_effective_fen_and_pinned_ep():
    b = chess.Board()
    b.push_san("e4")
    # Nenhum peão preto em d4/f4: FEN com en_passant="legal" omite e3!
    assert b.ep_square == chess.E3
    assert b.fen() == "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
    assert b.fen(en_passant="fen") == "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"

    # Quando existe peão adversário capaz de capturar en passant legalmente, e6 aparece no FEN/EPD
    b2 = chess.Board("rnbqkbnr/pppp1ppp/8/4P3/8/8/PPPP1PPP/RNBQKBNR b KQkq - 0 2")
    b2.push_san("d5")
    assert b2.fen().endswith(" d6 0 3")
    assert b2.epd().endswith(" d6")
    m_ep = b2.parse_san("exd6")
    assert b2.is_en_passant(m_ep)
    assert b2.is_capture(m_ep)
    b2.push(m_ep)
    assert b2.piece_at(chess.D5) is None
    assert b2.piece_at(chess.D6) == chess.Piece(chess.PAWN, chess.WHITE)

    # Cravada horizontal dupla: Rei branco em a5, peão branco em b5, peão preto avança c7-c5, torre preta em h5
    b_pin = chess.Board("8/2p5/8/KP5r/8/8/8/7k b - - 0 1")
    b_pin.push_uci("c7c5")
    # Peão b5 NÃO pode tomar c6 en passant porque abriria a 5ª fileira da torre h5 contra o rei a5!
    assert chess.Move.from_uci("b5c6") not in b_pin.legal_moves
    assert not b_pin.has_legal_en_passant()
    assert b_pin.epd().endswith(" -")


def test_san_disambiguation_file_rank_full_and_pinned():
    # Duas torres na mesma fileira -> desambiguação por coluna (Rac1 / Rec1; nota: e1 tem torre dando xeque descoberto em e8 se rei estivesse em e8, então rei preto em h8!)
    b1 = chess.Board("7k/8/8/8/8/8/8/R3R1K1 w - - 0 1")
    assert b1.san(chess.Move(chess.A1, chess.C1)) == "Rac1"
    assert b1.parse_san("Rac1") == chess.Move(chess.A1, chess.C1)

    # Duas torres na mesma coluna -> desambiguação por fileira (R1a3 / R5a3)
    b2 = chess.Board("4k3/8/8/R7/8/8/8/R5K1 w - - 0 1")
    assert b2.san(chess.Move(chess.A1, chess.A3)) == "R1a3"
    assert b2.san(chess.Move(chess.A5, chess.A3)) == "R5a3"
    assert b2.parse_san("R5a3") == chess.Move(chess.A5, chess.A3)

    # Três damas convergindo em e4 (a8, a4, h4 -> todas alcançam e4; rei preto em g6 fora das linhas de e4)
    b3 = chess.Board("Q7/8/6k1/8/Q6Q/8/8/2K5 w - - 0 1")
    m_qa4e4 = chess.Move(chess.A4, chess.E4)
    assert b3.san(m_qa4e4) == "Qa4e4+"
    assert b3.parse_san("Qa4e4+") == m_qa4e4
    assert b3.parse_san("Qa4e4") == m_qa4e4

    # Cavalo cravado NÃO gera desambiguação para o outro cavalo!
    # Rei branco em e1, cavalo branco cravado em e2 (torre preta em e8), outro cavalo branco em g1 indo para f3:
    b_pinned = chess.Board("4r1k1/8/8/8/8/8/4N3/4K1N1 w - - 0 1")
    m_nf3 = chess.Move(chess.G1, chess.F3)
    assert b_pinned.san(m_nf3) == "Nf3"


def test_lichess_king_takes_rook_castling_in_parse_uci():
    b = chess.Board("r3k2r/8/8/8/8/8/8/R3K2R w KQkq - 0 1")
    m_wk = b.parse_uci("e1h1")
    assert m_wk.uci() == "e1g1"
    assert b.is_castling(m_wk)
    assert b.is_kingside_castling(m_wk)
    b.push(m_wk)
    assert b.piece_at(chess.G1) == chess.Piece(chess.KING, chess.WHITE)
    assert b.piece_at(chess.F1) == chess.Piece(chess.ROOK, chess.WHITE)

    m_bq = b.parse_uci("e8a8")
    assert m_bq.uci() == "e8c8"
    assert b.is_castling(m_bq)
    assert not b.is_kingside_castling(m_bq)
    b.push(m_bq)
    assert b.piece_at(chess.C8) == chess.Piece(chess.KING, chess.BLACK)
    assert b.piece_at(chess.D8) == chess.Piece(chess.ROOK, chess.BLACK)


def test_checkmate_stalemate_insufficient_repetition_fifty():
    # Mate do Louco
    b = chess.Board()
    for san in ("f3", "e5", "g4", "Qh4#"):
        b.push_san(san)
    assert b.is_check()
    assert b.is_checkmate()
    assert b.is_game_over()
    out = b.outcome()
    assert out is not None and out.termination == chess.Termination.CHECKMATE and out.winner == chess.BLACK
    assert b.result() == "0-1"

    # Afogamento
    bs = chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
    assert bs.is_stalemate()
    assert bs.outcome().termination == chess.Termination.STALEMATE
    assert bs.result() == "1/2-1/2"

    # Material insuficiente: K+B vs K+B na mesma cor de casa = insuficiente; cores opostas = suficiente
    b_insuf = chess.Board("4k3/5b2/8/8/8/2B5/8/4K3 w - - 0 1")  # f7 (clara) e c3 (escura)? f7:5+6=11(clara), c3:2+2=4(escura) -> cores opostas!
    assert not b_insuf.is_insufficient_material()
    b_same_color = chess.Board("4k3/4b3/8/8/8/2B5/8/4K3 w - - 0 1")  # e7:4+6=10(escura), c3:2+2=4(escura) -> mesma cor!
    assert b_same_color.is_insufficient_material()

    # Repetição tripla
    br = chess.Board()
    for u in ("g1f3", "g8f6", "f3g1", "f6g8", "g1f3", "g8f6", "f3g1"):
        br.push_uci(u)
    # Antes de f6g8 as pretas já podem reclamar repetição tripla!
    assert br.can_claim_threefold_repetition()
    br.push_uci("f6g8")
    assert br.is_repetition(3)
    assert br.can_claim_threefold_repetition()

    # 50 e 75 lances
    b50 = chess.Board("4k3/8/8/8/8/8/8/R3K3 w - - 100 60")
    assert b50.can_claim_fifty_moves()
    assert not b50.is_game_over(claim_draw=False)
    assert b50.is_game_over(claim_draw=True)
    b75 = chess.Board("4k3/8/8/8/8/8/8/R3K3 w - - 150 85")
    assert b75.is_game_over(claim_draw=False)
    assert b75.outcome().termination == chess.Termination.SEVENTYFIVE_MOVES


def test_board_status_validation():
    assert chess.Board().status() == chess.STATUS_VALID
    # Sem rei branco
    assert chess.Board("4k3/8/8/8/8/8/8/8 w - - 0 1").status() & chess.STATUS_NO_WHITE_KING
    # Peão na 1ª fileira
    assert chess.Board("4k3/8/8/8/8/8/8/P3K3 w - - 0 1").status() & chess.STATUS_PAWNS_ON_BACKRANK
    # Lado que não tem a vez já está em xeque
    assert chess.Board("4k3/8/8/8/8/8/8/4R1K1 w - - 0 1").status() & chess.STATUS_OPPOSITE_CHECK


def test_attackers_pieces_and_board_mutation():
    b = chess.Board()
    assert len(b.pieces(chess.PAWN, chess.WHITE)) == 8
    assert chess.E2 in b.pieces(chess.PAWN, chess.WHITE)
    assert set(b.attackers(chess.WHITE, chess.E3)) == {chess.D2, chess.F2}

    removed = b.remove_piece_at(chess.E2)
    assert removed == chess.Piece(chess.PAWN, chess.WHITE)
    assert b.piece_at(chess.E2) is None
    b.set_piece_at(chess.E4, removed)
    assert b.piece_at(chess.E4) == removed


def test_pgn_roundtrip_comments_setup_and_multigame():
    custom_fen = "r1bqkbnr/pppp1ppp/2n5/4p3/4P3/5N2/PPPP1PPP/RNBQKB1R w KQkq - 2 3"
    g = chess.pgn.Game()
    g.headers["Event"] = "Torneio RookHub"
    g.headers["White"] = "Jogador A"
    g.headers["Black"] = "Jogador B"
    g.headers["Result"] = "1-0"
    g.setup(chess.Board(custom_fen))

    n1 = g.add_variation(chess.Move.from_uci("f1b5"))
    n1.comments.append("[%clk 0:09:58]")
    n2 = n1.add_variation(chess.Move.from_uci("a7a6"))
    n2.comment = "incerto, pontuação 1.45"

    text = str(g) + "\n\n" + '[Event "Partida 2"]\n[Result "1/2-1/2"]\n\n1. d4 d5 1/2-1/2\n'
    stream = io.StringIO(text)

    g_read1 = chess.pgn.read_game(stream)
    assert g_read1 is not None and not g_read1.errors
    assert g_read1.headers["FEN"] == custom_fen
    assert g_read1.board().fen() == custom_fen
    nodes = list(g_read1.mainline())
    assert [n.move.uci() for n in nodes] == ["f1b5", "a7a6"]
    assert "[%clk 0:09:58]" in nodes[0].comment
    assert "incerto" in nodes[1].comment

    g_read2 = chess.pgn.read_game(stream)
    assert g_read2 is not None and not g_read2.errors
    assert g_read2.headers["Event"] == "Partida 2"
    assert [m.uci() for m in g_read2.mainline_moves()] == ["d2d4", "d7d5"]

    assert chess.pgn.read_game(stream) is None

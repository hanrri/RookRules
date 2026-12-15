"""
Testes Perft oficiais (Chess Programming Wiki) para garantir zero bugs na geração de lances legais:
  1. Posição Inicial (profundidade 1 a 4 — 197.281 nós; profundidade 5 opcional via script)
  2. Position 2 ("Kiwipete" de Peter McKenzie): roques sob ataque, en passant, capturas de torre tirando roque
  3. Position 3: finais de peões com cravada horizontal dupla de en passant (rei e torre na 4ª/5ª fileira)
  4. Position 4: promoções, subpromoções com xeque descoberto e roques assimétricos
  5. Position 5 (Perft Edwards): promoções em massa + xeque + roque
  6. Position 6 (Steven Edwards): simétrica tática
"""
import pytest
import rookrules as chess


@pytest.mark.parametrize(
    "depth, expected",
    [
        (1, 20),
        (2, 400),
        (3, 8902),
        (4, 197281),
    ],
)
def test_perft_initial_position(depth, expected):
    board = chess.Board()
    assert board.perft(depth) == expected


@pytest.mark.parametrize(
    "depth, expected",
    [
        (1, 48),
        (2, 2039),
        (3, 97862),
    ],
)
def test_perft_kiwipete(depth, expected):
    board = chess.Board("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1")
    assert board.perft(depth) == expected


@pytest.mark.parametrize(
    "depth, expected",
    [
        (1, 14),
        (2, 191),
        (3, 2812),
        (4, 43238),
    ],
)
def test_perft_horizontal_ep_pin_position3(depth, expected):
    board = chess.Board("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1")
    assert board.perft(depth) == expected


@pytest.mark.parametrize(
    "depth, expected",
    [
        (1, 6),
        (2, 264),
        (3, 9467),
    ],
)
def test_perft_promotions_and_castling_position4(depth, expected):
    board = chess.Board("r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1")
    assert board.perft(depth) == expected


@pytest.mark.parametrize(
    "depth, expected",
    [
        (1, 44),
        (2, 1486),
        (3, 62379),
    ],
)
def test_perft_position5(depth, expected):
    board = chess.Board("rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8")
    assert board.perft(depth) == expected


@pytest.mark.parametrize(
    "depth, expected",
    [
        (1, 46),
        (2, 2079),
        (3, 89890),
    ],
)
def test_perft_position6(depth, expected):
    board = chess.Board("r4rk1/1pp1qppp/p1np1n2/2b1p1B1/2B1P1b1/P1NP1N2/1PP1QPPP/R4RK1 w - - 0 10")
    assert board.perft(depth) == expected

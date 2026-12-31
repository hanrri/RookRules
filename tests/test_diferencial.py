"""
Compara o rookrules com o python-chess em partidas sorteadas, xadrez comum e Chess960.

O python-chess é GPL e entra só aqui, como referência; sem ele instalado, estes testes são pulados.
"""
import io
import random

import pytest

import rookrules as R
import rookrules.pgn as rpgn

C = pytest.importorskip("chess")
import chess.pgn as cpgn  # noqa: E402

if C is R:
    pytest.skip("chess é o alias do rookrules", allow_module_level=True)

def mesmos_problemas(r, c):
    """Os números das flags mudam entre versões do python-chess; os nomes em comum, não."""
    # O python-chess 2 acusa mais casos de xeque impossível (como o de um peão que nunca saiu do lugar)
    mais_rigido = int(C.__version__.split(".")[0]) >= 2 and bool(c.status() & C.STATUS_IMPOSSIBLE_CHECK)
    for nome in [n for n in dir(C) if n.startswith("STATUS_") and hasattr(R, n)]:
        if not (mais_rigido and nome == "STATUS_IMPOSSIBLE_CHECK"):
            assert bool(r.status() & getattr(R, nome)) == bool(c.status() & getattr(C, nome)), (nome, c.fen())
    assert mais_rigido or r.is_valid() == c.is_valid(), c.fen()


ucis = lambda ms: sorted(m.uci() for m in ms)
cm = lambda m: C.Move.from_uci(m.uci())


def conferir(r, c, rnd):
    assert r.fen() == c.fen()
    assert r.shredder_fen() == c.shredder_fen()
    assert r.epd(en_passant="xfen") == c.epd(en_passant="xfen")
    assert ucis(r.legal_moves) == ucis(c.legal_moves), c.fen()
    assert ucis(r.pseudo_legal_moves) == ucis(c.pseudo_legal_moves), c.fen()
    assert ucis(r.generate_legal_captures()) == ucis(c.generate_legal_captures())
    assert ucis(r.generate_castling_moves()) == ucis(c.generate_castling_moves()), c.fen()
    assert ucis(r.generate_legal_ep()) == ucis(c.generate_legal_ep())
    de, para = rnd.getrandbits(64), rnd.getrandbits(64)
    # no roque, o python-chess filtra pela casa da torre e o rookrules pelo destino do rei
    sem_roque = lambda b: ucis(m for m in b.generate_legal_moves(de, para) if not b.is_castling(m))
    assert sem_roque(r) == sem_roque(c)
    assert r.checkers_mask() == c.checkers_mask() and int(r.checkers()) == int(c.checkers())
    assert (r.occupied, list(r.occupied_co)) == (c.occupied, list(c.occupied_co))
    assert [r.pawns, r.knights, r.bishops, r.rooks, r.queens, r.kings] == [c.pawns, c.knights, c.bishops, c.rooks, c.queens, c.kings]
    for sq in range(64):
        assert r.attacks_mask(sq) == c.attacks_mask(sq)
        for cor in (True, False):
            assert r.attackers_mask(cor, sq) == c.attackers_mask(cor, sq)
            assert r.pin_mask(cor, sq) == c.pin_mask(cor, sq), (c.fen(), cor, sq)
            assert r.is_pinned(cor, sq) == c.is_pinned(cor, sq)
    for cor in (True, False):
        assert r.has_castling_rights(cor) == c.has_castling_rights(cor)
        assert r.has_kingside_castling_rights(cor) == c.has_kingside_castling_rights(cor)
        assert r.has_queenside_castling_rights(cor) == c.has_queenside_castling_rights(cor)
        assert r.has_insufficient_material(cor) == c.has_insufficient_material(cor), c.fen()
    assert r.is_insufficient_material() == c.is_insufficient_material()
    assert r.has_pseudo_legal_en_passant() == c.has_pseudo_legal_en_passant()
    assert r.mirror().fen() == c.mirror().fen()
    assert r.transform(R.flip_horizontal).board_fen() == c.transform(C.flip_horizontal).board_fen()
    mesmos_problemas(r, c)
    ro, co = r.outcome(claim_draw=True), c.outcome(claim_draw=True)
    assert (ro and (ro.termination.name, ro.winner)) == (co and (co.termination.name, co.winner)), c.fen()
    for m in rnd.sample(list(r.legal_moves), min(6, len(r.legal_moves))):
        assert r.san(m) == c.san(cm(m))
        assert r.lan(m) == c.lan(cm(m))
        assert r.uci(m) == c.uci(cm(m))
        assert r.gives_check(m) == c.gives_check(cm(m))
        assert r.is_zeroing(m) == c.is_zeroing(cm(m))
        assert r.is_irreversible(m) == c.is_irreversible(cm(m)), (c.fen(), m)
        assert r.parse_san(r.san(m)) == m and r.parse_san(r.lan(m)) == m
        assert r.find_move(m.from_square, m.to_square, m.promotion) == m
    for m in r.pseudo_legal_moves:
        assert r.is_into_check(m) == c.is_into_check(cm(m)), (c.fen(), m)


@pytest.mark.parametrize("semente", range(24))
def test_partidas_sorteadas(semente):
    rnd = random.Random(semente)
    if semente % 2:
        n = rnd.randrange(960)
        r, c = R.Board.from_chess960_pos(n), C.Board.from_chess960_pos(n)
    else:
        r, c = R.Board(), C.Board()
    inicio = r.fen()
    for _ in range(90):
        conferir(r, c, rnd)
        if not r.legal_moves or r.is_insufficient_material():
            break
        # roques, capturas e promoções são raros no sorteio puro: ganham preferência
        ms = list(r.legal_moves)
        bons = [m for m in ms if r.is_castling(m) or m.promotion or r.is_en_passant(m)]
        m = rnd.choice(bons if bons and rnd.random() < .6 else ms)
        r.push(m)
        c.push(cm(m))
    assert r.root().fen() == inicio
    assert R.Board(inicio, chess960=bool(semente % 2)).variation_san(r.move_stack) == \
        C.Board(inicio, chess960=bool(semente % 2)).variation_san([cm(m) for m in r.move_stack])
    jogo = rpgn.Game.from_board(r)
    lido = cpgn.read_game(io.StringIO(str(jogo)))
    assert not lido.errors and [m.uci() for m in lido.mainline_moves()] == [m.uci() for m in r.move_stack]
    volta = rpgn.read_game(io.StringIO(str(cpgn.Game.from_board(c))))
    assert not volta.errors and list(volta.mainline_moves()) == r.move_stack
    while r.move_stack:                     # desfazer tudo devolve a posição exata
        r.pop()
    assert r.fen() == inicio


def test_material_sorteado():
    """Poucas peças em casas sorteadas: xeques duplos, cravadas e finais sem material."""
    rnd = random.Random(7)
    for _ in range(400):
        casas = rnd.sample(range(64), rnd.randint(2, 7))
        pecas = {casas[0]: "K", casas[1]: "k"}
        pecas |= {sq: rnd.choice("PNBRQpnbrq" if 8 <= sq < 56 else "NBRQnbrq") for sq in casas[2:]}
        r, c = R.Board(None), C.Board(None)
        r.set_piece_map({sq: R.Piece.from_symbol(s) for sq, s in pecas.items()})
        c.set_piece_map({sq: C.Piece.from_symbol(s) for sq, s in pecas.items()})
        r.turn = c.turn = rnd.random() < .5
        for cor in (True, False):
            assert r.has_insufficient_material(cor) == c.has_insufficient_material(cor), c.fen()
            assert [r.pin_mask(cor, sq) for sq in range(64)] == [c.pin_mask(cor, sq) for sq in range(64)]
        assert r.checkers_mask() == c.checkers_mask()
        mesmos_problemas(r, c)
        assert ucis(r.legal_moves) == ucis(c.legal_moves), c.fen()


def test_xeque_depois_de_avanco_duplo():
    rnd, vistos = random.Random(5), 0
    for _ in range(3000):
        casas = rnd.sample([sq for sq in range(64) if sq not in (12, 20, 28)], 4)
        r, c = R.Board(None), C.Board(None)
        pecas = {casas[0]: "k", casas[1]: "K", casas[2]: rnd.choice("BRQN"), casas[3]: rnd.choice("BRQN"), 28: "P"}
        r.set_piece_map({sq: R.Piece.from_symbol(s) for sq, s in pecas.items()})
        c.set_piece_map({sq: C.Piece.from_symbol(s) for sq, s in pecas.items()})
        r.turn = c.turn = False
        r.ep_square = c.ep_square = 20
        impossivel = bool(r.status() & R.STATUS_IMPOSSIBLE_CHECK)
        # conferido pela definição: antes de e2-e4, o rei preto não podia estar em xeque com a vez das brancas
        c.remove_piece_at(28)
        c.set_piece_at(12, C.Piece.from_symbol("P"))
        assert impossivel == (r.is_check() and c.is_check()), r.fen()
        vistos += impossivel
    assert vistos > 100


def test_geometria():
    for a in range(64):
        for b in range(64):
            assert R.between(a, b) == C.between(a, b) and R.ray(a, b) == C.ray(a, b)
            assert R.square_knight_distance(a, b) == C.square_knight_distance(a, b) or {a, b} & {0, 7, 56, 63}
            assert R.square_manhattan_distance(a, b) == C.square_manhattan_distance(a, b)
    rnd = random.Random(1)
    for m in [rnd.getrandbits(64) for _ in range(50)]:
        for nome in ("flip_vertical", "flip_horizontal", "flip_diagonal", "flip_anti_diagonal", "rotate_90", "rotate_180", "rotate_270"):
            assert not hasattr(C, nome) or getattr(R, nome)(m) == getattr(C, nome)(m), nome
        assert list(R.scan_reversed(m)) == list(C.scan_reversed(m)) and R.lsb(m) == C.lsb(m) and R.msb(m) == C.msb(m)
    for nome in dir(C):
        if nome in ("BB_KNIGHT_ATTACKS", "BB_KING_ATTACKS", "BB_PAWN_ATTACKS"):
            assert getattr(R, nome) == getattr(C, nome), nome
        elif nome.startswith("BB_") and isinstance(getattr(C, nome), (int, list)) and hasattr(R, nome):
            assert list(getattr(R, nome)) == list(getattr(C, nome)) if isinstance(getattr(C, nome), list) else getattr(R, nome) == getattr(C, nome), nome


def test_as_960_posicoes():
    for n in range(960):
        r = R.Board.from_chess960_pos(n)
        assert r.fen() == C.Board.from_chess960_pos(n).fen()
        assert n % 40 or r.chess960_pos() == n


def test_epd():
    epd = 'r1bqkb1r/pppp1ppp/2n2n2/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - bm O-O Ng5; id "teste; 1"; ce 35; pv O-O Nxe4;'
    r, ro = R.Board.from_epd(epd)
    c, co = C.Board.from_epd(epd)
    assert r.fen() == c.fen() and ro["id"] == co["id"] and ro["ce"] == co["ce"]
    assert ucis(ro["bm"]) == ucis(co["bm"]) and ucis(ro["pv"]) == ucis(co["pv"])
    assert R.Board.from_epd(r.epd(**ro))[1] == ro


def test_anotacoes_do_pgn():
    pgn = ('[Event "x"]\n\n1. e4! { [%clk 0:03:00] [%eval 0.25,12] oi } e5?? { [%eval #-3] [%cal Ge2e4,Rd1h5][%csl Yf7] } '
           '(1... c5 { boa } 2. Nf3 (2. c3 d5) 2... d6) 2. Qh5 { [%clk 0:02:58.7] [%emt 0:00:01] } *\n')
    r, c = rpgn.read_game(io.StringIO(pgn)), cpgn.read_game(io.StringIO(pgn))
    for a, b in zip(r.mainline(), c.mainline(), strict=True):
        assert (a.clock(), a.emt(), a.eval_depth(), a.nags, a.ply(), a.turn(), a.san(), a.uci()) == \
            (b.clock(), b.emt(), b.eval_depth(), b.nags, b.ply(), b.turn(), b.san(), b.uci())
        assert str(a.eval() and a.eval().white()) == str(b.eval() and b.eval().white())
        assert [(x.tail, x.head, x.color) for x in a.arrows()] == [(x.tail, x.head, x.color) for x in b.arrows()]
    assert str(cpgn.read_game(io.StringIO(str(r)))) == str(c)

"""O que entrou na 0.2.0, sem depender do python-chess nem de motor instalado."""
import io
import subprocess
import sys
from pathlib import Path

import pytest

import rookrules as chess
import rookrules.engine as engine
import rookrules.pgn as pgn
from rookrules.compat import o_que_falta

FALSO = [sys.executable, "-u", str(Path(__file__).with_name("motor_falso.py"))]


def ler(texto):
    return pgn.read_game(io.StringIO(texto))


# ---------- tabuleiro ----------

def test_xeque_cravada_e_ataques():
    b = chess.Board("4k3/8/8/8/1b6/2N5/8/4K2R w K - 0 1")
    assert b.is_pinned(chess.WHITE, chess.C3) and chess.B4 in b.pin(chess.WHITE, chess.C3)
    assert not b.is_pinned(chess.WHITE, chess.H1)
    assert b.gives_check(chess.Move.from_uci("h1h8")) and not b.gives_checkmate(chess.Move.from_uci("h1h8"))
    b.push_san("Rh8+")
    assert b.checkers() == {chess.H8} and chess.E8 in b.attacks(chess.H8)


def test_erros_dizem_o_que_houve():
    b = chess.Board("4k3/8/8/8/8/8/8/R3K2R w - - 0 1")
    for san, erro in (("Nf3", chess.IllegalMoveError), ("Zz9", chess.InvalidMoveError)):
        with pytest.raises(erro):
            b.parse_san(san)
    with pytest.raises(chess.AmbiguousMoveError):
        chess.Board("4k3/8/8/8/8/8/4K3/R6R w - - 0 1").parse_san("Rd1")
    with pytest.raises(chess.InvalidMoveError):
        chess.Move.from_uci("e2z9")
    with pytest.raises(chess.IllegalMoveError):
        b.parse_uci("e1e8")
    assert issubclass(chess.IllegalMoveError, ValueError)


def test_captura_de_peao_precisa_da_coluna():
    b = chess.Board("4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1")
    assert b.parse_san("exd5") == b.parse_san("ed5") == b.parse_san("e4-d5")
    with pytest.raises(chess.IllegalMoveError):
        b.parse_san("d5")


def test_chess960():
    b = chess.Board.from_chess960_pos(518)
    assert b.board_fen() == chess.STARTING_BOARD_FEN
    for san in ("e4", "e5", "Nf3", "Nc6", "Bc4", "Bc5"):
        b.push_san(san)
    antes = b.fen()
    assert b.parse_uci("e1g1").uci() == "e1h1" and b.san(b.parse_uci("e1h1")) == "O-O"
    b.push_uci("e1h1")
    assert b.piece_at(chess.G1).symbol() == "K" and b.piece_at(chess.F1).symbol() == "R" and not b.piece_at(chess.H1)
    b.pop()
    assert b.fen() == antes
    # rei que não sai do lugar e torre que passa por cima
    b = chess.Board("4k3/8/8/8/8/8/8/5RKR w HF - 0 1", chess960=True)
    b.push_san("O-O-O")
    assert b.board_fen() == "4k3/8/8/8/8/8/8/2KR3R"
    # a torre que sai abre a fileira: roque proibido
    assert not list(chess.Board("4k3/8/8/8/8/8/8/qR1K4 w B - 0 1", chess960=True).generate_castling_moves())


def test_utilidades():
    b = chess.Board()
    b.push_san("e4")
    assert b.variation_san([chess.Move.from_uci(u) for u in ("e7e5", "g1f3")]) == "1...e5 2. Nf3"
    with pytest.raises(chess.IllegalMoveError):
        b.variation_san([chess.Move.from_uci("e2e4")])
    assert b.mirror().mirror() == b and b.root() == chess.Board() and len(b.move_stack) == 1
    assert chess.Board("8/P6k/8/8/8/8/8/K7 w - - 0 1").find_move(chess.A7, chess.A8).promotion == chess.QUEEN
    assert chess.Board().unicode().splitlines()[-1] == "♖ ♘ ♗ ♕ ♔ ♗ ♘ ♖"


def test_conjunto_de_casas():
    a, b = chess.SquareSet([chess.A1, chess.B2]), chess.SquareSet(chess.BB_RANK_1)
    assert a & b == {chess.A1} and len(a | b) == 9 and a - b == {chess.B2} and a ^ a == chess.SquareSet()
    assert chess.SquareSet.between(chess.A1, chess.D4) == {chess.B2, chess.C3} and a.issubset(chess.BB_DARK_SQUARES)
    assert a.pop() == chess.A1 and list(a) == [chess.B2] and len(~a) == 63


# ---------- PGN ----------

def test_anotacoes_vao_e_voltam():
    j = pgn.Game()
    no = j.add_line([chess.Move.from_uci("e2e4")], comment="boa")
    no.set_clock(178.7)
    no.set_eval(engine.PovScore(engine.Mate(-3), chess.BLACK), 20)
    no.set_arrows([(chess.E2, chess.E4), pgn.Arrow(chess.D5, chess.D5, "red")])
    lido = ler(str(j)).next()
    assert lido.clock() == 178.7 and lido.eval().white() == engine.Mate(3) and lido.eval_depth() == 20
    assert {(a.tail, a.head, a.color) for a in lido.arrows()} == {(12, 28, "green"), (35, 35, "red")} and "boa" in lido.comment
    no.set_clock(60)
    no.set_eval(None)
    assert no.comment.count("%clk") == 1 and no.clock() == 60 and no.eval() is None


def test_variantes():
    j = ler("1. e4 (1. d4 d5 (1... Nf6 2. c4) 2. c4) (1. c4) 1... e5!? *")
    assert [n.san() for n in j.variations] == ["e4", "d4", "c4"] and j.next().next().nags == {pgn.NAG_SPECULATIVE_MOVE}
    j.promote_to_main(chess.Move.from_uci("c2c4"))
    j.remove_variation(1)
    assert [n.uci() for n in j.variations] == ["c2c4", "d2d4"] and j.variation(1).starts_variation() and not j.variation(1).next().is_mainline()
    assert str(ler(str(j))) == str(j)
    assert j.accept(pgn.StringExporter(headers=False, variations=False)) == "1. c4 *"


def test_partida_muito_longa():
    j = pgn.Game()
    voltas = [chess.Move.from_uci(u) for u in ("g1f3", "g8f6", "f3g1", "f6g8")]
    j.add_line(voltas[i % 4] for i in range(1500))
    lido = ler(str(j))
    assert len(list(lido.mainline())) == 1500 and not lido.errors


def test_varias_partidas_e_arquivo_que_nao_volta():
    texto = '[White "A"]\n\n[White "B"]\n[Black "C"]\n\n1. e4 { [Event "falso"] }\n\n[White "D"] [Black "E"]\n1. d4 1-0\n1. c4 *\n'

    class SoAnda(io.StringIO):
        def tell(self):
            raise OSError
    for tipo in (io.StringIO, SoAnda):
        f = tipo(texto)
        jogos = list(iter(lambda: pgn.read_game(f), None))
        assert [(j.headers["White"], len(list(j.mainline()))) for j in jogos] == [("A", 0), ("B", 1), ("D", 1), ("?", 1)]
        assert jogos[2].headers["Black"] == "E" and jogos[2].headers["Result"] == "1-0"
    f = io.StringIO(texto)
    assert pgn.skip_game(f) and pgn.read_headers(f)["White"] == "B" and pgn.skip_game(f) and pgn.skip_game(f) and not pgn.skip_game(f)


def test_chave_no_comentario_nao_quebra_o_arquivo():
    j = pgn.Game()
    j.add_variation(chess.Move.from_uci("e2e4"), comment="a } b")
    assert len(list(ler(str(j)).mainline())) == 1 and not ler(str(j)).errors


# ---------- motor ----------

def test_ordem_das_avaliacoes():
    Cp, Mate = engine.Cp, engine.Mate
    certa = [Mate(0), Mate(-1), Mate(-5), Cp(-300), Cp(0), Cp(300), Mate(5), Mate(1), engine.MateGiven]
    assert sorted(reversed(certa)) == certa and [-x for x in reversed(certa)] == certa
    assert Mate(3).score(mate_score=1000) == 997 and Mate(-3).score(mate_score=1000) == -997 and Mate(3).score() is None
    p = engine.PovScore(Cp(50), chess.BLACK)
    assert p.white() == Cp(-50) and p.black() == Cp(50) and str(p.white()) == "-50"


def test_motor():
    b = chess.Board()
    b.push_san("e4")
    with engine.SimpleEngine.popen_uci(FALSO) as m:
        assert m.id["name"] == "Falso 1.0" and m.options["Estilo"]["var"] == ["Calmo", "Muito Ousado"]
        m.configure({"hash": 32})
        with pytest.raises(engine.EngineError):
            m.configure({"NaoTem": 1})
        info = m.analyse(b, engine.Limit(time=0.1))
        assert info["score"].white() == engine.Cp(-20) and b.variation_san(info["pv"]) == "1...e5 2. Nf3" and info["time"] == 0.015
        assert "position startpos moves e2e4" in info["string"] and "setoption name Hash value 32" in info["string"] and "go movetime 100" in info["string"]
        duas = m.analyse(b, engine.Limit(depth=2), multipv=2)
        assert [i["score"].relative for i in duas] == [engine.Cp(20), engine.Mate(-3)]
        r = m.play(b, engine.Limit(depth=1))
        assert r.move.uci() == "e7e5" and r.ponder.uci() == "g1f3"
        assert m.play(b, engine.Limit(mate=1)).move is None
        with m.analysis(b) as a:                 # sem limite: sair do bloco para o motor
            assert next(iter(a))
        assert a.best.move.uci() == "e7e5"
        with pytest.raises(engine.EngineTerminatedError):
            m.analyse(b, engine.Limit(nodes=1))
        with pytest.raises(engine.EngineTerminatedError):
            m.ping()


def test_motor_que_nao_responde():
    with pytest.raises(TimeoutError):
        engine.SimpleEngine.popen_uci([sys.executable, "-c", "input(); input()"], timeout=0.3)
    with pytest.raises(FileNotFoundError):
        engine.SimpleEngine.popen_uci("/nao/existe")


# ---------- o que falta ----------

def test_o_que_falta():
    codigo = ("import chess\nimport chess.svg\nfrom chess import pgn, polyglot\nimport chess.engine as eng\n"
              "b = chess.Board()\nchess.svg.board(b)\neng.SimpleEngine.popen_uci('x')\neng.XBoardProtocol\npgn.read_game\nb.push_xboard('e2e4')\nchess.Board.turn\n")
    assert o_que_falta(codigo) == [(2, "chess.svg"), (3, "chess.polyglot"), (6, "chess.svg"), (8, "chess.engine.XBoardProtocol"), (10, ".push_xboard")]
    assert o_que_falta("import outra\noutra.svg\nx.xboard()") == []


def test_alias_em_outro_processo():
    r = subprocess.run([sys.executable, "-c", "from rookrules.compat import instalar_alias_chess as i; i()\n"
                        "import chess, chess.pgn, chess.engine\nprint(chess.engine.Cp(5), chess.pgn.Game().board().fen() == chess.STARTING_FEN)"],
                       capture_output=True, text=True, env={"PYTHONPATH": str(Path(chess.__file__).parents[1])})
    assert r.stdout == "+5 True\n", r.stderr

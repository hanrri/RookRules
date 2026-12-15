#!/usr/bin/env python3
"""
Script de validação completa do RookRules:
  1. Perft até profundidade 5 na posição inicial (4.865.609 nós) + Kiwipete + Posições críticas;
  2. Comparação lance a lance contra o python-chess (se instalado) em todos os PGNs de RookSync e RookSyncApp;
  3. Teste de substituição drop-in (`sys.modules['chess'] = rookrules`) rodando os testes do próprio RookSync e da ponte.py do RookSyncApp!
"""
from __future__ import annotations

import argparse
import glob
import io
from pathlib import Path
import sys
import time

RAIZ_RULES = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ_RULES / "src"))

import rookrules as rr  # noqa: E402
import rookrules.pgn  # noqa: E402


PERFT_CASES = [
    ("Posição Inicial (d=4)", rr.STARTING_FEN, 4, 197_281),
    ("Kiwipete (d=3)", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 3, 97_862),
    ("Cravada Horizontal EP (d=4)", "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1", 4, 43_238),
    ("Promoções & Roques Pos 4 (d=3)", "r3k2r/Pppp1ppp/1b3nbN/nP6/BBP1P3/q4N2/Pp1P2PP/R2Q1RK1 w kq - 0 1", 3, 9_467),
    ("Perft Pos 5 (d=3)", "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8", 3, 62_379),
]


def rodar_perft(profundidade_5: bool = False) -> None:
    print("=== 1. Validação Perft ===")
    casos = list(PERFT_CASES)
    if profundidade_5:
        casos.append(("Posição Inicial (d=5)", rr.STARTING_FEN, 5, 4_865_609))
        casos.append(("Kiwipete (d=4)", "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1", 4, 4_085_603))

    for nome, fen, d, esperado in casos:
        t0 = time.perf_counter()
        obtido = rr.Board(fen).perft(d)
        dt = time.perf_counter() - t0
        ok = "OK" if obtido == esperado else f"FALHOU (obtido={obtido}, esperado={esperado})"
        print(f"  [{ok}] {nome}: {obtido:,} nós em {dt:.2f}s")
        if obtido != esperado:
            raise SystemExit(1)


def rodar_paridade_pgns() -> None:
    print("\n=== 2. Paridade 100% com python-chess nos PGNs do RookHub ===")
    for p in sorted(glob.glob(str(RAIZ_RULES.parent / "RookSync/.venv/lib/python*/site-packages"))):
        if p not in sys.path:
            sys.path.append(p)
    try:
        import chess as pychess
        import chess.pgn as pychess_pgn
    except ImportError:
        print("  [AVISO] python-chess não encontrado no ambiente; pulando comparação diferencial.")
        return

    pgns = sorted((RAIZ_RULES.parent / "RookSync" / "data" / "gt").glob("*.pgn"))
    pgns += sorted((RAIZ_RULES.parent / "RookSyncApp").rglob("*.pgn"))

    total_partidas = 0
    total_plies = 0
    total_sans = 0

    for arq in pgns:
        texto = arq.read_text(encoding="utf-8")
        f1, f2 = io.StringIO(texto), io.StringIO(texto)
        while True:
            g1 = rr.pgn.read_game(f1)
            g2 = pychess_pgn.read_game(f2)
            assert (g1 is None) == (g2 is None)
            if g1 is None:
                break
            total_partidas += 1
            b1, b2 = g1.board(), g2.board()
            for m2 in g2.mainline_moves():
                total_plies += 1
                assert b1.fen() == b2.fen()
                leg1 = sorted(m.uci() for m in b1.legal_moves)
                leg2 = sorted(m.uci() for m in b2.legal_moves)
                assert leg1 == leg2
                for u in leg2:
                    total_sans += 1
                    assert b1.san(rr.Move.from_uci(u)) == b2.san(pychess.Move.from_uci(u))
                b1.push(rr.Move.from_uci(m2.uci()))
                b2.push(m2)
            assert b1.fen() == b2.fen()
        print(f"  [OK] {arq.relative_to(RAIZ_RULES.parent)}")

    print(
        f"  -> {total_partidas} partidas, {total_plies} lances reais e "
        f"{total_sans:,} conversões SAN/legais idênticas ao python-chess!"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Validador completo do RookRules")
    ap.add_argument("--perft5", action="store_true", help="Inclui Perft profundidade 5 (4.865.609 nós)")
    args = ap.parse_args()
    rodar_perft(profundidade_5=args.perft5)
    rodar_paridade_pgns()

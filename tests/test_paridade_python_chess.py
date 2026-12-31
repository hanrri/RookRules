"""
Validação diferencial 100% contra o `python-chess` (usado apenas em ambiente de dev/teste,
nunca empacotado nem importado pela biblioteca `rookrules`) sobre:
  - Todos os PGNs reais gravados de `RookSync/data/gt/*.pgn` (`p01`..`p11` e `roteiro_especiais.pgn`);
  - Eventuais PGNs de exemplo do `RookSyncApp`.

Para cada partida e cada ply, confere que `rookrules` e `python-chess` produzem EXATAMENTE:
  1. Mesmo FEN e EPD;
  2. Mesmo conjunto de lances legais (em UCI);
  3. Mesmo SAN para TODOS os lances legais daquela posição;
  4. Mesmo `parse_san(san)` de volta para cada lance legal;
  5. Mesmo estado de `is_check()`, `is_checkmate()`, `is_stalemate()`, `is_insufficient_material()`,
     `can_claim_threefold_repetition()`, `can_claim_fifty_moves()`, `is_game_over()` e `result()`;
  6. Mesmos classificadores `is_capture(m)`, `is_en_passant(m)`, `is_castling(m)`, `is_kingside_castling(m)`
     e mesmos `attackers(color, sq)` nas casas de destino.
"""
import glob
import io
from pathlib import Path
import sys

import pytest
import rookrules as rr
import rookrules.pgn

# Tenta localizar o python-chess do ambiente local ou do .venv do RookSync apenas para o teste diferencial
_ROOKSYNC_SITE = sorted(
    # só serve a do mesmo Python que está rodando os testes
    glob.glob(str(Path(__file__).resolve().parents[2] / "RookSync/.venv/lib"
                  / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"))
)
for _p in _ROOKSYNC_SITE:
    if _p not in sys.path:
        sys.path.append(_p)

pychess = pytest.importorskip("chess")
import chess.pgn as pychess_pgn  # noqa: E402


def _coletar_arquivos_pgn() -> list[Path]:
    raiz_hub = Path(__file__).resolve().parents[2]
    arquivos = sorted((raiz_hub / "RookSync" / "data" / "gt").glob("*.pgn"))
    arquivos += sorted((raiz_hub / "RookSyncApp").rglob("*.pgn"))
    return [p for p in arquivos if p.is_file()]


@pytest.mark.parametrize("caminho_pgn", _coletar_arquivos_pgn(), ids=lambda p: p.name)
def test_paridade_100_porcento_contra_python_chess_nos_pgns_gravados(caminho_pgn: Path):
    texto = caminho_pgn.read_text(encoding="utf-8")
    f_rr = io.StringIO(texto)
    f_pc = io.StringIO(texto)

    partidas_lidas = 0
    while True:
        g_rr = rr.pgn.read_game(f_rr)
        g_pc = pychess_pgn.read_game(f_pc)
        assert (g_rr is None) == (g_pc is None)
        if g_rr is None:
            break

        partidas_lidas += 1
        assert not g_rr.errors, f"Erros ao ler {caminho_pgn}: {g_rr.errors}"

        b_rr = g_rr.board()
        b_pc = g_pc.board()

        moves_rr = [m.uci() for m in g_rr.mainline_moves()]
        moves_pc = [m.uci() for m in g_pc.mainline_moves()]
        assert moves_rr == moves_pc, f"Sequência de lances divergiu em {caminho_pgn.name}"

        for ply_idx, uci in enumerate(moves_pc):
            assert b_rr.fen() == b_pc.fen(), f"FEN divergiu em {caminho_pgn.name} ply {ply_idx}"
            assert b_rr.epd() == b_pc.epd(), f"EPD divergiu em {caminho_pgn.name} ply {ply_idx}"
            assert b_rr.status() == b_pc.status()

            legais_rr = sorted(m.uci() for m in b_rr.legal_moves)
            legais_pc = sorted(m.uci() for m in b_pc.legal_moves)
            assert legais_rr == legais_pc, f"Lances legais divergiram em {caminho_pgn.name} ply {ply_idx}"

            # Conferir SAN e classificadores para TODOS os lances legais da posição!
            for u in legais_pc:
                m_r = rr.Move.from_uci(u)
                m_p = pychess.Move.from_uci(u)
                san_r = b_rr.san(m_r)
                san_p = b_pc.san(m_p)
                assert san_r == san_p, f"SAN divergiu para {u} em {b_pc.fen()}: {san_r} != {san_p}"
                assert b_rr.parse_san(san_r) == m_r
                assert b_rr.is_capture(m_r) == b_pc.is_capture(m_p)
                assert b_rr.is_en_passant(m_r) == b_pc.is_en_passant(m_p)
                assert b_rr.is_castling(m_r) == b_pc.is_castling(m_p)
                assert b_rr.is_kingside_castling(m_r) == b_pc.is_kingside_castling(m_p)

            assert b_rr.is_check() == b_pc.is_check()
            assert b_rr.is_checkmate() == b_pc.is_checkmate()
            assert b_rr.is_stalemate() == b_pc.is_stalemate()
            assert b_rr.is_insufficient_material() == b_pc.is_insufficient_material()
            assert b_rr.can_claim_threefold_repetition() == b_pc.can_claim_threefold_repetition()
            assert b_rr.can_claim_fifty_moves() == b_pc.can_claim_fifty_moves()
            assert b_rr.is_game_over() == b_pc.is_game_over()
            assert b_rr.result() == b_pc.result()

            mv_rr = rr.Move.from_uci(uci)
            mv_pc = pychess.Move.from_uci(uci)
            assert set(b_rr.attackers(rr.WHITE, mv_rr.to_square)) == set(b_pc.attackers(pychess.WHITE, mv_pc.to_square))
            assert set(b_rr.attackers(rr.BLACK, mv_rr.to_square)) == set(b_pc.attackers(pychess.BLACK, mv_pc.to_square))

            b_rr.push(mv_rr)
            b_pc.push(mv_pc)

        # Posição final após o último lance
        assert b_rr.fen() == b_pc.fen()
        assert b_rr.epd() == b_pc.epd()
        assert b_rr.is_checkmate() == b_pc.is_checkmate()
        assert b_rr.is_game_over() == b_pc.is_game_over()
        assert b_rr.result() == b_pc.result()

    assert partidas_lidas >= 1

# RookRules

[![tests](https://github.com/hanrri/RookRules/actions/workflows/tests.yml/badge.svg)](https://github.com/hanrri/RookRules/actions/workflows/tests.yml) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![License: MIT](https://img.shields.io/badge/license-MIT-green)

Motor próprio, leve e **100% livre de GPL (licença MIT)** para regras de xadrez em Python puro, criado para substituir o `python-chess` (GPL-3.0+) nos produtos do ecossistema **RookHub** (`RookSyncApp`, `RookSync` e `DeltaChess`).

---

## O que implementa

- **Tabuleiro e Estado (`rookrules.Board`)**:
  - Representação de 64 casas (`0 = a1` .. `63 = h8`), cores (`WHITE`, `BLACK`), peças (`PAWN`..`KING`), direitos de roque, casa *en passant* e contadores de 50 lances e lance cheio.
  - Leitura, escrita e validação rigorosa de **FEN** e **EPD** (`board.fen()`, `board.epd()`, `board.status()`), filtrando *en passant* estritamente legal conforme padrão FIDE/X-FEN.
- **Geração Exata de Lances Legais (`board.legal_moves`)**:
  - Xeque, cravadas absolutas, roques sem atravessar ou sair de ataque, promoções/subpromoções e *en passant* (incluindo o caso clássico de cravada horizontal dupla na 4ª/5ª fileira).
  - Validado com testes **Perft** oficiais da *Chess Programming Wiki*.
- **Conversão Bidirecional `UCI ↔ SAN`**:
  - `board.san(move)`, `board.parse_san(san)`, `board.push_san(san)`: desambiguação mínima exata (coluna, fileira ou casa inteira, ignorando peças cravadas que não podem ir legalmente ao destino) e sufixos `+` / `#`.
  - `board.parse_uci(uci)`, `board.push_uci(uci)`: inclui conversão automática do roque estilo Board API do Lichess (`e1h1`, `e1a1`, `e8h8`, `e8a8` → `e1g1`, `e1c1`, `e8g8`, `e8c8`).
- **Detecção Completa de Fim de Jogo**:
  - Xeque-mate, afogamento, material insuficiente FIDE (incluindo bispos de mesma cor), repetição tripla/quíntupla e regra dos 50/75 lances (`outcome()`, `is_game_over()`, `result()`).
- **Leitura e Escrita de PGN (`rookrules.pgn`)**:
  - `Game`, `read_game`, tags *Seven Tag Roster*, `[SetUp "1"]` + `[FEN "..."]`, comentários `{ ... }` (como `[%clk 0:03:00]` de transmissões do Lichess), variantes `( ... )` e múltiplas partidas por arquivo.
  - Anotações do comentário: `node.clock()`, `node.eval()`, `node.emt()`, `node.arrows()` e os `set_*` correspondentes.
  - Edição da árvore (`add_line`, `promote`, `remove_variation`), `Game.from_board`, `read_headers`, `skip_game` e visitantes (`StringExporter`, `FileExporter`).
- **Compatibilidade Drop-in (`rookrules.compat`)**:
  - Permite substituir `import chess`, `import chess.pgn` e `import chess.engine` sem reescrever os módulos consumidores de imediato.
  - `python -m rookrules.compat pasta/` lista o que um projeto usa do `python-chess` e ainda não existe aqui.
- **Chess960**: `Board(fen, chess960=True)`, `Board.from_chess960_pos(518)`, FEN de Shredder e roque em notação rei-na-torre.
- **Ataques e máscaras de bits**: `attacks`, `attackers`, `checkers`, `pin`, `is_pinned`, `gives_check`, `SquareSet` com operações de conjunto, `between`, `ray`, `mirror`, `transform` e constantes `BB_*`.
- **Motores UCI (`rookrules.engine`)**: `SimpleEngine.popen_uci`, `analyse` (com `multipv`), `play`, `configure`, `Limit`, `Cp`, `Mate` e `PovScore`.

### O que ainda não tem

Desenho em SVG, livros Polyglot, tabelas de finais (Syzygy e Gaviota), variantes (Atomic, Crazyhouse...), motores XBoard e a versão `async` dos motores.

---

## Estrutura

```text
RookRules/
├── LICENSE                         # Licença MIT
├── pyproject.toml                  # Pacote instalável (zero dependências de runtime)
├── src/
│   └── rookrules/
│       ├── __init__.py             # Exportações públicas compatíveis
│       ├── core.py                 # Board, Move, Piece, FEN/EPD, SAN/UCI, Perft, Status
│       ├── bits.py                 # Máscaras de 64 bits e geometria das casas
│       ├── pgn.py                  # Game, GameNode, Headers, read_game, exportação
│       ├── engine.py               # Conversa com motores UCI (Stockfish, Arasan...)
│       └── compat.py               # Alias do chess e lista do que falta em um projeto
├── scripts/
│   └── validar_tudo.py             # Perft + paridade 100% nos PGNs reais do RookHub
└── tests/
    ├── test_perft.py               # Posição inicial, Kiwipete, Cravada EP, Promoções
    ├── test_api_e_pgn.py           # Testes unitários de FEN, SAN, Lichess roque, Fim, PGN
    ├── test_robustez.py            # Chess960, PGN anotado, motor de mentira, compat
    ├── test_diferencial.py         # Partidas sorteadas contra python-chess (comum e Chess960)
    └── test_paridade_python_chess.py # Teste diferencial ply-a-ply contra python-chess
```

---

## Exemplo com motor

```python
import rookrules as chess
from rookrules.engine import Limit, SimpleEngine

tab = chess.Board()
with SimpleEngine.popen_uci("stockfish") as motor:
    info = motor.analyse(tab, Limit(time=0.5))
    print(info["score"].white(), tab.variation_san(info["pv"]))
```

---

## Como rodar a validação

```bash
# Suíte completa. Sem o python-chess instalado, as comparações com ele são puladas
PYTHONPATH=src python3 -m pytest -v

# Incluindo as comparações (o python-chess é GPL e entra só como referência de teste)
uv run --no-project --with chess --with pytest python -m pytest -v

# Script de auditoria (inclui resumo de partidas, lances e conversões SAN)
python3 scripts/validar_tudo.py

# Incluindo Perft profundidade 5 (4.865.609 nós na posição inicial + 4.085.603 no Kiwipete)
python3 scripts/validar_tudo.py --perft5
```

---

## Como plugar no `RookSyncApp` (para remover o `chess==1.10.0` GPL)

1. Copie a pasta `src/rookrules` para `RookSyncApp/app/src/main/python/rookrules`.
2. No topo do `ponte.py` (antes de importar o núcleo), ative o alias drop-in (ou troque `import chess` por `import rookrules as chess`):
   ```python
   from rookrules.compat import instalar_alias_chess
   instalar_alias_chess()
   ```
3. Remova `install("chess==1.10.0")` do `RookSyncApp/app/build.gradle.kts`.

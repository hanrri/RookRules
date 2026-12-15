"""
Ponte de compatibilidade para trocar o `python-chess` pelo `rookrules` sem mexer nos imports antigos.

Basta chamar uma vez na entrada da aplicação (por exemplo, no topo do `ponte.py`):

    from rookrules.compat import instalar_alias_chess
    instalar_alias_chess()

A partir daí, qualquer `import chess` ou `import chess.pgn` passa a resolver para `rookrules`.
"""
from __future__ import annotations

import sys

import rookrules
import rookrules.pgn


def instalar_alias_chess() -> None:
    sys.modules["chess"] = rookrules
    sys.modules["chess.pgn"] = rookrules.pgn

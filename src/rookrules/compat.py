"""
Ponte para trocar o `python-chess` pelo `rookrules` sem mexer nos imports antigos.

Basta chamar uma vez na entrada da aplicação (por exemplo, no topo do `ponte.py`):

    from rookrules.compat import instalar_alias_chess
    instalar_alias_chess()

A partir daí, `import chess`, `import chess.pgn` e `import chess.engine` passam a resolver para `rookrules`.

Para saber antes se um projeto usa algo que o rookrules não tem:

    python -m rookrules.compat pasta/do/projeto
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

import rookrules
import rookrules.engine
import rookrules.pgn

# Métodos e atributos do python-chess que ficaram de fora. São nomes próprios dele, então acusá-los é seguro.
SEM_EQUIVALENTE = {
    "parse_xboard", "push_xboard", "xboard", "popen_xboard", "protocol", "wdl", "is_legal_castling",
    "carry_rippler", "epd_shredder", "set_result", "ponderhit", "send_game_result",
}
_PASTAS_IGNORADAS = {".git", ".venv", "venv", "node_modules", "__pycache__", "build", "site-packages"}


def instalar_alias_chess() -> None:
    sys.modules["chess"] = rookrules
    sys.modules["chess.pgn"] = rookrules.pgn
    sys.modules["chess.engine"] = rookrules.engine


def _existe(caminho: str) -> bool:
    """`caminho` é o que vem depois de `chess.`, como `pgn.read_game` ou `Board.from_epd`."""
    alvo: object = rookrules
    for parte in caminho.split("."):
        if not hasattr(alvo, parte):
            # atributo de objeto criado na hora (`chess.Board.turn`): não dá para saber daqui
            return isinstance(alvo, type)
        alvo = getattr(alvo, parte)
    return True


def o_que_falta(codigo: str) -> list[tuple[int, str]]:
    """Linhas e nomes do python-chess que `codigo` usa e o rookrules não tem."""
    arvore = ast.parse(codigo)
    apelidos: dict[str, str] = {}           # nome no arquivo -> caminho depois de "chess"
    faltas: set[tuple[int, str]] = set()

    def conferir(linha: int, caminho: str) -> None:
        if caminho and not _existe(caminho):
            faltas.add((linha, f"chess.{caminho}"))

    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            for a in no.names:
                raiz, _, resto = a.name.partition(".")
                if raiz == "chess":
                    conferir(no.lineno, resto)
                    apelidos[a.asname or "chess"] = resto if a.asname else ""
        elif isinstance(no, ast.ImportFrom) and no.level == 0 and (no.module or "").split(".")[0] == "chess":
            base = no.module.partition(".")[2]
            conferir(no.lineno, base)
            for a in no.names:
                if a.name != "*" and (not base or _existe(base)):
                    caminho = f"{base}.{a.name}".lstrip(".")
                    conferir(no.lineno, caminho)
                    apelidos[a.asname or a.name] = caminho

    if not apelidos:
        return sorted(faltas)
    for no in ast.walk(arvore):
        if not isinstance(no, ast.Attribute):
            continue
        partes, base = [no.attr], no.value
        while isinstance(base, ast.Attribute):
            partes.append(base.attr)
            base = base.value
        if isinstance(base, ast.Name) and base.id in apelidos:
            conferir(no.lineno, ".".join(x for x in (apelidos[base.id], *reversed(partes)) if x))
        elif no.attr in SEM_EQUIVALENTE:
            faltas.add((no.lineno, f".{no.attr}"))
    # "chess.svg" e "chess.svg.board" na mesma linha são a mesma falta
    return sorted((l, n) for l, n in faltas if not any(l == l2 and n.startswith(n2 + ".") for l2, n2 in faltas))


def main(argv: list[str] | None = None) -> int:
    alvos = [Path(a) for a in (sys.argv[1:] if argv is None else argv)]
    if not alvos:
        print("uso: python -m rookrules.compat pasta_ou_arquivo.py ...")
        return 2
    arquivos, total = 0, 0
    for alvo in alvos:
        if not alvo.exists():
            print(f"não existe: {alvo}")
            return 2
        for arq in [alvo] if alvo.is_file() else sorted(alvo.rglob("*.py")):
            if alvo.is_dir() and _PASTAS_IGNORADAS & set(arq.relative_to(alvo).parts):
                continue
            arquivos += 1
            try:
                faltas = o_que_falta(arq.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError) as e:
                print(f"{arq}: não consegui ler ({e})")
                continue
            for linha, nome in faltas:
                print(f"{arq}:{linha}: {nome}")
            total += len(faltas)
    print(f"{arquivos} arquivo(s) lido(s); " + (f"{total} uso(s) sem equivalente no rookrules" if total else "nada em falta"))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())

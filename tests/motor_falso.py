"""Motor UCI de mentira para os testes: responde sempre a mesma coisa, sem depender de programa instalado."""
import sys

vistos = []
for linha in sys.stdin:
    p = linha.split()
    if not p:
        continue
    vistos.append(linha.strip())
    if p[0] == "uci":
        print("id name Falso 1.0\nid author ninguém\noption name Hash type spin default 16 min 1 max 64")
        print("option name MultiPV type spin default 1 min 1 max 9\noption name UCI_Chess960 type check default false")
        print("option name Estilo type combo default Calmo var Calmo var Muito Ousado\nuciok")
    elif p[0] == "isready":
        print("readyok")
    elif p[0] == "go":
        print("info string " + " | ".join(v for v in vistos if v.startswith(("position", "setoption", "go"))))
        if "nodes" in p:                       # combinado com o teste: morre no meio da busca
            sys.exit(3)
        if "mate" in p:                        # posição final
            print("bestmove (none)")
        else:
            print("info depth 1 seldepth 2 multipv 1 score cp 20 nodes 30 nps 1000 time 15 pv e7e5 g1f3")
            print("info depth 2 multipv 1 score cp 900 lowerbound pv a7a6")
            print("info depth 2 multipv 2 score mate -3 pv a7a6")
            if "infinite" not in p:
                print("bestmove e7e5 ponder g1f3")
    elif p[0] == "stop":
        print("bestmove e7e5")
    elif p[0] == "quit":
        break
    sys.stdout.flush()

"""
Conversa com motores UCI (Stockfish, Arasan...) em outro processo, só com a biblioteca padrão.

    with SimpleEngine.popen_uci("stockfish") as motor:
        info = motor.analyse(tab, Limit(time=0.5))
        print(info["score"].white(), tab.variation_san(info["pv"]))

O motor é um programa separado: a licença dele não passa para quem usa este módulo, mas vale para quem o distribui.
"""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from functools import total_ordering
from typing import Any, Iterator, Mapping

from .core import STARTING_FEN, WHITE, Board, Color, Move


class EngineError(RuntimeError):
    """O motor respondeu algo inesperado."""


class EngineTerminatedError(EngineError):
    """O motor fechou."""


@dataclass
class Limit:
    """Quando parar de pensar. Tempos em segundos; os relógios são o tempo que resta a cada lado."""
    time: float | None = None
    depth: int | None = None
    nodes: int | None = None
    mate: int | None = None
    white_clock: float | None = None
    black_clock: float | None = None
    white_inc: float | None = None
    black_inc: float | None = None
    remaining_moves: int | None = None

    def _go(self) -> str:
        partes = []
        for nome, valor in (("movetime", self.time), ("wtime", self.white_clock), ("btime", self.black_clock),
                            ("winc", self.white_inc), ("binc", self.black_inc)):
            if valor is not None:
                partes.append(f"{nome} {max(1 if nome == 'movetime' else 0, round(valor * 1000))}")
        for nome, valor in (("movestogo", self.remaining_moves), ("depth", self.depth), ("nodes", self.nodes), ("mate", self.mate)):
            if valor is not None:
                partes.append(f"{nome} {int(valor)}")
        return " ".join(partes) or "infinite"


# ---------- Avaliações ----------

@total_ordering
class Score:
    """Vantagem de um lado: `Cp` (centipeões) ou `Mate` (lances). Dá para comparar e inverter com `-`."""

    def score(self, *, mate_score: int | None = None) -> int | None:
        raise NotImplementedError

    def mate(self) -> int | None:
        return None

    def is_mate(self) -> bool:
        return self.mate() is not None

    def _ordem(self) -> tuple[int, int]:
        raise NotImplementedError

    def __eq__(self, outro: object) -> bool:
        return self._ordem() == outro._ordem() if isinstance(outro, Score) else NotImplemented

    def __lt__(self, outro: object) -> bool:
        return self._ordem() < outro._ordem() if isinstance(outro, Score) else NotImplemented

    def __hash__(self) -> int:
        return hash(self._ordem())


@dataclass(frozen=True, eq=False)
class Cp(Score):
    cp: int

    def score(self, *, mate_score: int | None = None) -> int:
        return self.cp

    def _ordem(self):
        return 0, self.cp

    def __neg__(self) -> "Cp":
        return Cp(-self.cp)

    def __pos__(self) -> "Cp":
        return self

    def __abs__(self) -> "Cp":
        return Cp(abs(self.cp))

    def __str__(self) -> str:
        return f"{self.cp:+d}" if self.cp else "0"


@dataclass(frozen=True, eq=False)
class Mate(Score):
    """`Mate(3)`: dá mate em 3. `Mate(-3)`: leva mate em 3. `Mate(0)`: já levou mate."""
    moves: int

    def score(self, *, mate_score: int | None = None) -> int | None:
        if mate_score is None:
            return None
        return mate_score - self.moves if self.moves > 0 else -mate_score - self.moves

    def mate(self) -> int:
        return self.moves

    def _ordem(self):
        # mate mais rápido a favor é melhor; mate mais demorado contra é melhor
        return (1, -self.moves) if self.moves > 0 else (-1, -self.moves)

    def __neg__(self) -> Score:
        return MateGiven if self.moves == 0 else Mate(-self.moves)

    def __pos__(self) -> "Mate":
        return self

    def __abs__(self) -> Score:
        return self if self.moves > 0 else -self

    def __str__(self) -> str:
        return f"#{self.moves:+d}" if self.moves else "#-0"


class _MateDado(Score):
    """Já deu mate: a melhor avaliação possível."""

    def score(self, *, mate_score: int | None = None) -> int | None:
        return mate_score

    def mate(self) -> int:
        return 0

    def _ordem(self):
        return 2, 0

    def __neg__(self) -> Mate:
        return Mate(0)

    def __pos__(self) -> "_MateDado":
        return self

    __abs__ = __pos__

    def __repr__(self) -> str:
        return "MateGiven"

    def __str__(self) -> str:
        return "#+0"


MateGiven = _MateDado()


@dataclass(frozen=True)
class PovScore:
    """Avaliação com dono: `relative` é de quem tinha a vez (`turn`)."""
    relative: Score
    turn: Color

    def pov(self, color: Color) -> Score:
        return self.relative if self.turn == color else -self.relative

    def white(self) -> Score:
        return self.pov(True)

    def black(self) -> Score:
        return self.pov(False)

    def is_mate(self) -> bool:
        return self.relative.is_mate()


InfoDict = dict


@dataclass
class PlayResult:
    move: Move | None
    ponder: Move | None = None
    info: InfoDict = field(default_factory=dict)


def ler_info(linha: str, board: Board) -> InfoDict:
    """Interpreta uma linha `info ...`. Avaliação que é só um limite (lowerbound/upperbound) fica de fora."""
    t = linha.split()[1:]
    info: InfoDict = {}
    i = 0
    while i < len(t):
        chave = t[i]
        i += 1
        try:
            if chave == "string":
                info["string"] = " ".join(t[i:])
                break
            if chave in ("depth", "seldepth", "nodes", "nps", "hashfull", "tbhits", "multipv", "currmovenumber", "cpuload"):
                info[chave] = int(t[i])
                i += 1
            elif chave == "time":
                info["time"] = int(t[i]) / 1000
                i += 1
            elif chave == "currmove":
                info["currmove"] = board.parse_uci(t[i])
                i += 1
            elif chave == "score":
                valor = Mate(int(t[i + 1])) if t[i] == "mate" else Cp(int(t[i + 1]))
                i += 2
                if i < len(t) and t[i] in ("lowerbound", "upperbound"):
                    info[t[i]] = True
                    i += 1
                else:
                    info["score"] = PovScore(valor, board.turn)
            elif chave == "pv":
                b, pv = board.copy(stack=False), []
                for u in t[i:]:
                    try:
                        pv.append(b.push_uci(u))
                    except ValueError:
                        break
                    i += 1
                info["pv"] = pv
        except (ValueError, IndexError):
            continue
    return info


# ---------- Motor ----------

class SimpleEngine:
    """Um motor UCI. Uma busca por vez; pode ser usado de várias threads, que esperam a sua vez."""

    def __init__(self, comando: str | list[str], *, timeout: float | None = 10.0, **popen):
        self.timeout = timeout
        self.id: dict[str, str] = {}
        self.options: dict[str, dict[str, Any]] = {}
        self._valores: dict[str, str] = {}
        self._trava = threading.RLock()
        self._fila: queue.Queue[str | None] = queue.Queue()
        popen.setdefault("stderr", subprocess.DEVNULL)
        self._proc = subprocess.Popen(
            [comando] if isinstance(comando, (str, os.PathLike)) else comando,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1, **popen)
        threading.Thread(target=self._escutar, daemon=True).start()
        try:
            self._enviar("uci")
            while (linha := self._ler(timeout)) != "uciok":
                self._apresentacao(linha)
            self.ping()
        except BaseException:
            self.close()
            raise

    @classmethod
    def popen_uci(cls, command: str | list[str], *, timeout: float | None = 10.0, **popen_args) -> "SimpleEngine":
        return cls(command, timeout=timeout, **popen_args)

    def _escutar(self) -> None:
        try:
            for linha in self._proc.stdout:
                self._fila.put(linha.strip())
        except ValueError:                      # a saída foi fechada
            pass
        self._fila.put(None)

    def _enviar(self, cmd: str) -> None:
        if "\n" in cmd or "\r" in cmd:
            raise ValueError("comando UCI não pode ter quebra de linha")
        try:
            self._proc.stdin.write(cmd + "\n")
            self._proc.stdin.flush()
        except (OSError, ValueError) as e:
            raise EngineTerminatedError("o motor fechou") from e

    def _ler(self, timeout: float | None) -> str:
        try:
            linha = self._fila.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError("o motor não respondeu a tempo") from None
        if linha is None:
            self._fila.put(None)                # quem ler depois também fica sabendo
            raise EngineTerminatedError(f"o motor fechou (código {self._proc.poll()})")
        return linha

    def _apresentacao(self, linha: str) -> None:
        p = linha.split()
        if p[:1] == ["id"] and len(p) > 2:
            self.id[p[1]] = " ".join(p[2:])
        elif p[:2] == ["option", "name"] and "type" in p:
            i = p.index("type")
            opcao: dict[str, Any] = {"type": p[i + 1]}
            campo = None
            for t in p[i + 2:]:
                if t in ("default", "min", "max", "var"):
                    campo = t
                    if t == "var":
                        opcao.setdefault("var", []).append("")
                    else:
                        opcao[t] = ""
                elif campo == "var":
                    opcao["var"][-1] = f"{opcao['var'][-1]} {t}".strip()
                elif campo:
                    opcao[campo] = f"{opcao[campo]} {t}".strip()
            self.options[" ".join(p[2:i])] = opcao

    def ping(self) -> None:
        """Espera o motor ficar pronto."""
        with self._trava:
            self._enviar("isready")
            while self._ler(self.timeout) != "readyok":
                pass

    def configure(self, options: Mapping[str, Any]) -> None:
        """Muda opções do motor, como `{"Threads": 2, "Hash": 64}`."""
        nomes = {n.lower(): n for n in self.options}
        with self._trava:
            for nome, valor in options.items():
                if nome.lower() not in nomes:
                    raise EngineError(f"o motor não tem a opção {nome!r}")
                texto = str(valor).lower() if isinstance(valor, bool) else "" if valor is None else str(valor)
                self._opcao(nomes[nome.lower()], texto)
            self.ping()

    def _opcao(self, nome: str, texto: str) -> None:
        if self._valores.get(nome) != texto or self.options[nome]["type"] == "button":
            self._enviar(f"setoption name {nome}" + (f" value {texto}" if texto else ""))
            self._valores[nome] = texto

    def analysis(self, board: Board, limit: Limit | None = None, *, multipv: int | None = None,
                 root_moves: list[Move] | None = None) -> "AnalysisResult":
        """Análise ao vivo: iterar dá cada `info` que chega. Use com `with`, que para o motor no fim."""
        self._trava.acquire()
        try:
            if "UCI_Chess960" in self.options:
                self._opcao("UCI_Chess960", "true" if board.chess960 else "false")
            elif board.chess960:
                raise EngineError("este motor não joga Chess960")
            if "MultiPV" in self.options:
                self._opcao("MultiPV", str(multipv or 1))
            elif multipv and multipv > 1:
                raise EngineError("este motor não tem MultiPV")
            raiz = board.root()
            inicio = "startpos" if raiz.fen() == STARTING_FEN and not board.chess960 else f"fen {raiz.fen(en_passant='xfen')}"
            lances = " ".join(m.uci() for m in board.move_stack)
            self._enviar(f"position {inicio}" + (f" moves {lances}" if lances else ""))
            go = (limit or Limit())._go()
            if root_moves:
                go += " searchmoves " + " ".join(board.uci(m) for m in root_moves)
            self._enviar(f"go {go}")
        except BaseException:
            self._trava.release()
            raise
        return AnalysisResult(self, board.copy(stack=False), limit or Limit())

    def analyse(self, board: Board, limit: Limit, *, multipv: int | None = None, root_moves: list[Move] | None = None,
                game: object = None) -> "InfoDict | list[InfoDict]":
        """Pensa até o limite e devolve a última informação (ou uma lista, uma por linha, se pedir `multipv`)."""
        with self.analysis(board, limit, multipv=multipv, root_moves=root_moves) as a:
            a.wait()
        return a.info if multipv is None else a.multipv

    def play(self, board: Board, limit: Limit, *, root_moves: list[Move] | None = None, game: object = None) -> PlayResult:
        """O lance que o motor jogaria; `move` é None se a partida já acabou."""
        with self.analysis(board, limit, root_moves=root_moves) as a:
            r = a.wait()
        r.info = a.info
        return r

    def quit(self) -> None:
        try:
            self._enviar("quit")
            self._proc.wait(timeout=2)
        except (EngineTerminatedError, subprocess.TimeoutExpired):
            pass
        self.close()

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait()
        try:
            self._proc.stdin.close()
        except OSError:
            pass

    def __enter__(self) -> "SimpleEngine":
        return self

    def __exit__(self, *_) -> None:
        self.quit()


class AnalysisResult:
    def __init__(self, motor: SimpleEngine, board: Board, limit: Limit):
        self._motor, self._board = motor, board
        self.multipv: list[InfoDict] = [{}]
        self.best: PlayResult | None = None
        self._solto = False
        # sem limite de tempo, quem para é quem chamou; com ele, o motor tem uma folga para responder
        self._prazo = None if limit.time is None or motor.timeout is None else time.monotonic() + limit.time + motor.timeout

    @property
    def info(self) -> InfoDict:
        return self.multipv[0]

    def _proxima(self) -> InfoDict | None:
        """Lê até a próxima `info`; None quando o motor decide o lance."""
        while self.best is None:
            try:
                linha = self._motor._ler(None if self._prazo is None else max(0.0, self._prazo - time.monotonic()))
            except EngineTerminatedError:
                self._soltar()
                raise
            if linha.startswith("bestmove"):
                p = linha.split()
                self.best = PlayResult(self._lance(p[1] if len(p) > 1 else ""))
                if self.best.move and "ponder" in p[:-1]:
                    b = self._board.copy(stack=False)
                    b.push(self.best.move)
                    try:
                        self.best.ponder = b.parse_uci(p[p.index("ponder") + 1])
                    except ValueError:
                        pass
                self._soltar()
            elif linha.startswith("info "):
                info = ler_info(linha, self._board)
                n = info.get("multipv", 1)
                while len(self.multipv) < n:
                    self.multipv.append({})
                # pv de um limite não é a melhor linha confirmada
                self.multipv[n - 1].update({k: v for k, v in info.items() if not (k == "pv" and "score" not in info)})
                return info
        return None

    def _lance(self, uci: str) -> Move | None:
        if uci in ("", "(none)", "0000", "NULL"):
            return None
        try:
            return self._board.parse_uci(uci)
        except ValueError as e:
            self._soltar()
            raise EngineError(f"o motor mandou um lance inválido: {uci}") from e

    def _soltar(self) -> None:
        if not self._solto:
            self._solto = True
            self._motor._trava.release()

    def __iter__(self) -> Iterator[InfoDict]:
        while (info := self._proxima()) is not None:
            yield info

    def wait(self) -> PlayResult:
        while self._proxima() is not None:
            pass
        return self.best

    def stop(self) -> None:
        """Manda parar; o lance chega logo depois, em `wait()`."""
        if self.best is None:
            self._motor._enviar("stop")
            self._prazo = None if self._motor.timeout is None else time.monotonic() + self._motor.timeout

    def __enter__(self) -> "AnalysisResult":
        return self

    def __exit__(self, *_) -> None:
        if self._solto:
            return
        try:
            self.stop()
            self.wait()
        except (EngineError, TimeoutError):
            self._motor.close()                 # sem resposta, não dá para confiar no próximo comando
            self._soltar()

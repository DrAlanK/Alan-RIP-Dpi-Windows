import collections
import socket
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple


class WarmSocketPool:
    """
    Event-driven Warm TCP Socket Pool (max 3 pre-connected, pre-tuned sockets).
    - Zero idle polling: refills ONLY via a 2-second debounced timer after checkout or route set.
    - Discards stale sockets older than `max_age_sec` (default 25s).
    - Immediately closes all sockets & cancels pending timers on route change or stop().
    """

    MAX_SOCKETS = 3
    DEBOUNCE_SEC = 2.0
    MAX_AGE_SEC = 25.0

    def __init__(self, log_fn=None):
        self._log_fn = log_fn
        self._lock = threading.Lock()
        self._pool: collections.deque = collections.deque()
        self._target: Tuple[str, int] = ("", 0)
        self._bind_ip: str = ""
        self._tune_fn: Optional[Callable[[socket.socket], None]] = None
        self._enabled: bool = True
        self._debounce_timer: Optional[threading.Timer] = None
        self._refilling: bool = False
        self._gen: int = 0

    def _log(self, msg: str) -> None:
        if callable(self._log_fn):
            try:
                self._log_fn(msg)
            except Exception:
                pass

    def configure(
        self,
        host: str,
        port: int,
        bind_ip: str = "",
        tune_fn: Optional[Callable[[socket.socket], None]] = None,
        enabled: bool = True,
    ) -> None:
        new_target = (str(host or "").strip(), int(port or 0))
        with self._lock:
            changed = (new_target != self._target) or (bind_ip != self._bind_ip) or (not enabled)
            self._target = new_target
            self._bind_ip = str(bind_ip or "").strip()
            self._tune_fn = tune_fn
            self._enabled = bool(enabled)
            if changed:
                self._clear_locked()
            if self._enabled and new_target[0] and new_target[1] > 0:
                self._schedule_refill_locked(delay=0.4)

    def _clear_locked(self) -> None:
        self._gen += 1
        if self._debounce_timer is not None:
            try:
                self._debounce_timer.cancel()
            except Exception:
                pass
            self._debounce_timer = None
        while self._pool:
            sock, _ts = self._pool.popleft()
            try:
                sock.close()
            except Exception:
                pass

    def clear(self) -> None:
        with self._lock:
            self._clear_locked()

    def stop(self) -> None:
        with self._lock:
            self._enabled = False
            self._clear_locked()

    @staticmethod
    def _is_socket_alive(sock: socket.socket) -> bool:
        try:
            if sock.fileno() < 0:
                return False
            # Non-blocking peek: if remote already sent FIN/RST, recv raises or returns b""
            prev_to = sock.gettimeout()
            sock.setblocking(False)
            try:
                data = sock.recv(1, socket.MSG_PEEK)
                if data == b"":
                    return False
                return True
            except BlockingIOError:
                return True
            except Exception:
                return False
            finally:
                sock.settimeout(prev_to)
        except Exception:
            return False

    def acquire(self, host: str, port: int) -> Optional[socket.socket]:
        req = (str(host or "").strip(), int(port or 0))
        now = time.monotonic()
        chosen = None
        with self._lock:
            if (not self._enabled) or req != self._target:
                return None
            while self._pool:
                sock, created_ts = self._pool.popleft()
                if (now - created_ts) > self.MAX_AGE_SEC or (not self._is_socket_alive(sock)):
                    try:
                        sock.close()
                    except Exception:
                        pass
                    continue
                chosen = sock
                break
            if len(self._pool) < self.MAX_SOCKETS:
                self._schedule_refill_locked(delay=self.DEBOUNCE_SEC)
        return chosen

    def _schedule_refill_locked(self, delay: float) -> None:
        if (not self._enabled) or self._refilling or len(self._pool) >= self.MAX_SOCKETS:
            return
        if not self._target[0] or self._target[1] <= 0:
            return
        if self._debounce_timer is not None:
            return
        gen = self._gen
        t = threading.Timer(max(0.1, float(delay)), self._refill_worker, args=(gen,))
        t.daemon = True
        self._debounce_timer = t
        t.start()

    def _dial_one(self, host: str, port: int, bind_ip: str, tune_fn, timeout: float = 2.0) -> Optional[socket.socket]:
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if callable(tune_fn):
                tune_fn(sock)
            else:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 98304)
                if hasattr(socket, "TCP_MAXSEG"):
                    try:
                        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, 1220)
                    except OSError:
                        pass
            if bind_ip and family == socket.AF_INET:
                try:
                    sock.bind((bind_ip, 0))
                except OSError:
                    pass
            sock.settimeout(timeout)
            sock.connect((host, port))
            return sock
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            return None

    def _refill_worker(self, gen: int) -> None:
        with self._lock:
            self._debounce_timer = None
            if (not self._enabled) or gen != self._gen or self._refilling:
                return
            need = self.MAX_SOCKETS - len(self._pool)
            if need <= 0:
                return
            self._refilling = True
            host, port = self._target
            bind_ip = self._bind_ip
            tune_fn = self._tune_fn

        try:
            for _ in range(need):
                with self._lock:
                    if (not self._enabled) or gen != self._gen or len(self._pool) >= self.MAX_SOCKETS:
                        break
                sock = self._dial_one(host, port, bind_ip, tune_fn, timeout=2.0)
                if sock is None:
                    break
                with self._lock:
                    if (not self._enabled) or gen != self._gen or len(self._pool) >= self.MAX_SOCKETS:
                        try:
                            sock.close()
                        except Exception:
                            pass
                        break
                    self._pool.append((sock, time.monotonic()))
        finally:
            with self._lock:
                self._refilling = False

    def size(self) -> int:
        with self._lock:
            return len(self._pool)

    def set_mode(self, mode: str) -> str:
        m = str(mode or 'AUTO').strip().upper()
        if m not in ('AUTO', 'FAST', 'OFF'):
            m = 'AUTO'
        with self._lock:
            self._mode = m
            if m == 'OFF':
                self.MAX_SOCKETS = 0
                self._enabled = False
                self._clear_locked()
            elif m == 'FAST':
                self.MAX_SOCKETS = 3
                self.MAX_AGE_SEC = 25.0
                self._enabled = True
            else:
                self.MAX_SOCKETS = 2
                self.MAX_AGE_SEC = 45.0
                self._enabled = True
        return m


class AdaptiveRacingDialer:
    """
    Multi-Path Racing + Adaptive Fast-Death Detection (EMA RTT 950ms..3000ms) + 12s Cooldown.
    - Tracks EMA RTT per endpoint and computes adaptive connect deadlines.
    - Puts failing/RST endpoints into a 12-second cooldown.
    - Races 2-3 distinct endpoints in parallel on first connect or after early RST,
      returning the fastest connected socket and immediately closing all slower ones.
    """

    MIN_TIMEOUT_MS = 950.0
    MAX_TIMEOUT_MS = 3000.0
    COOLDOWN_SEC = 12.0
    EMA_ALPHA = 0.28

    def __init__(self, log_fn=None):
        self._log_fn = log_fn
        self._lock = threading.Lock()
        self._ema_rtt_ms: Dict[str, float] = {}
        self._cooldown_until: Dict[str, float] = {}

    def record_rtt(self, host: str, rtt_ms: float) -> None:
        h = str(host or "").strip()
        if not h or rtt_ms <= 0:
            return
        with self._lock:
            prev = self._ema_rtt_ms.get(h, 0.0)
            self._ema_rtt_ms[h] = rtt_ms if prev <= 0 else (self.EMA_ALPHA * rtt_ms + (1.0 - self.EMA_ALPHA) * prev)
            self._cooldown_until.pop(h, None)

    def mark_failed(self, host: str, cooldown_sec: float = None) -> None:
        h = str(host or "").strip()
        if not h:
            return
        cd = self.COOLDOWN_SEC if cooldown_sec is None else max(1.0, float(cooldown_sec))
        with self._lock:
            self._cooldown_until[h] = time.monotonic() + cd

    def is_in_cooldown(self, host: str) -> bool:
        h = str(host or "").strip()
        with self._lock:
            return self._cooldown_until.get(h, 0.0) > time.monotonic()

    def adaptive_timeout_sec(self, host: str) -> float:
        h = str(host or "").strip()
        with self._lock:
            ema = self._ema_rtt_ms.get(h, 0.0)
        if ema <= 0:
            return 1.85
        ms = max(self.MIN_TIMEOUT_MS, min(self.MAX_TIMEOUT_MS, (ema * 3.2) + 450.0))
        return ms / 1000.0

    def race_connect(
        self,
        targets: List[Tuple[str, int]],
        bind_ip: str = "",
        tune_fn: Optional[Callable[[socket.socket], None]] = None,
    ) -> Tuple[Optional[socket.socket], Tuple[str, int], float]:
        """
        Races up to 3 distinct (host, port) targets in parallel.
        Returns (winning_socket, winning_target, rtt_ms) or (None, ("", 0), -1.0).
        """
        dedup: List[Tuple[str, int]] = []
        seen = set()
        for h, p in targets:
            key = (str(h or "").strip(), int(p or 0))
            if key[0] and key[1] > 0 and key not in seen:
                seen.add(key)
                dedup.append(key)

        if not dedup:
            return None, ("", 0), -1.0

        # Prefer endpoints not in 12s cooldown (fall back to all if every target is cooling down)
        ready = [t for t in dedup if not self.is_in_cooldown(t[0])]
        chosen_targets = (ready if ready else dedup)[:3]

        if len(chosen_targets) == 1:
            h, p = chosen_targets[0]
            to = self.adaptive_timeout_sec(h)
            t0 = time.perf_counter()
            sock = self._connect_single(h, p, bind_ip, tune_fn, to)
            ms = (time.perf_counter() - t0) * 1000.0
            if sock is not None:
                self.record_rtt(h, ms)
                return sock, (h, p), ms
            self.mark_failed(h)
            return None, ("", 0), -1.0

        win_ev = threading.Event()
        win_lock = threading.Lock()
        winner = {"sock": None, "target": ("", 0), "ms": -1.0}
        pending_count = {"n": len(chosen_targets)}

        def _racer(h: str, p: int):
            to = self.adaptive_timeout_sec(h)
            t0 = time.perf_counter()
            s = self._connect_single(h, p, bind_ip, tune_fn, to)
            ms = (time.perf_counter() - t0) * 1000.0
            with win_lock:
                pending_count["n"] -= 1
                if s is not None:
                    self.record_rtt(h, ms)
                    if winner["sock"] is None:
                        winner["sock"] = s
                        winner["target"] = (h, p)
                        winner["ms"] = ms
                        win_ev.set()
                    else:
                        try:
                            s.close()
                        except Exception:
                            pass
                else:
                    self.mark_failed(h)
                    if pending_count["n"] <= 0:
                        win_ev.set()

        for h, p in chosen_targets:
            threading.Thread(target=_racer, args=(h, p), daemon=True).start()

        max_wait = max(self.adaptive_timeout_sec(h) for h, _ in chosen_targets) + 0.25
        win_ev.wait(timeout=max_wait)
        return winner["sock"], winner["target"], winner["ms"]

    @staticmethod
    def _connect_single(
        host: str,
        port: int,
        bind_ip: str,
        tune_fn: Optional[Callable[[socket.socket], None]],
        timeout: float,
    ) -> Optional[socket.socket]:
        family = socket.AF_INET6 if ":" in host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            if callable(tune_fn):
                tune_fn(sock)
            else:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 98304)
            if bind_ip and family == socket.AF_INET:
                try:
                    sock.bind((bind_ip, 0))
                except OSError:
                    pass
            sock.settimeout(timeout)
            sock.connect((host, port))
            return sock
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            return None

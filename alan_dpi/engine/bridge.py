# Copyright (c) 2026 DrAlanK (https://github.com/DrAlanK/Alan-RIP-Dpi-Windows)
# Licensed under GNU AGPL-3.0; see LICENSE and NOTICE (Section 7b/7c/7e terms).

import ctypes
import os
import random
import socket
import subprocess
import threading
try:
    threading.stack_size(524288)
except Exception:
    pass
import time
from typing import Callable, Optional
from alan_dpi.engine.models import BypassVector, VECTOR_REGISTRY
from alan_dpi.engine.mutator import TlsByteMutator

import collections
from alan_dpi.engine.warm_pool import WarmSocketPool, AdaptiveRacingDialer

BRIDGE_TUNING = {
    "rcvbuf": 262144,
    "sndbuf": 98304,
    "mss": 1220,
    "nodelay": True,
    "keepalive": 30,
    "idle_timeout": 180,
}


class _RelayBufferPool:
    """Thread-safe reusable bytearray pool (eliminates per-connection heap churn & GC spikes)."""

    def __init__(self, buf_size: int = 32768, max_items: int = 32):
        self._buf_size = buf_size
        self._max_items = max_items
        self._pool = collections.deque()
        self._lock = threading.Lock()

    def acquire(self) -> bytearray:
        with self._lock:
            if self._pool:
                return self._pool.pop()
        return bytearray(self._buf_size)

    def release(self, buf: bytearray) -> None:
        if len(buf) != self._buf_size:
            return
        with self._lock:
            if len(self._pool) < self._max_items:
                self._pool.append(buf)

    def clear(self) -> None:
        with self._lock:
            self._pool.clear()


_RELAY_BUF_POOL = _RelayBufferPool(32768, 32)


def configure_bridge_tuning(
    rcvbuf_kb: int = 256,
    sndbuf_kb: int = 96,
    mss: int = 1220,
    nodelay: bool = True,
    keepalive_sec: int = 30,
    idle_timeout: int = 180,
) -> None:
    BRIDGE_TUNING["rcvbuf"] = max(65536, min(1048576, int(rcvbuf_kb) * 1024))
    BRIDGE_TUNING["sndbuf"] = max(32768, min(524288, int(sndbuf_kb) * 1024))
    BRIDGE_TUNING["mss"] = max(0, min(1460, int(mss)))
    BRIDGE_TUNING["nodelay"] = bool(nodelay)
    BRIDGE_TUNING["keepalive"] = max(0, min(300, int(keepalive_sec)))
    BRIDGE_TUNING["idle_timeout"] = max(45, min(600, int(idle_timeout)))



class FullDuplexMutatorBridge:
    RECV_BUFFER = 65536
    RX_SOCK_BUF = 262144
    TX_ASYMMETRIC_BUF = 98304
    TX_BULK_FASTPATH_BUF = 131072

    def __init__(
        self,
        listen_port: int = 20809,
        log_fn: Optional[Callable[[str], None]] = None,
        on_endpoint_change: Optional[Callable[[str], None]] = None,
    ):
        self.listen_port = int(listen_port)
        self._log_fn = log_fn
        self._on_endpoint_change = on_endpoint_change

        self._lock = threading.RLock()
        self.remote_host: str = ""
        self.remote_port: int = 443
        self.active_vector: BypassVector = VECTOR_REGISTRY[0]
        self.custom_stride: int = 400
        self.jitter_bytes: int = 20
        self.raw_passthrough: bool = False

        self._physical_bind_ip: str = ""
        self._server_sock: Optional[socket.socket] = None
        self.running: bool = False
        self._generation: int = 0
        self._active_sockets: set = set()

        self.tx_bytes_total: int = 0
        self._last_diag_ts: float = 0.0
        self._last_drop_ts: float = 0.0
        self.rx_bytes_total: int = 0
        self.active_session_count: int = 0

    def _log(self, msg: str):
        if self._log_fn is not None:
            self._log_fn(msg)

    def reset_counters(self):
        with self._lock:
            self.tx_bytes_total = 0
            self.rx_bytes_total = 0

    def refresh_physical_interface(self, enable_tun_bind: bool = False):
        if (not enable_tun_bind) or (os.name != "nt"):
            with self._lock:
                self._physical_bind_ip = ""
            return

        ps_cmd = (
            "Get-NetRoute -DestinationPrefix '0.0.0.0/0' | "
            "Where-Object { $_.NextHop -ne '0.0.0.0' -and $_.NextHop -notlike '198.18.*' } | "
            "Sort-Object RouteMetric | Select-Object -First 1 | "
            "ForEach-Object { (Get-NetIPAddress -InterfaceIndex $_.InterfaceIndex -AddressFamily IPv4).IPAddress }"
        )
        try:
            # Fast route print check before falling back to heavy powershell.exe
            ip_cand = ""
            try:
                rp = subprocess.run(
                    ["route", "print", "0.0.0.0"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    timeout=2.0,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                for rln in (rp.stdout or "").splitlines():
                    parts = rln.split()
                    if len(parts) >= 4 and parts[0] == "0.0.0.0" and parts[1] == "0.0.0.0":
                        cand = parts[3].strip()
                        if cand and not cand.startswith(("127.", "198.18.")):
                            ip_cand = cand
                            break
            except Exception:
                pass
            if ip_cand:
                with self._lock:
                    self._physical_bind_ip = ip_cand
                return
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3.0,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            ip_cand = (res.stdout or "").splitlines()[0].strip() if res.stdout else ""
            if ip_cand and (not ip_cand.startswith("198.18.")) and (not ip_cand.startswith("127.")):
                with self._lock:
                    self._physical_bind_ip = ip_cand
                return
        except Exception:
            pass
        with self._lock:
            self._physical_bind_ip = ""

    def update_route(
        self,
        remote_host: str,
        remote_port: int,
        vector: BypassVector,
        custom_stride: int = 400,
        jitter_bytes: int = 20,
        raw_passthrough: bool = False,
        flush_existing_pool: bool = False,
        preserve_single_tls_record: bool = False,
    ):
        clean_host = (remote_host or "").strip()
        with self._lock:
            if hasattr(self, '_warm_pool'):
                self._warm_pool.clear()
            self.preserve_single_tls_record = bool(preserve_single_tls_record)
            host_changed = clean_host and (clean_host != self.remote_host)
            self.remote_host = clean_host
            self.remote_port = int(remote_port)
            self.active_vector = vector
            self.custom_stride = max(64, int(custom_stride or 400))
            self.jitter_bytes = max(0, int(jitter_bytes or 0))
            self.raw_passthrough = bool(raw_passthrough)
            if flush_existing_pool:
                self._generation += 1

        if host_changed and (self._on_endpoint_change is not None):
            try:
                self._on_endpoint_change(clean_host)
            except Exception:
                pass

        if flush_existing_pool:
            self.drop_active_connections()

    def drop_active_connections(self):
        if hasattr(self, '_warm_pool'): self._warm_pool.clear()
        with self._lock:
            socks = list(self._active_sockets)
            self._active_sockets.clear()
        for s in socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                s.close()
            except Exception:
                pass

    def start(self):
        if self.running:
            return
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", self.listen_port))
        srv.listen(256)
        self._server_sock = srv
        self.running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def stop(self):
        if hasattr(self, '_warm_pool'): self._warm_pool.stop()
        self.running = False
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except Exception:
                pass
            self._server_sock = None
        self.drop_active_connections()

    def _accept_loop(self):
        while self.running and (self._server_sock is not None):
            try:
                client_sock, _ = self._server_sock.accept()
                threading.Thread(
                    target=self._handle_session,
                    args=(client_sock,),
                    daemon=True,
                ).start()
            except Exception:
                if not self.running:
                    break
                time.sleep(0.05)

    @classmethod
    def _tune_socket(cls, sock: socket.socket, is_remote: bool = False):
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, cls.RX_SOCK_BUF)
            sock.setsockopt(
                socket.SOL_SOCKET,
                socket.SO_SNDBUF,
                cls.TX_ASYMMETRIC_BUF if is_remote else cls.RX_SOCK_BUF,
            )
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except Exception:
            pass

    def _ensure_v170_dial_engines(self) -> None:
        if not hasattr(self, '_warm_pool'):
            self._warm_pool = WarmSocketPool(log_fn=getattr(self, '_log', None))
        if not hasattr(self, '_racing_dialer'):
            self._racing_dialer = AdaptiveRacingDialer(log_fn=getattr(self, '_log', None))
        if not hasattr(self, '_race_alt_ips'):
            self._race_alt_ips = []
        if not hasattr(self, '_warm_pool_enabled'):
            self._warm_pool_enabled = True
        if not hasattr(self, '_racing_enabled'):
            self._racing_enabled = True
        if not hasattr(self, '_needs_race_next'):
            self._needs_race_next = True

    def configure_v170_acceleration(self, warm_pool: bool = True, racing: bool = True, alt_ips=None) -> None:
        self._ensure_v170_dial_engines()
        self._warm_pool_enabled = bool(warm_pool)
        self._racing_enabled = bool(racing)
        if alt_ips is not None:
            self._race_alt_ips = [str(x).strip() for x in alt_ips if str(x).strip()][:3]
        if not self._warm_pool_enabled:
            self._warm_pool.stop()
        else:
            with self._lock:
                _rh = self.remote_host
                _rp = int(self.remote_port or 0)
                _bip = self._physical_bind_ip or ''
            if _rh and _rp > 0:
                self._warm_pool.configure(
                    _rh, _rp,
                    bind_ip=_bip,
                tune_fn=getattr(self, '_tune_socket', None),
                enabled=True,
            )

    def notify_early_rst(self) -> None:
        self._ensure_v170_dial_engines()
        self._needs_race_next = True
        self._warm_pool.clear()
        if getattr(self, 'remote_host', ''):
            self._racing_dialer.mark_failed(self.remote_host)

    def flush_warm_pool(self) -> None:
        if hasattr(self, '_warm_pool'):
            self._warm_pool.clear()

    def get_traffic_counters(self):
        return int(getattr(self, 'rx_bytes_total', 0) or 0), int(getattr(self, 'tx_bytes_total', 0) or 0)

    def _dial_remote(self, *args, **kwargs):
        self._ensure_v170_dial_engines()
        r_host = str(getattr(self, 'remote_host', '') or '').strip()
        r_port = int(getattr(self, 'remote_port', 0) or 0)
        bind_ip = str(self._physical_bind_ip or '').strip()
        tune_fn = getattr(self, '_tune_socket', None)
        if self._warm_pool_enabled and r_host and r_port > 0:
            warm_s = self._warm_pool.acquire(r_host, r_port)
            if warm_s is not None:
                return warm_s
        if self._racing_enabled and self._needs_race_next and self._race_alt_ips and r_host and r_port > 0:
            cands = [(r_host, r_port)] + [(ip, r_port) for ip in self._race_alt_ips if ip != r_host]
            s_win, win_t, ms = self._racing_dialer.race_connect(cands, bind_ip=bind_ip, tune_fn=tune_fn)
            if s_win is not None:
                self._needs_race_next = False
                if win_t[0] and win_t[0] != r_host:
                    self.remote_host = win_t[0]
                    self._log(f'[Racing] Faster path won in {int(ms)}ms -> {win_t[0]}:{win_t[1]}')
                if self._warm_pool_enabled:
                    self._warm_pool.configure(self.remote_host, r_port, bind_ip=bind_ip, tune_fn=tune_fn, enabled=True)
                return s_win
        sock = self._dial_remote_orig(*args, **kwargs)
        if sock is not None and self._warm_pool_enabled and r_host and r_port > 0:
            self._needs_race_next = False
            self._warm_pool.configure(r_host, r_port, bind_ip=bind_ip, tune_fn=tune_fn, enabled=True)
        return sock

    def _dial_remote_orig(self, host: str, port: int, bind_ip: str) -> socket.socket:
        remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._tune_socket(remote, is_remote=True)
        remote.settimeout(7.0)
        if bind_ip:
            try:
                remote.bind((bind_ip, 0))
            except Exception:
                pass
        _t_dial = time.perf_counter()
        remote.connect((host, int(port)))
        _now_d = time.monotonic()
        if (_now_d - getattr(self, '_last_diag_ts', 0.0)) > 8.0:
            self._last_diag_ts = _now_d
            _d_ms = int((time.perf_counter() - _t_dial) * 1000)
            _v = getattr(self, 'active_vector', None)
            _vid = getattr(_v, 'vector_id', 'DIRECT')
            _vmode = getattr(_v, 'hybrid_mode', '') or getattr(_v, 'family', '')
            if hasattr(self, '_log'):
                self._log(f'[Mutator-Net] Upstream TCP connected in {_d_ms}ms -> {self.remote_host}:{self.remote_port} | Vector={_vid} ({_vmode})')
        remote.settimeout(180.0)
        try:
            if hasattr(socket, 'TCP_MAXSEG'):
                remote.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, BRIDGE_TUNING["mss"] or 1220)
        except Exception:
            pass
        return remote

    def _transmit_uplink_stream(
        self,
        remote_sock: socket.socket,
        payload: bytes,
        vec: BypassVector,
        flight_no: int,
        session_tx_bytes: int,
        stride: int,
        jitter: int,
        fastpath_unlocked: bool,
    ) -> bool:
        total_len = len(payload)
        if total_len == 0:
            return fastpath_unlocked

        # VEC-27 / VEC-28: Strict Regional PMTU & Anti-16KB Flow-Stall Ceiling on ALL flights
        if vec.hybrid_mode in ("regional_pmtu_1180", "anti_16kb_flow_stall"):
            max_cap = 1140 if vec.hybrid_mode == "regional_pmtu_1180" else 880
            if total_len > max_cap:
                mv = memoryview(payload)
                pos = 0
                c_idx = 0
                while pos < total_len:
                    jit = random.randint(-40, 20)
                    step = max(360, min(max_cap, max_cap + jit))
                    end = min(total_len, pos + step)
                    remote_sock.sendall(mv[pos:end])
                    pos = end
                    c_idx += 1
                    if pos < total_len and (c_idx % 4 == 0):
                        time.sleep(0.0004)
            else:
                remote_sock.sendall(payload)
            return fastpath_unlocked

        # Method 3: Zero-Copy Bulk Fast-Path unlock after initial 16KB
        if vec.hybrid_mode == "fastpath_nic_offload_bypass":
            if (not fastpath_unlocked) and (session_tx_bytes >= 16384 or flight_no >= 4):
                try:
                    remote_sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, self.TX_BULK_FASTPATH_BUF)
                except Exception:
                    pass
                fastpath_unlocked = True

            if fastpath_unlocked:
                mv = memoryview(payload)
                pos = 0
                step = 32768
                while pos < total_len:
                    remote_sock.sendall(mv[pos : pos + step])
                    pos += step
                return True

        # Method 1: RFC Record-Boundary + Token-Bucket CWND Pacing on first 48KB
        if vec.hybrid_mode == "cwnd_token_bucket":
            if session_tx_bytes <= 49152 and total_len > 900:
                mv = memoryview(payload)
                pos = 0
                seg_cnt = 0
                while pos < total_len:
                    step = random.randint(880, 1120)
                    end = min(total_len, pos + step)
                    remote_sock.sendall(mv[pos:end])
                    pos = end
                    seg_cnt += 1
                    if pos < total_len and (seg_cnt % 3 == 0):
                        time.sleep(0.0005)
                return fastpath_unlocked

        if vec.uplink_oob_shield and (flight_no == 2) and (total_len > 64):
            split_pt = min(total_len // 2, max(64, stride // 2))
            remote_sock.sendall(payload[:split_pt])
            try:
                remote_sock.send(bytes([random.randint(0x41, 0x5A)]), socket.MSG_OOB)
            except Exception:
                pass
            payload = payload[split_pt:]
            total_len = len(payload)

        clamp = int(vec.uplink_mss_clamp or 0)
        if (2 <= flight_no <= 5) and (total_len > 360) and (session_tx_bytes <= 32768):
            base_step = min(clamp if clamp > 0 else 860, max(280, stride * 2))
            mv = memoryview(payload)
            pos = 0
            seg_idx = 0
            while pos < total_len:
                jit = random.randint(-min(40, jitter), min(40, jitter)) if jitter > 0 else 0
                step = max(200, min(1280, base_step + jit))
                end = min(total_len, pos + step)
                remote_sock.sendall(mv[pos:end])
                pos = end
                seg_idx += 1
                if (pos < total_len) and (seg_idx % 3 == 0):
                    time.sleep(0.0006)
            return fastpath_unlocked

        if total_len > 1420 and clamp > 0:
            max_seg = max(512, min(1380, clamp))
            mv = memoryview(payload)
            pos = 0
            burst_chunks = 0
            while pos < total_len:
                jit = random.randint(-28, 28)
                chunk_len = max(420, min(1380, max_seg + jit))
                end = min(total_len, pos + chunk_len)
                remote_sock.sendall(mv[pos:end])
                pos = end
                burst_chunks += 1
                if (pos < total_len) and (burst_chunks % 8 == 0):
                    time.sleep(0.0004)
        else:
            remote_sock.sendall(payload)

        return fastpath_unlocked

    def _handle_session(self, client_sock: socket.socket):
        remote_sock: Optional[socket.socket] = None
        with self._lock:
            target_host = self.remote_host
            target_port = self.remote_port
            vec = self.active_vector
            stride = self.custom_stride
            jitter = self.jitter_bytes
            passthrough = self.raw_passthrough
            preserve_tls = getattr(self, "preserve_single_tls_record", False)
            bind_ip = self._physical_bind_ip
            my_gen = self._generation

        if not target_host:
            try:
                client_sock.close()
            except Exception:
                pass
            return

        try:
            self._tune_socket(client_sock, is_remote=False)
            remote_sock = self._dial_remote(target_host, target_port, bind_ip)

            with self._lock:
                if my_gen != self._generation:
                    raise RuntimeError("Route generation changed")
                self._active_sockets.add(client_sock)
                self._active_sockets.add(remote_sock)
                self.active_session_count += 1

            down_thread = threading.Thread(
                target=self._pipe_remote_to_client,
                args=(remote_sock, client_sock),
                daemon=True,
            )
            down_thread.start()

            flight = 0
            session_tx = 0
            fastpath_unlocked = False

            while self.running:
                data = client_sock.recv(self.RECV_BUFFER)
                if not data:
                    break
                flight += 1
                data_len = len(data)
                session_tx += data_len
                with self._lock:
                    self.tx_bytes_total += data_len

                if passthrough or (vec.family == "DIRECT"):
                    remote_sock.sendall(data)
                elif (
                    flight == 1
                    or (flight <= vec.frag_flights and vec.family == "FRAGMENT")
                    or (flight <= vec.frag_flights and vec.hybrid_mode in ("multiflight_asymmetric_0x17", "anti_16kb_flow_stall"))
                ):
                    TlsByteMutator.transmit_mutated_flight(
                        sock=remote_sock,
                        payload=data,
                        vec=vec,
                        flight_index=flight,
                        custom_stride=stride,
                        jitter_bytes=jitter,
                        preserve_single_tls_record=preserve_tls,
                    )
                else:
                    fastpath_unlocked = self._transmit_uplink_stream(
                        remote_sock=remote_sock,
                        payload=data,
                        vec=vec,
                        flight_no=flight,
                        session_tx_bytes=session_tx,
                        stride=stride,
                        jitter=jitter,
                        fastpath_unlocked=fastpath_unlocked,
                    )

            down_thread.join(timeout=2.0)
        except Exception:
            pass
        finally:
            with self._lock:
                self._active_sockets.discard(client_sock)
                if remote_sock is not None:
                    self._active_sockets.discard(remote_sock)
                self.active_session_count = max(0, self.active_session_count - 1)
            for s in (client_sock, remote_sock):
                if s is not None:
                    try:
                        s.close()
                    except Exception:
                        pass

    def _pipe_remote_to_client(self, remote_sock: socket.socket, client_sock: socket.socket):
        buf = _RELAY_BUF_POOL.acquire()
        view = memoryview(buf)
        try:
            while self.running:
                n = remote_sock.recv_into(view)
                if n <= 0:
                    break
                with self._lock:
                    self.rx_bytes_total += n
                client_sock.sendall(view[:n])
        except Exception:
            pass
        finally:
            _RELAY_BUF_POOL.release(buf)
            try:
                client_sock.shutdown(socket.SHUT_WR)
            except Exception:
                pass

    def set_finalmask(self, enabled: bool, raw_json: str = '') -> tuple:
        if not enabled:
            self._finalmask_engine = None
            self._log('[FinalMask] Disabled live on bridge.')
            return True, 'Disabled'
        from alan_dpi.engine.finalmask import FinalMaskFragmentEngine
        ok, eng, msg = FinalMaskFragmentEngine.parse_and_validate(raw_json)
        if ok and eng is not None:
            self._finalmask_engine = eng
            self._log(f'[FinalMask] Enabled live on bridge -> {msg}')
            return True, msg
        self._finalmask_engine = None
        self._log(f'[FinalMask] Rejected invalid JSON: {msg}')
        return False, msg

    def _transmit_with_finalmask_if_active(self, remote_sock, payload: bytes, packet_index: int = 1) -> bool:
        fm = getattr(self, '_finalmask_engine', None)
        if fm is None or not payload:
            return False
        fm.transmit(remote_sock, payload, packet_index=packet_index)
        return True

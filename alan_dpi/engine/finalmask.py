import json
import random
import socket
import threading
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple


DEFAULT_FINALMASK_JSON = json.dumps(
    {
        "tcp": [
            {
                "type": "fragment",
                "settings": {
                    "packets": "tlshello",
                    "length": "10-30",
                    "delay": "5-15",
                    "maxSplit": 64,
                },
            }
        ]
    },
    indent=2,
)


@dataclass
class FinalMaskStep:
    packets_mode: str  # "tlshello" | "range"
    pkt_lo: int
    pkt_hi: int
    len_lo: int
    len_hi: int
    delay_lo_ms: int
    delay_hi_ms: int
    max_split: int = 128


class FinalMaskFragmentEngine:
    """
    Full FinalMask JSON fragment engine for Windows Desktop (v1.8.0):
      - Parses & validates `{"tcp": [{"type": "fragment", "settings": {...}}]}`
      - Supports `packets` ("tlshello", int, or "lo-hi"), `length`/`lengths`, `delay`/`delays`,
        `maxSplit`, and chained multi-layer fragment steps.
      - Coalesces first TLS record (0x16) before slicing & merges writes when delay == 0.
    """

    def __init__(self, steps: Optional[List[FinalMaskStep]] = None):
        self.steps: List[FinalMaskStep] = list(steps or [])

    @staticmethod
    def _parse_range(raw, default_lo: int, default_hi: int, min_v: int = 0, max_v: int = 65535) -> Tuple[int, int]:
        if raw is None or raw == "":
            return default_lo, default_hi
        if isinstance(raw, (int, float)):
            v = max(min_v, min(max_v, int(raw)))
            return v, v
        s = str(raw).strip()
        if "-" in s and s.count("-") == 1:
            a, b = s.split("-", 1)
            if a.strip().isdigit() and b.strip().isdigit():
                lo = max(min_v, min(max_v, int(a.strip())))
                hi = max(min_v, min(max_v, int(b.strip())))
                return (lo, hi) if lo <= hi else (hi, lo)
        if s.isdigit():
            v = max(min_v, min(max_v, int(s)))
            return v, v
        raise ValueError(f"Invalid range value: {raw!r}")

    @classmethod
    def parse_and_validate(cls, raw_json: str) -> Tuple[bool, Optional["FinalMaskFragmentEngine"], str]:
        txt = str(raw_json or "").strip()
        if not txt:
            return False, None, "FinalMask JSON is empty."
        try:
            obj = json.loads(txt)
        except Exception as exc:
            return False, None, f"Invalid JSON syntax: {exc}"
        if not isinstance(obj, dict):
            return False, None, "Root must be a JSON object."

        tcp_list = obj.get("tcp")
        if not isinstance(tcp_list, list) or not tcp_list:
            return False, None, "Missing non-empty 'tcp' array."

        steps: List[FinalMaskStep] = []
        for idx, entry in enumerate(tcp_list):
            if not isinstance(entry, dict):
                return False, None, f"tcp[{idx}] must be an object."
            if str(entry.get("type") or "").strip().lower() != "fragment":
                return False, None, f"tcp[{idx}].type must be 'fragment'."
            st = entry.get("settings")
            if not isinstance(st, dict):
                return False, None, f"tcp[{idx}].settings must be an object."

            pkts_raw = st.get("packets", "tlshello")
            if isinstance(pkts_raw, str) and pkts_raw.strip().lower() == "tlshello":
                p_mode, p_lo, p_hi = "tlshello", 1, 1
            else:
                p_lo, p_hi = cls._parse_range(pkts_raw, 1, 1, min_v=1, max_v=64)
                p_mode = "range"

            len_raw = st.get("lengths") if "lengths" in st else st.get("length", "10-30")
            dly_raw = st.get("delays") if "delays" in st else st.get("delay", "5-15")
            l_lo, l_hi = cls._parse_range(len_raw, 10, 30, min_v=1, max_v=4096)
            d_lo, d_hi = cls._parse_range(dly_raw, 0, 15, min_v=0, max_v=500)
            max_sp = max(1, min(512, int(st.get("maxSplit", 128) or 128)))
            steps.append(FinalMaskStep(p_mode, p_lo, p_hi, l_lo, l_hi, d_lo, d_hi, max_sp))

        return True, cls(steps), f"Valid FinalMask ({len(steps)} layer(s))."

    @staticmethod
    def is_tls_client_hello(data: bytes) -> bool:
        return len(data) >= 6 and data[0] == 0x16 and data[1] == 0x03 and data[5] == 0x01

    @staticmethod
    def coalesce_first_tls_record(initial_chunk: bytes, client_sock: Optional[socket.socket] = None, max_wait_s: float = 0.08) -> bytes:
        """Ensures complete first TLS 0x16 record is buffered before fragmenting."""
        buf = bytearray(initial_chunk)
        if len(buf) < 5 or buf[0] != 0x16 or buf[1] != 0x03:
            return bytes(buf)
        rec_len = int.from_bytes(buf[3:5], "big")
        need = 5 + rec_len
        if len(buf) >= need or client_sock is None or need > 16384:
            return bytes(buf)
        prev_to = client_sock.gettimeout()
        try:
            client_sock.settimeout(max_wait_s)
            while len(buf) < need:
                more = client_sock.recv(min(4096, need - len(buf)))
                if not more:
                    break
                buf.extend(more)
        except Exception:
            pass
        finally:
            try:
                client_sock.settimeout(prev_to)
            except Exception:
                pass
        return bytes(buf)

    def _slice_with_step(self, payload: bytes, step: FinalMaskStep) -> List[Tuple[bytes, int]]:
        out: List[Tuple[bytes, int]] = []
        pos = 0
        n = len(payload)
        splits = 0
        while pos < n:
            if splits >= step.max_split:
                out.append((payload[pos:], 0))
                break
            chunk_sz = random.randint(step.len_lo, step.len_hi)
            end = min(n, pos + chunk_sz)
            dly = random.randint(step.delay_lo_ms, step.delay_hi_ms) if end < n else 0
            out.append((payload[pos:end], dly))
            pos = end
            splits += 1
        return out

    def build_plan(self, payload: bytes, packet_index: int = 1) -> List[Tuple[bytes, int]]:
        """
        Applies all matching FinalMask layers sequentially and returns [(bytes_chunk, delay_ms), ...].
        """
        if not self.steps or not payload:
            return [(payload, 0)]

        is_hello = self.is_tls_client_hello(payload)
        active = False
        segments: List[Tuple[bytes, int]] = [(payload, 0)]

        for step in self.steps:
            applies = (step.packets_mode == "tlshello" and is_hello) or (
                step.packets_mode == "range" and step.pkt_lo <= packet_index <= step.pkt_hi
            )
            if not applies:
                continue
            active = True
            next_segs: List[Tuple[bytes, int]] = []
            for seg_bytes, seg_delay in segments:
                sub = self._slice_with_step(seg_bytes, step)
                if sub and seg_delay > 0:
                    last_b, last_d = sub[-1]
                    sub[-1] = (last_b, max(last_d, seg_delay))
                next_segs.extend(sub)
            segments = next_segs

        if not active:
            return [(payload, 0)]

        # Coalesce adjacent chunks that have 0ms delay between them for cleaner syscalls
        merged: List[Tuple[bytes, int]] = []
        for chunk, dly in segments:
            if merged and merged[-1][1] == 0 and dly == 0:
                merged[-1] = (merged[-1][0] + chunk, 0)
            else:
                merged.append((chunk, dly))
        return merged

    def transmit(self, sock: socket.socket, payload: bytes, packet_index: int = 1) -> int:
        plan = self.build_plan(payload, packet_index=packet_index)
        sent = 0
        for chunk, dly_ms in plan:
            if chunk:
                sock.sendall(chunk)
                sent += len(chunk)
            if dly_ms > 0:
                time.sleep(dly_ms / 1000.0)
        return sent


class FinalMaskLoopbackProxy:
    """
    Lightweight ephemeral TCP loopback forwarder (`127.0.0.1:0`) that applies FinalMask
    before an Xray outbound dials a target IP:Port (used in Stage-3 IP Scanner config tests).
    """

    def __init__(self, remote_ip: str, remote_port: int, engine: FinalMaskFragmentEngine):
        self.remote_ip = str(remote_ip).strip("[]")
        self.remote_port = int(remote_port)
        self.engine = engine
        self._srv: Optional[socket.socket] = None
        self._stop = threading.Event()
        self.local_port: int = 0

    def start(self) -> int:
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(16)
        self._srv.settimeout(0.5)
        self.local_port = int(self._srv.getsockname()[1])
        threading.Thread(target=self._accept_loop, daemon=True).start()
        return self.local_port

    def stop(self) -> None:
        self._stop.set()
        if self._srv is not None:
            try:
                self._srv.close()
            except Exception:
                pass
            self._srv = None

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._srv is not None:
            try:
                cli, _ = self._srv.accept()
            except socket.timeout:
                continue
            except Exception:
                break
            threading.Thread(target=self._handle, args=(cli,), daemon=True).start()

    def _handle(self, cli: socket.socket) -> None:
        fam = socket.AF_INET6 if ":" in self.remote_ip else socket.AF_INET
        rem = socket.socket(fam, socket.SOCK_STREAM)
        try:
            rem.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            rem.settimeout(4.0)
            rem.connect((self.remote_ip, self.remote_port))
            rem.settimeout(12.0)
            cli.settimeout(12.0)

            def _down():
                try:
                    while True:
                        d = rem.recv(32768)
                        if not d:
                            break
                        cli.sendall(d)
                except Exception:
                    pass
                finally:
                    try:
                        cli.shutdown(socket.SHUT_WR)
                    except Exception:
                        pass

            t = threading.Thread(target=_down, daemon=True)
            t.start()
            pkt_idx = 0
            while True:
                d = cli.recv(32768)
                if not d:
                    break
                pkt_idx += 1
                if pkt_idx == 1:
                    d = self.engine.coalesce_first_tls_record(d, cli)
                self.engine.transmit(rem, d, packet_index=pkt_idx)
            t.join(timeout=1.5)
        except Exception:
            pass
        finally:
            for s in (cli, rem):
                try:
                    s.close()
                except Exception:
                    pass

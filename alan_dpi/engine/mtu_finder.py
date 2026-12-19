import os
import re
import subprocess
from typing import Callable, Dict, List, Optional, Tuple


class MtuFinder:
    """
    Windows PMTU Discovery Engine (inspired by nitred/nr-wg-mtu-finder).
    Uses binary search with Don't-Fragment ICMP packets (`ping -f -l <payload>`)
    to discover the exact path MTU without fragmentation, plus safe overhead margin
    for TUN/Xray/Fragment encapsulation.
    """

    IP_ICMP_HEADER_BYTES = 28  # 20B IPv4 header + 8B ICMP header

    @staticmethod
    def _probe_df_payload(target: str, payload_size: int, timeout_ms: int = 1200) -> bool:
        if os.name != "nt":
            return payload_size <= 1472
        try:
            res = subprocess.run(
                ["ping", "-n", "1", "-f", "-l", str(int(payload_size)), "-w", str(int(timeout_ms)), str(target)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=max(2.0, (timeout_ms / 1000.0) + 1.0),
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            out = (res.stdout or "") + (res.stderr or "")
            low = out.lower()
            if "needs to be fragmented" in low or "packet needs" in low or "100% loss" in low:
                return False
            return res.returncode == 0 and ("ttl=" in low or "bytes=" in low)
        except Exception:
            return False

    @classmethod
    def discover_optimal_mtu(
        cls,
        target: str = "1.1.1.1",
        min_mtu: int = 1200,
        max_mtu: int = 1500,
        encapsulation_overhead: int = 80,
        on_step: Optional[Callable[[int, bool], None]] = None,
    ) -> Dict[str, object]:
        """
        Binary-searches path MTU between [min_mtu..max_mtu].
        Returns path_mtu, recommended_tun_mtu (path_mtu - overhead, clamped 1200..1460),
        recommended_mss (recommended_tun_mtu - 40), and step history.
        """
        lo_p = max(548, int(min_mtu) - cls.IP_ICMP_HEADER_BYTES)
        hi_p = min(1472, int(max_mtu) - cls.IP_ICMP_HEADER_BYTES)
        best_p = -1
        steps = []

        # Quick baseline test on lo_p first
        if not cls._probe_df_payload(target, lo_p):
            # Try secondary target if ICMP to 1.1.1.1 is blocked
            alt = "8.8.8.8" if target != "8.8.8.8" else "4.2.2.4"
            if cls._probe_df_payload(alt, lo_p):
                target = alt
                best_p = lo_p
            else:
                return {
                    "ok": False,
                    "target": target,
                    "path_mtu": 1280,
                    "recommended_tun_mtu": 1280,
                    "recommended_mss": 1220,
                    "steps": steps,
                    "message": "ICMP DF probe blocked on ISP; safe default MTU=1280 / MSS=1220 recommended.",
                }
        else:
            best_p = lo_p

        lo, hi = lo_p + 1, hi_p
        while lo <= hi:
            mid = (lo + hi) // 2
            ok = cls._probe_df_payload(target, mid)
            mtu_val = mid + cls.IP_ICMP_HEADER_BYTES
            steps.append({"mtu": mtu_val, "ok": ok})
            if callable(on_step):
                try:
                    on_step(mtu_val, ok)
                except Exception:
                    pass
            if ok:
                best_p = mid
                lo = mid + 1
            else:
                hi = mid - 1

        path_mtu = best_p + cls.IP_ICMP_HEADER_BYTES
        # Round down to multiple of 8 for clean tunnel framing
        raw_tun = max(1200, min(1460, path_mtu - max(40, int(encapsulation_overhead))))
        rec_tun = (raw_tun // 8) * 8
        rec_mss = max(1160, min(1420, rec_tun - 40))

        return {
            "ok": True,
            "target": target,
            "path_mtu": path_mtu,
            "recommended_tun_mtu": rec_tun,
            "recommended_mss": rec_mss,
            "steps": steps,
            "message": f"Path MTU={path_mtu}B -> Optimal TUN MTU={rec_tun} / TCP MSS={rec_mss} (via {target})",
        }

    _last_cached_result: Optional[Dict[str, object]] = None

    @classmethod
    def get_cached_result(cls) -> Optional[Dict[str, object]]:
        return dict(cls._last_cached_result) if cls._last_cached_result else None

    @classmethod
    def clear_cache(cls) -> None:
        cls._last_cached_result = None

    @staticmethod
    def _parse_ping_rtt_ms(output: str) -> str:
        import re as _re
        m = _re.search(r"time[=<]\s*([0-9.]+)\s*ms", str(output or ""), _re.IGNORECASE)
        return f"{m.group(1)}ms" if m else ""

    @classmethod
    def _probe_ping_ex(
        cls,
        target: str,
        payload_size: int,
        dont_fragment: bool = True,
        timeout_ms: int = 1500,
    ) -> Tuple[bool, str]:
        if os.name != "nt":
            return (payload_size <= 1472), ("OK (sim)" if payload_size <= 1472 else "Fragmentation Needed")
        cmd = ["ping", "-n", "1"]
        if dont_fragment:
            cmd.append("-f")
        cmd.extend(["-l", str(int(payload_size)), "-w", str(int(timeout_ms)), str(target)])
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=max(2.0, (timeout_ms / 1000.0) + 1.0),
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            out = (res.stdout or "") + (res.stderr or "")
            low = out.lower()
            if any(tok in low for tok in ("needs to be fragmented", "packet needs", "message too long", "frag needed")):
                return False, "Fragmentation Needed"
            if "100% loss" in low or "request timed out" in low:
                return False, "Dropped / Timeout"
            ok = (res.returncode == 0) and ("ttl=" in low or "bytes=" in low)
            if ok:
                rtt = cls._parse_ping_rtt_ms(out)
                return True, f"OK ({rtt})" if rtt else "OK"
            return False, "Dropped / Timeout"
        except Exception as exc:
            return False, type(exc).__name__

    @staticmethod
    def _tcp_443_reachable(target: str, timeout_s: float = 1.8) -> bool:
        import socket as _sock
        try:
            fam = _sock.AF_INET6 if ":" in str(target) else _sock.AF_INET
            s = _sock.socket(fam, _sock.SOCK_STREAM)
            s.settimeout(timeout_s)
            try:
                s.connect((target, 443))
                return True
            finally:
                s.close()
        except Exception:
            return False

    @classmethod
    def discover_optimal_mtu_v2(
        cls,
        target: str = "1.1.1.1",
        min_mtu: int = 1200,
        max_mtu: int = 1500,
        encapsulation_overhead: int = 60,
        stop_event=None,
        on_step: Optional[Callable[[int, bool, str], None]] = None,
    ) -> Dict[str, object]:
        """
        Android v2.8.0 AlanMtuScanner port for Windows:
          - DF-bit ICMP binary search (1200..1500, payload = MTU - 28)
          - Fallback to plain ICMP payload sweep when DF is stripped/blocked
          - Fallback to TCP:443 reachability check when ICMP is fully blocked (1420 / 1380)
          - Cancellable via stop_event, caches last result, zero idle overhead.
        """
        import socket as _sock
        clean_target = str(target or "1.1.1.1").strip() or "1.1.1.1"
        try:
            target_ip = _sock.gethostbyname(clean_target)
        except Exception:
            target_ip = clean_target

        lo_bound = max(1200, min(1492, int(min_mtu or 1200)))
        hi_bound = max(lo_bound, min(1500, int(max_mtu or 1500)))
        lo_p = lo_bound - cls.IP_ICMP_HEADER_BYTES
        hi_p = hi_bound - cls.IP_ICMP_HEADER_BYTES
        steps: List[Dict[str, object]] = []

        def _cancelled() -> bool:
            return bool(stop_event is not None and stop_event.is_set())

        use_df = True
        method_used = "ICMP DF Binary Search"
        targets = [target_ip] + [t for t in ("1.1.1.1", "8.8.8.8", "4.2.2.4") if t != target_ip]

        chosen_target = ""
        base_detail = ""
        for cand in targets:
            if _cancelled():
                return {"ok": False, "target": target_ip, "path_mtu": 0, "recommended_tun_mtu": 1280, "recommended_mss": 1240, "method_used": "STOPPED", "steps": steps, "message": "MTU scan cancelled."}
            ok_df, detail = cls._probe_ping_ex(cand, lo_p, dont_fragment=True)
            if ok_df:
                chosen_target = cand
                base_detail = detail
                break
            base_detail = detail

        if not chosen_target:
            ok_plain, p_detail = cls._probe_ping_ex(target_ip, lo_p, dont_fragment=False)
            if ok_plain:
                use_df = False
                method_used = "ICMP Payload Sweep"
                chosen_target = target_ip
                base_detail = p_detail
            else:
                tcp_ok = cls._tcp_443_reachable(target_ip)
                safe_mtu = 1420 if tcp_ok else 1380
                res = {
                    "ok": tcp_ok,
                    "target": target_ip,
                    "path_mtu": safe_mtu,
                    "recommended_tun_mtu": safe_mtu,
                    "recommended_mss": max(1160, safe_mtu - 40),
                    "method_used": "TCP-Safe Fallback (ICMP Blocked)",
                    "steps": steps,
                    "message": f"ICMP blocked (TCP:443={'OK' if tcp_ok else 'FAIL'}) -> Safe MTU={safe_mtu} / MSS={max(1160, safe_mtu - 40)}",
                }
                cls._last_cached_result = dict(res)
                return res

        steps.append({"mtu": lo_bound, "ok": True, "detail": base_detail})
        if callable(on_step):
            try:
                on_step(lo_bound, True, base_detail)
            except Exception:
                pass

        best_p = lo_p
        lo, hi = lo_p + 1, hi_p
        iters = 0
        while lo <= hi and iters < 10 and (not _cancelled()):
            iters += 1
            mid = (lo + hi) // 2
            ok, detail = cls._probe_ping_ex(chosen_target, mid, dont_fragment=use_df)
            mtu_val = mid + cls.IP_ICMP_HEADER_BYTES
            steps.append({"mtu": mtu_val, "ok": ok, "detail": detail})
            if callable(on_step):
                try:
                    on_step(mtu_val, ok, detail)
                except Exception:
                    pass
            if ok:
                best_p = mid
                lo = mid + 1
            else:
                hi = mid - 1

        path_mtu = best_p + cls.IP_ICMP_HEADER_BYTES
        raw_tun = (path_mtu - max(20, int(encapsulation_overhead))) if path_mtu >= 1460 else path_mtu
        rec_tun = max(1200, min(1480, (raw_tun // 8) * 8))
        rec_mss = max(1160, min(1440, rec_tun - 40))

        res = {
            "ok": True,
            "target": chosen_target,
            "path_mtu": path_mtu,
            "recommended_tun_mtu": rec_tun,
            "recommended_mss": rec_mss,
            "method_used": method_used,
            "steps": steps,
            "message": f"Path MTU={path_mtu}B -> Optimal TUN MTU={rec_tun} / TCP MSS={rec_mss} ({method_used} via {chosen_target})",
        }
        cls._last_cached_result = dict(res)
        return res


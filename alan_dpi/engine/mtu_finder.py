import os
import re
import subprocess
from typing import Callable, Dict, Optional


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

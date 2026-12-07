import json
import os
import re
import subprocess
import threading
import time
from typing import Dict, List, Optional, Tuple


class AlanCarrierMemory:
    """
    Windows network-aware vector learning engine (equivalent to Android AlanCarrierMemory).
    Segments learned vector stats (success rate, EMA latency, cooldown, best Clean IP)
    by active Windows network identity: Wi-Fi SSID or active NIC/default gateway.
    Supports Strict Method Lock (returns only the locked vector with zero auto-rotation).
    """

    COOLDOWN_SEC = 12.0
    EMA_ALPHA = 0.30

    def __init__(self, configs_dir: str, log_fn=None):
        self.configs_dir = configs_dir
        self.file_path = os.path.join(configs_dir, "carrier_memory.json")
        self._log_fn = log_fn
        self._lock = threading.RLock()
        self._data: Dict[str, dict] = {"version": 1, "networks": {}}
        self._cached_net_key: str = "default_net"
        self._cached_net_ts: float = 0.0
        self.load()

    def _log(self, msg: str) -> None:
        if callable(self._log_fn):
            try:
                self._log_fn(msg)
            except Exception:
                pass

    def load(self) -> None:
        with self._lock:
            if not os.path.isfile(self.file_path):
                return
            try:
                with open(self.file_path, "r", encoding="utf-8-sig") as fh:
                    raw = json.load(fh)
                if isinstance(raw, dict) and isinstance(raw.get("networks"), dict):
                    self._data = raw
            except Exception:
                pass

    def save(self) -> None:
        with self._lock:
            try:
                os.makedirs(self.configs_dir, exist_ok=True)
                tmp = self.file_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self._data, fh, indent=2, ensure_ascii=False)
                os.replace(tmp, self.file_path)
            except Exception:
                pass

    def detect_network_key(self, force: bool = False) -> str:
        now = time.monotonic()
        if (not force) and (now - self._cached_net_ts) < 15.0 and self._cached_net_key:
            return self._cached_net_key

        key = "default_net"
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW
            # 1. Check active Wi-Fi SSID
            try:
                out = subprocess.check_output(
                    ["netsh", "wlan", "show", "interfaces"],
                    text=True,
                    encoding="utf-8",
                    errors="ignore",
                    timeout=1.5,
                    creationflags=flags,
                )
                state_ok = bool(re.search(r"State\s*:\s*connected", out, re.I))
                m_ssid = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
                if state_ok and m_ssid:
                    ssid = m_ssid.group(1).strip()
                    if ssid and ssid.lower() != "bssid":
                        key = f"wifi:{ssid[:48]}"
            except Exception:
                pass

            # 2. Fallback to active default-route gateway / interface IP
            if key == "default_net":
                try:
                    out_r = subprocess.check_output(
                        ["route", "print", "0.0.0.0"],
                        text=True,
                        encoding="utf-8",
                        errors="ignore",
                        timeout=1.5,
                        creationflags=flags,
                    )
                    m_gw = re.search(r"0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)", out_r)
                    if m_gw:
                        key = f"lan:{m_gw.group(1)}"
                except Exception:
                    pass

        self._cached_net_key = key
        self._cached_net_ts = now
        return key

    def _net_bucket(self, net_key: Optional[str] = None) -> dict:
        nk = (net_key or self.detect_network_key()).strip() or "default_net"
        nets = self._data.setdefault("networks", {})
        bucket = nets.get(nk)
        if not isinstance(bucket, dict):
            bucket = {"vectors": {}, "best_clean_ip": "", "last_vector": "", "updated_at": 0.0}
            nets[nk] = bucket
        bucket.setdefault("vectors", {})
        return bucket

    def record_success(
        self,
        vector_id: str,
        latency_ms: float = 0.0,
        clean_ip: str = "",
        net_key: Optional[str] = None,
    ) -> None:
        vid = str(vector_id or "").strip()
        if not vid:
            return
        with self._lock:
            b = self._net_bucket(net_key)
            rec = b["vectors"].setdefault(
                vid,
                {"ok": 0, "fail": 0, "ema_ms": 0.0, "cooldown_until": 0.0, "last_ok": 0.0},
            )
            rec["ok"] = int(rec.get("ok", 0)) + 1
            rec["cooldown_until"] = 0.0
            rec["last_ok"] = time.time()
            lat = float(latency_ms or 0.0)
            if lat > 0:
                prev = float(rec.get("ema_ms", 0.0))
                rec["ema_ms"] = round(lat if prev <= 0 else (self.EMA_ALPHA * lat + (1.0 - self.EMA_ALPHA) * prev), 1)
            b["last_vector"] = vid
            if clean_ip and str(clean_ip).strip():
                b["best_clean_ip"] = str(clean_ip).strip()
            b["updated_at"] = time.time()
            self.save()

    def record_failure(self, vector_id: str, cooldown_sec: float = None, net_key: Optional[str] = None) -> None:
        vid = str(vector_id or "").strip()
        if not vid:
            return
        cd = self.COOLDOWN_SEC if cooldown_sec is None else max(1.0, float(cooldown_sec))
        with self._lock:
            b = self._net_bucket(net_key)
            rec = b["vectors"].setdefault(
                vid,
                {"ok": 0, "fail": 0, "ema_ms": 0.0, "cooldown_until": 0.0, "last_ok": 0.0},
            )
            rec["fail"] = int(rec.get("fail", 0)) + 1
            rec["cooldown_until"] = time.time() + cd
            b["updated_at"] = time.time()
            self.save()

    def is_in_cooldown(self, vector_id: str, net_key: Optional[str] = None) -> bool:
        vid = str(vector_id or "").strip()
        if not vid:
            return False
        with self._lock:
            b = self._net_bucket(net_key)
            rec = b["vectors"].get(vid)
            if not isinstance(rec, dict):
                return False
            return float(rec.get("cooldown_until", 0.0)) > time.time()

    def get_best_clean_ip(self, net_key: Optional[str] = None) -> str:
        with self._lock:
            b = self._net_bucket(net_key)
            return str(b.get("best_clean_ip") or "").strip()

    def rank_vector_plan(
        self,
        base_plan: List,
        cached_vector_id: str = "",
        strict_lock: bool = False,
        locked_vector_id: str = "",
        net_key: Optional[str] = None,
    ) -> List:
        """
        Orders a list of vector IDs (str) or BypassVector objects using learned carrier stats.
        When `strict_lock` is True and `locked_vector_id` is set, returns ONLY that vector.
        """
        if not base_plan:
            return []

        def _vid(item) -> str:
            return item if isinstance(item, str) else str(getattr(item, "vector_id", "") or "")

        if strict_lock and str(locked_vector_id or "").strip():
            target = str(locked_vector_id).strip()
            matched = [x for x in base_plan if _vid(x) == target]
            if matched:
                return [matched[0]]
            return [target] if isinstance(base_plan[0], str) else [base_plan[0]]

        now = time.time()
        with self._lock:
            b = self._net_bucket(net_key)
            vecs = b.get("vectors") or {}
            last_win = str(b.get("last_vector") or "")

            scored = []
            for idx, item in enumerate(base_plan):
                vid = _vid(item)
                rec = vecs.get(vid) if isinstance(vecs, dict) else None
                in_cd = bool(isinstance(rec, dict) and float(rec.get("cooldown_until", 0.0)) > now)
                ok = int(rec.get("ok", 0)) if isinstance(rec, dict) else 0
                fail = int(rec.get("fail", 0)) if isinstance(rec, dict) else 0
                ema = float(rec.get("ema_ms", 0.0)) if isinstance(rec, dict) else 0.0
                total = ok + fail
                rate = (ok / total) if total > 0 else 0.5

                # Tier 0: profile cached vector (unless in cooldown)
                # Tier 1: last network winner or proven high-rate vectors
                # Tier 2: untested vectors (keep original heuristic order)
                # Tier 3: vectors currently in 12s cooldown
                if in_cd:
                    tier = 3
                elif cached_vector_id and vid == cached_vector_id:
                    tier = 0
                elif ok > 0 and (vid == last_win or rate >= 0.6):
                    tier = 1
                else:
                    tier = 2

                sort_key = (
                    tier,
                    -rate if ok > 0 else 0.0,
                    ema if (ok > 0 and ema > 0) else 9999.0,
                    idx,
                )
                scored.append((sort_key, item))

            scored.sort(key=lambda pair: pair[0])
            return [item for _, item in scored]

    def summary(self) -> dict:
        with self._lock:
            nk = self.detect_network_key()
            b = self._net_bucket(nk)
            vecs = b.get("vectors") or {}
            top = sorted(
                ((vid, r) for vid, r in vecs.items() if isinstance(r, dict) and int(r.get("ok", 0)) > 0),
                key=lambda kv: (-int(kv[1].get("ok", 0)), float(kv[1].get("ema_ms", 9999.0) or 9999.0)),
            )[:5]
            return {
                "network_key": nk,
                "network_count": len(self._data.get("networks") or {}),
                "best_clean_ip": str(b.get("best_clean_ip") or ""),
                "last_vector": str(b.get("last_vector") or ""),
                "top_vectors": [
                    {
                        "vector_id": vid,
                        "ok": int(r.get("ok", 0)),
                        "fail": int(r.get("fail", 0)),
                        "ema_ms": float(r.get("ema_ms", 0.0)),
                    }
                    for vid, r in top
                ],
            }

    def clear(self) -> None:
        with self._lock:
            self._data = {"version": 1, "networks": {}}
            self.save()

    def export_dict(self) -> dict:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def import_dict(self, payload: dict) -> bool:
        if not isinstance(payload, dict) or not isinstance(payload.get("networks"), dict):
            return False
        with self._lock:
            self._data = json.loads(json.dumps(payload))
            self.save()
        return True

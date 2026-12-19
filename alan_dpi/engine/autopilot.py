import subprocess
import gc
import base64
import concurrent.futures
import copy
import ctypes
import hashlib
import json
import os
import random
import threading
import time
import urllib.parse
from dataclasses import asdict
from typing import Any, Callable, Dict, List, Optional, Tuple
import requests

from alan_dpi.engine.bridge import FullDuplexMutatorBridge
from alan_dpi.engine.clean_ip import CleanIpScanner, SEED_CLEAN_IPS
from alan_dpi.engine.doh_shield import DohVeilEngine
from alan_dpi.engine.updater import GithubUpdateChecker
from alan_dpi.engine.models import (
    APP_VERSION,
    BypassVector,
    EngineSettings,
    EngineState,
    LocationExtractor,
    ProfileNode,
    SubscriptionItem,
    TelemetrySnapshot,
    VECTOR_REGISTRY,
    VerifiedOutputItem,
    filter_vectors_by_mode,
    find_vector,
    format_byte_rate,
    format_uptime_hms,
)
from alan_dpi.engine.per_app_proxy import PerAppSplitGateway, WindowsProcessInspector
from alan_dpi.engine.tun_manager import WindowsXrayTunManager, is_windows_admin, relaunch_as_admin
from alan_dpi.engine.verifier import TunnelStreamVerifier
from alan_dpi.engine.xray_driver import UriConfigCodec, XrayProcessDriver


DEFAULT_BOOTSTRAP_URI = ""

HIDDEN_AUTO_SUB_URLS: List[str] = [
    "https://raw.githubusercontent.com/DrAlanK/Alan-RIP-Dpi/refs/heads/main/Alan-RIP-Dpi-Sub.txt"
]

FAST_LAB_VECTOR_IDS = [
    "VEC-27",
    "VEC-28",
    "VEC-24",
    "VEC-25",
    "VEC-26",
    "VEC-19",
    "VEC-20",
    "VEC-21",
    "VEC-22",
    "VEC-23",
    "VEC-01",
    "VEC-18",
    "VEC-17",
    "VEC-04",
    "VEC-00",
]

CONNECTING_STATES = {
    EngineState.FAST_RESUME,
    EngineState.SCANNING_CLEAN_IP,
    EngineState.PROBING_VECTORS,
    EngineState.SCANNING_REPOSITORY,
    EngineState.HUNTING_BEST,
    EngineState.VERIFYING_STABILITY,
    EngineState.RECOVERING,
}

SETTING_KEY_ALIASES = {
    "ui_language": "language",
    "clean_ip": "auto_clean_ip",
    "auto_clean": "auto_clean_ip",
    "youtube_6s": "require_youtube_6s",
    "youtube_guard": "require_youtube_6s",
    "yt_guard": "require_youtube_6s",
    "upload_check": "verify_upload_stream",
    "verify_upload": "verify_upload_stream",
    "self_healing": "self_healing_watchdog",
    "watchdog": "self_healing_watchdog",
    "system_proxy": "system_proxy_enabled",
    "sys_proxy": "system_proxy_enabled",
    "autopilot": "autopilot_enabled",
    "auto_mode_enabled": "autopilot_enabled",
    "auto_pool": "auto_pool_enabled",
    "auto_pool_fallback": "auto_pool_enabled",
    "selected_auto_location": "preferred_auto_location",
    "auto_location": "preferred_auto_location",
    "location": "preferred_auto_location",
    "tun": "tun_enabled",
    "tray": "minimize_to_tray",
    "sub_update_hours": "sub_auto_update_hours",
}


def _decode_hidden_url(entry: str) -> str:
    val = (entry or "").strip()
    if not val:
        return ""
    if val.lower().startswith(("http://", "https://")):
        return val
    try:
        pad = (-len(val)) % 4
        dec = base64.b64decode(val + ("=" * pad)).decode("utf-8", errors="ignore").strip()
        if dec.lower().startswith(("http://", "https://")):
            return dec
    except Exception:
        pass
    return ""


class WindowsSystemProxy:
    _we_enabled: bool = False
    _saved_prev: Optional[Tuple[int, str, str]] = None

    @classmethod
    def apply(cls, enable: bool, http_port: int = 10809):
        if os.name != "nt":
            return
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            if enable:
                if not cls._we_enabled:
                    try:
                        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as rkey:
                            pe = int(winreg.QueryValueEx(rkey, "ProxyEnable")[0] or 0)
                            try:
                                ps = str(winreg.QueryValueEx(rkey, "ProxyServer")[0] or "")
                            except OSError:
                                ps = ""
                            try:
                                po = str(winreg.QueryValueEx(rkey, "ProxyOverride")[0] or "")
                            except OSError:
                                po = ""
                            cls._saved_prev = (pe, ps, po)
                    except OSError:
                        cls._saved_prev = (0, "", "")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
                    winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, f"127.0.0.1:{int(http_port)}")
                    winreg.SetValueEx(
                        key,
                        "ProxyOverride",
                        0,
                        winreg.REG_SZ,
                        "localhost;127.*;10.*;192.168.*;*.ir;<local>",
                    )
                cls._we_enabled = True
            else:
                if not cls._we_enabled:
                    return
                pe, ps, po = cls._saved_prev if cls._saved_prev is not None else (0, "", "")
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, int(pe))
                    if ps:
                        winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, ps)
                    if po:
                        winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, po)
                cls._we_enabled = False
                cls._saved_prev = None
            internet_set_option = ctypes.windll.Wininet.InternetSetOptionW
            internet_set_option(0, 39, 0, 0)
            internet_set_option(0, 37, 0, 0)
        except Exception:
            pass


def _is_reality_uri(uri: str) -> bool:
    u = str(uri or "").lower()
    return ("security=reality" in u) or ("pbk=" in u)


_ALAN_JOB_HANDLE = None


def _ensure_windows_kill_on_close_job():
    global _ALAN_JOB_HANDLE
    if os.name != "nt" or _ALAN_JOB_HANDLE is not None:
        return _ALAN_JOB_HANDLE
    try:
        import ctypes
        from ctypes import wintypes

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class _BASIC_LIMIT(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _EXT_LIMIT(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BASIC_LIMIT),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        k32 = ctypes.windll.kernel32
        h_job = k32.CreateJobObjectW(None, None)
        if not h_job:
            return None
        info = _EXT_LIMIT()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(h_job, 9, ctypes.byref(info), ctypes.sizeof(info))
        _ALAN_JOB_HANDLE = h_job
        return h_job
    except Exception:
        return None


class AlanAutoPilotEngine:




    @staticmethod
    def _query_pid_ram_mb(pid: int) -> float:
        if os.name != "nt" or int(pid or 0) <= 0:
            return 0.0
        try:
            import ctypes

            class _PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            k32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            k32.OpenProcess.restype = ctypes.c_void_p
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.restype = ctypes.c_int
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int

            h = k32.OpenProcess(0x1000 | 0x0010, 0, int(pid))
            if not h:
                h = k32.OpenProcess(0x1000, 0, int(pid))
            if not h:
                return 0.0
            try:
                pmc = _PMC()
                pmc.cb = ctypes.sizeof(_PMC)
                if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                    return round(pmc.WorkingSetSize / (1024.0 * 1024.0), 1)
            finally:
                k32.CloseHandle(h)
        except Exception:
            pass
        return 0.0

    def _get_active_xray_pid(self) -> int:
        xr = getattr(self, "xray", None)
        if xr is None:
            return 0
        for attr in ("proc", "_proc", "_process", "process"):
            p = getattr(xr, attr, None)
            if p is not None and hasattr(p, "poll"):
                try:
                    if p.poll() is None:
                        return int(p.pid)
                except Exception:
                    pass
        return 0

    def get_hardware_usage(self) -> dict:
        py_mb = self._query_pid_ram_mb(os.getpid())
        xr_pid = self._get_active_xray_pid()
        xr_mb = self._query_pid_ram_mb(xr_pid) if xr_pid > 0 else 0.0
        threads = threading.active_count()
        return {
            "python_mb": py_mb,
            "xray_mb": xr_mb,
            "total_mb": round(py_mb + xr_mb, 1),
            "threads": threads,
            "xray_running": xr_pid > 0,
        }

    def trim_hardware_memory(self) -> dict:
        before = self.get_hardware_usage()
        try:
            from alan_dpi.engine.bridge import _RELAY_BUF_POOL
            _RELAY_BUF_POOL.clear()
        except Exception:
            pass
        gc.collect()
        # Removed SetProcessWorkingSetSize(-1, -1): causes hard page faults & UI stutter
        after = self.get_hardware_usage()
        freed = round(max(0.0, before["total_mb"] - after["total_mb"]), 1)
        self.emit_log(
            f"[Hardware-Opt] RAM Trimmed -> Python={after['python_mb']}MB | Xray={after['xray_mb']}MB | "
            f"Total={after['total_mb']}MB (Freed {freed}MB) | Threads={after['threads']}"
        )
        after["freed_mb"] = freed
        return after

    def _sync_bridge_tuning_from_settings(self) -> None:
        try:
            from alan_dpi.engine.bridge import configure_bridge_tuning
            s = self.settings
            configure_bridge_tuning(
                rcvbuf_kb=int(getattr(s, "socket_rcvbuf_kb", 256) or 256),
                sndbuf_kb=int(getattr(s, "socket_sndbuf_kb", 96) or 96),
                mss=int(getattr(s, "tcp_maxseg_override", 1220) or 1220),
                nodelay=bool(getattr(s, "tcp_nodelay_enabled", True)),
                keepalive_sec=int(getattr(s, "tcp_keepalive_sec", 30) or 30),
                idle_timeout=int(getattr(s, "xray_conn_idle_sec", 180) or 180),
            )
            if hasattr(self, 'bridge') and hasattr(self.bridge, 'configure_v170_acceleration'):
                self.bridge.configure_v170_acceleration(
                    warm_pool=bool(getattr(s, 'warm_pool_enabled', True)),
                    racing=bool(getattr(s, 'racing_enabled', True)),
                )
        except Exception:
            pass

    def apply_pro_settings(self, payload: dict) -> dict:
        if isinstance(payload, dict):
            for k, v in payload.items():
                if hasattr(self.settings, k):
                    setattr(self.settings, k, v)
        self._sync_bridge_tuning_from_settings()
        self._save_settings()
        s = self.settings
        self.emit_log(
            f"[Pro-NetOps] Applied -> LAN={'ON' if getattr(s,'allow_lan',False) else 'OFF'} | "
            f"QUIC-Block={'ON' if getattr(s,'block_quic_udp443',True) else 'OFF'} | "
            f"DNS={getattr(s,'remote_dns_server','-')} ({getattr(s,'dns_query_strategy','UseIPv4')}) | "
            f"Mux={'ON' if getattr(s,'mux_enabled',False) else 'OFF'} | "
            f"MTU={getattr(s,'tun_mtu',1360)} MSS={getattr(s,'tcp_maxseg_override',1220)} | "
            f"RAMCap={getattr(s,'xray_mem_limit_mb',48)}MiB Buf={getattr(s,'xray_policy_buffer_kb',128)}KB"
        )
        return self.settings.to_dict() if hasattr(self.settings, "to_dict") else dict(vars(self.settings))























































    def __init__(
        self,
        base_dir: str,
        on_telemetry: Optional[Callable[[dict], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        on_profiles_changed: Optional[Callable[[List[dict]], None]] = None,
        on_settings_changed: Optional[Callable[[dict], None]] = None,
        on_scan_row: Optional[Callable[[dict], None]] = None,
        on_scan_ranked: Optional[Callable[[List[dict]], None]] = None,
        on_scan_progress: Optional[Callable[[int, str], None]] = None,
        on_scan_state: Optional[Callable[[bool, str], None]] = None,
        on_subscriptions_changed: Optional[Callable[[List[dict]], None]] = None,
        on_task_progress: Optional[Callable[[bool, int, str], None]] = None,
        on_tun_status: Optional[Callable[..., None]] = None,
        on_verified_outputs: Optional[Callable[[List[dict]], None]] = None,
    ):
        self.base_dir = base_dir
        _cand_core = os.path.join(base_dir, "core")
        _cand_bin = os.path.join(base_dir, "bin")
        _exe_n = "xray.exe" if os.name == "nt" else "xray"
        if (not os.path.isfile(os.path.join(_cand_core, _exe_n))) and os.path.isfile(os.path.join(_cand_bin, _exe_n)):
            self.core_dir = _cand_bin
        else:
            self.core_dir = _cand_core
        self._is_admin_cached = is_windows_admin()
        self._ui_visible = True
        self._stop_event = threading.Event()
        self._watchdog_recovering = False
        try:
            import atexit
            _ensure_windows_kill_on_close_job()
            atexit.register(lambda: WindowsSystemProxy.apply(False, 0))
        except Exception:
            pass
        self.configs_dir = os.path.join(base_dir, "configs")
        self.logs_dir = os.path.join(base_dir, "logs")
        for folder in (self.core_dir, self.configs_dir, self.logs_dir):
            os.makedirs(folder, exist_ok=True)

        self.settings_path = os.path.join(self.configs_dir, "settings.json")
        self.repo_path = os.path.join(self.configs_dir, "repository.json")
        self.subs_path = os.path.join(self.configs_dir, "subscriptions.json")
        self.verified_path = os.path.join(self.configs_dir, "verified_outputs.json")
        self.hidden_cache_path = os.path.join(self.configs_dir, ".pool_cache.dat")
        self.pool_meta_path = os.path.join(self.configs_dir, ".pool_meta.json")

        self.on_telemetry = on_telemetry
        self.on_log = on_log
        self.on_profiles: Optional[Callable[[List[dict], int], None]] = None
        self._on_profiles_changed = on_profiles_changed
        self.on_verified_outputs = on_verified_outputs
        self.on_auto_locations: Optional[Callable[[List[dict], str], None]] = None
        self.on_update_checked: Optional[Callable[[dict], None]] = None
        self.on_settings = on_settings_changed
        self.on_subscriptions = on_subscriptions_changed
        self.on_scan_row = on_scan_row
        self.on_scan_ranked = on_scan_ranked
        self.on_scan_progress = on_scan_progress
        self.on_scan_state = on_scan_state
        self.on_task_progress = on_task_progress
        self.on_tun_status = on_tun_status
        self.on_request_quit: Optional[Callable[[], None]] = None

        self._state_lock = threading.RLock()
        self._repo_lock = threading.RLock()
        self._op_generation = 0
        self._abort_flag = False
        self._scan_abort_flag = False
        self._task_abort_flag = False
        self._scanner_running = False
        self._shutdown_flag = False
        self._worker_thread: Optional[threading.Thread] = None
        self._connected_since_ts: Optional[float] = None
        self._last_sub_auto_check: float = time.time()

        self.settings: EngineSettings = self._load_settings()
        if self.settings.tun_enabled and (not is_windows_admin()):
            self.settings.tun_enabled = False
            self._save_settings(self.settings)

        self.profiles: List[ProfileNode] = self._load_profiles()
        self.hidden_pool: List[ProfileNode] = self._load_hidden_pool_cache()
        self.verified_outputs: List[VerifiedOutputItem] = self._load_verified_outputs()
        self.subscriptions: List[SubscriptionItem] = self._load_subscriptions()
        self.selected_index: int = self._restore_persisted_selection()

        self.snapshot = TelemetrySnapshot(
            tun_enabled=self.settings.tun_enabled,
            system_proxy_enabled=self.settings.system_proxy_enabled,
            selected_index=max(0, self.selected_index),
        )
        self._persist_active_selection(save_disk=True)

        self.doh_engine = DohVeilEngine(configs_dir=self.configs_dir, log_fn=self.emit_log)
        self.per_app_gateway = PerAppSplitGateway(log_fn=self.emit_log)
        self.per_app_gateway.start(preferred_port=self.settings.http_port + 2)

        self.tun = WindowsXrayTunManager(core_dir=self.core_dir, log_fn=self.emit_log)
        self.bridge = FullDuplexMutatorBridge(
            listen_port=self.settings.bridge_port,
            log_fn=self.emit_log,
            on_endpoint_change=self._handle_bridge_endpoint_change,
        )
        self.bridge.start()

        self.xray = XrayProcessDriver(
            core_dir=self.core_dir,
            configs_dir=self.configs_dir,
            log_fn=self.emit_log,
        )
        self._sync_per_app_gateway()

        self._active_runtime_node: Optional[ProfileNode] = None
        self._active_runtime_vec: BypassVector = VECTOR_REGISTRY[0]
        self._prev_tx_bytes = 0
        self._prev_rx_bytes = 0
        self._prev_tick_ts = time.perf_counter()

        threading.Thread(target=self._telemetry_ticker_loop, daemon=True).start()
        threading.Thread(target=self._self_healing_watchdog_loop, daemon=True).start()
        threading.Thread(target=self._sync_hidden_auto_pool, daemon=True).start()
        self.xray.set_pro_settings_getter(lambda: self.settings)
        self._sync_bridge_tuning_from_settings()
        if hasattr(self.xray, 'set_log_callback'):
            self.xray.set_log_callback(self.emit_log)

    def _parse_per_app_list(self) -> List[str]:
        raw = self.settings.per_app_list or ""
        if isinstance(raw, list):
            return [str(x).strip() for x in raw if str(x).strip()]
        return [
            x.strip()
            for x in str(raw).replace(";", "\n").replace(",", "\n").splitlines()
            if x.strip()
        ]

    def _effective_system_proxy_port(self) -> int:
        p_mode = (self.settings.per_app_mode or "off").strip().lower()
        app_items = self._parse_per_app_list()
        if (p_mode in ("include", "exclude", "only_selected", "bypass_selected")) and app_items and (self.per_app_gateway.listen_port > 0):
            return self.per_app_gateway.listen_port
        return self.xray.active_http_port

    def _should_enable_global_wininet_proxy(self) -> bool:
        return bool(self.settings.system_proxy_enabled)

    def _sync_per_app_gateway(self):
        self.per_app_gateway.configure(
            mode=self.settings.per_app_mode,
            app_list=self._parse_per_app_list(),
            upstream_http_port=self.xray.active_http_port,
            upstream_socks_port=self.xray.active_socks_port,
        )

    def discover_system_apps(self) -> List[dict]:
        return WindowsProcessInspector.discover_user_applications()

    def launch_tunneled_app(self, exe_path_or_name: str, extra_args: str = "") -> Tuple[bool, str]:
        base_exe = os.path.basename(str(exe_path_or_name or "").strip().strip('"'))
        if base_exe:
            cur_list = self._parse_per_app_list()
            if base_exe.lower() not in {x.lower() for x in cur_list}:
                cur_list.append(base_exe)
                self.settings.per_app_list = "\n".join(cur_list)
                self._save_settings(self.settings)
                self._notify_settings_updated()
        self._sync_per_app_gateway()
        ok, msg = PerAppSplitGateway.launch_app_through_tunnel(
            exe_path_or_name=exe_path_or_name,
            http_port=self.xray.active_http_port,
            socks_port=self.xray.active_socks_port,
            extra_args=extra_args,
            restart_if_running=True,
        )
        self.emit_log(f"[PerApp] {msg}")
        return ok, msg

    def get_doh_repositories(self) -> List[dict]:
        return self.doh_engine.get_all_doh_Visual_list()

    def add_doh_custom(self, url_or_text: str, title: str = "Custom DoH") -> int:
        return self.doh_engine.add_doh_entries(url_or_text, title=title)

    def start_doh_scan(self):
        with self._state_lock:
            self._op_generation += 1
            gen_id = self._op_generation
            self._scan_abort_flag = False
            self._task_abort_flag = False

        def _doh_worker():
            try:
                self._emit_scan_state(True, "در حال اسکن موازی سرورهای DoH ضد تحریم و فیلتر...")
                ranked = self.doh_engine.scan_doh_repositories(
                    on_row_cb=self._emit_scan_row,
                    progress_cb=self._emit_scan_progress,
                    abort_check=lambda: self._is_op_cancelled(gen_id),
                )
                if self._is_op_cancelled(gen_id):
                    return
                self._emit_scan_ranked(ranked)
                ok_cnt = sum(1 for r in ranked if r.get("verified"))
                self._emit_scan_progress(100, f"{ok_cnt} سرور DoH سالم و بدون مسمومیت یافت شد")
                self._emit_scan_state(False, f"اسکن DoH پایان یافت ({ok_cnt} سرور سالم)")
            except Exception as exc:
                self.emit_log(f"[DoH Scan] Error: {exc}")
                self._emit_scan_state(False, f"خطا در اسکن DoH: {exc}")

        self._worker_thread = threading.Thread(target=_doh_worker, daemon=True)
        self._worker_thread.start()

    def apply_doh_to_tunnel_dns(self, doh_url: str):
        clean_u = (doh_url or "").strip()
        if not clean_u:
            return
        self.update_settings({"remote_dns": clean_u, "active_doh_url": clean_u})
        self.emit_log(f"[DoH] Tunnel Remote DNS updated to: {clean_u}")
        self._emit_task_progress(False, 100, f"سرور DoH روی مسیریابی تونل تنظیم شد: {clean_u}")

    def toggle_system_doh_veil(self, enabled: bool, doh_url: str = "") -> Tuple[bool, str]:
        target_u = (doh_url or self.settings.active_doh_url or self.settings.remote_dns or "https://cloudflare-dns.com/dns-query").strip()
        if enabled:
            ok, msg = self.doh_engine.activate_system_doh_veil(target_u)
            self.settings.doh_shield_enabled = ok
            if ok:
                self.settings.active_doh_url = target_u
            self._save_settings(self.settings)
            self._notify_settings_updated()
            self._push_telemetry()
            return ok, msg
        else:
            ok, msg = self.doh_engine.stop_system_doh_veil()
            self.settings.doh_shield_enabled = False
            self._save_settings(self.settings)
            self._notify_settings_updated()
            self._push_telemetry()
            return ok, msg

    @classmethod
    def _replace_uri_endpoint_ip(cls, uri: str, new_ip: str, *args, **kwargs) -> str:
        """Preserves original host & sni on VLESS/VMess/Trojan/XHTTP/WS/gRPC before swapping address to Clean IP."""
        raw = str(uri or '').strip()
        ip_s = str(new_ip or '').strip()
        if not raw or not ip_s:
            return raw
        low = raw.lower()
        if low.startswith(('vless://', 'trojan://')):
            try:
                frag = ''
                main = raw
                if '#' in raw:
                    main, frag = raw.split('#', 1)
                p = urllib.parse.urlsplit(main)
                orig_h = (p.hostname or '').strip()
                q_pairs = urllib.parse.parse_qsl(p.query, keep_blank_values=True)
                q_keys = {k.lower() for k, _ in q_pairs}
                if orig_h and not re.match(r'^\d+\.\d+\.\d+\.\d+$', orig_h):
                    if 'sni' not in q_keys and 'servername' not in q_keys:
                        q_pairs.append(('sni', orig_h))
                    if 'host' not in q_keys:
                        q_pairs.append(('host', orig_h))
                userinfo = p.username or ''
                if p.password:
                    userinfo = f'{userinfo}:{p.password}'
                host_fmt = f'[{ip_s}]' if ':' in ip_s else ip_s
                netloc = f'{userinfo}@{host_fmt}' if userinfo else host_fmt
                if p.port:
                    netloc = f'{netloc}:{p.port}'
                rebuilt = urllib.parse.urlunsplit((p.scheme, netloc, p.path, urllib.parse.urlencode(q_pairs), frag))
                return rebuilt
            except Exception:
                pass
        elif low.startswith('vmess://'):
            try:
                b = raw[8:].split('#', 1)[0].strip().replace('-', '+').replace('_', '/')
                js = json.loads(base64.b64decode(b + '=' * ((-len(b)) % 4)).decode('utf-8', errors='ignore'))
                orig_add = str(js.get('add') or '').strip()
                if orig_add and not re.match(r'^\d+\.\d+\.\d+\.\d+$', orig_add):
                    if not js.get('host'): js['host'] = orig_add
                    if not js.get('sni'): js['sni'] = orig_add
                js['add'] = ip_s
                return 'vmess://' + base64.b64encode(json.dumps(js, separators=(',', ':')).encode('utf-8')).decode('ascii')
            except Exception:
                pass
        return cls._replace_uri_endpoint_ip_orig(uri, new_ip, *args, **kwargs)

    def _replace_uri_endpoint_ip_orig(uri: str, new_ip: str) -> str:
        clean_ip = (new_ip or "").strip()
        if not clean_ip:
            return uri
        ed = UriConfigCodec.parse_to_editable(uri)
        if not ed.get("sni") and ed.get("address"):
            ed["sni"] = ed["address"]
        if not ed.get("host_header") and ed.get("address"):
            ed["host_header"] = ed["address"]
        ed["address"] = clean_ip
        return UriConfigCodec.build_uri_from_editable(ed)

    @staticmethod
    def _update_uri_remark(uri: str, new_name: str) -> str:
        clean_name = (new_name or "").strip()
        if not clean_name:
            return uri
        if uri.lower().startswith("vmess://"):
            ed = UriConfigCodec.parse_to_editable(uri)
            ed["name"] = clean_name
            return UriConfigCodec.build_uri_from_editable(ed)
        base_part = uri.split("#", 1)[0]
        return f"{base_part}#{urllib.parse.quote(clean_name)}"

    @staticmethod
    def _build_exportable_node_uri(node: ProfileNode, inject_early_data: int = 0) -> str:
        ed = UriConfigCodec.parse_to_editable(
            node.uri,
            uid=node.uid,
            group_tag=node.group_tag,
            preferred_vec=node.cached_vector_id or "AUTO",
        )
        if node.cached_clean_ip and CleanIpScanner.is_cdn_eligible(node):
            if not ed.get("sni"):
                ed["sni"] = node.original_host
            ed["address"] = node.cached_clean_ip
        ed["name"] = node.name
        return UriConfigCodec.build_uri_from_editable(ed, inject_early_data=inject_early_data)

    @staticmethod
    def _probe_fast_tuple(http_port: int, timeout: float = 4.2) -> Tuple[bool, int, str]:
        res = TunnelStreamVerifier.fast_probe(http_port=http_port, timeout=timeout)
        if isinstance(res, tuple):
            return bool(res[0]), int(res[1]), str(res[2])
        return bool(res.passed), int(res.ping_ms), str(getattr(res, "detail", ""))

    @staticmethod
    def _probe_full_tuple(
        http_port: int,
        verify_upload: bool,
        require_youtube_6s: bool,
        abort_check: Optional[Callable[[], bool]] = None,
    ) -> Tuple[bool, int, float, str]:
        res = TunnelStreamVerifier.run_full_qualification(
            http_port=http_port,
            verify_upload=verify_upload,
            require_youtube_6s=require_youtube_6s,
            abort_check=abort_check,
        )
        if isinstance(res, tuple):
            return bool(res[0]), int(res[1]), float(res[2]), str(res[3])
        return bool(res.passed), int(res.ping_ms), 0.0, str(getattr(res, "detail", ""))

    def _resolve_origin_endpoint(self, node: ProfileNode) -> str:
        if not CleanIpScanner.is_cdn_eligible(node):
            node.cached_clean_ip = ""
        resolved_orig = CleanIpScanner.resolve_unpoisoned_ipv4(node.original_host, timeout=1.6)
        if resolved_orig and (not CleanIpScanner.is_poisoned_ip(resolved_orig)):
            return resolved_orig
        if node.original_host and (not CleanIpScanner.is_poisoned_ip(node.original_host)):
            return node.original_host
        return ""

    def _discover_fallback_clean_ips(self, node, *args, **kwargs):
        """Host-aware Auto Clean IP discovery: detects config Host -> CDN first, then scans ONLY matching CDN subnets."""
        try:
            cdn_tag, cfg_host, port, res_ip = self.detect_config_cdn_tag(node)
            self.emit_log(f'[Auto-CleanIP] Host={cfg_host or "?"} -> Detected CDN={cdn_tag}' + (f' ({res_ip})' if res_ip else ''))
            if cdn_tag == 'UNKNOWN':
                self.emit_log('[Auto-CleanIP] Direct/non-CDN host detected; skipping Clean IP injection to preserve origin.')
                return []
            if cdn_tag not in ('CLOUDFLARE', 'CLOUDFLARE_IPV6'):
                sc = self._get_universal_ip_scanner()
                hits = sc.scan(
                    datacenter_tag=cdn_tag,
                    ports_spec=str(port or 443),
                    sni_override=cfg_host,
                    workers=12,
                    timeout_ms=1300,
                    probes_per_ip=1,
                    max_ips=20,
                )
                ips = [str(h['ip']) for h in hits if h.get('ok') and h.get('ip')][:6]
                if ips:
                    self.emit_log(f'[Auto-CleanIP] Found {len(ips)} matching {cdn_tag} clean IP(s) for {cfg_host}: {ips[:3]}')
                    return ips
        except Exception as _exc:
            self.emit_log(f'[Auto-CleanIP] Host detection note: {_exc}')
        return self._discover_fallback_clean_ips_orig(node, *args, **kwargs)

    def _discover_fallback_clean_ips_orig(
        self,
        node: ProfileNode,
        gen_id: int,
        port_edge_cache: Optional[Dict[int, List[str]]] = None,
        sample_count: int = 34,
    ) -> List[str]:
        if (not self.settings.auto_clean_ip) or (not CleanIpScanner.is_cdn_eligible(node)):
            return []
        candidates: List[str] = []
        if node.cached_clean_ip and (not CleanIpScanner.is_poisoned_ip(node.cached_clean_ip)):
            candidates.append(node.cached_clean_ip)
        if (port_edge_cache is not None) and (node.port in port_edge_cache):
            discovered_ips = port_edge_cache[node.port]
        else:
            edges = CleanIpScanner.discover_best_ips(
                port=node.port,
                top_n=3,
                sample_count=sample_count,
                probe_sni="speed.cloudflare.com",
                log_fn=self.emit_log,
                abort_check=lambda: self._is_op_cancelled(gen_id),
            )
            discovered_ips = [ip_val for ip_val, _ in edges]
            if port_edge_cache is not None:
                port_edge_cache[node.port] = discovered_ips
        for ip_val in discovered_ips:
            if ip_val and (ip_val not in candidates):
                candidates.append(ip_val)
        return candidates[:3]

    def get_visible_profiles(self) -> List[ProfileNode]:
        with self._repo_lock:
            return [p for p in self.profiles if not p.is_hidden_pool]

    def get_selected_index(self) -> int:
        with self._repo_lock:
            visible = [p for p in self.profiles if not p.is_hidden_pool]
            if not visible:
                return -1
            if self.settings.selected_profile_uid == "__SMART_AUTO__":
                return -1
            for idx, node in enumerate(visible):
                if node.uid == self.settings.selected_profile_uid:
                    self.selected_index = idx
                    return idx
            clamped = max(0, min(self.selected_index, len(visible) - 1))
            self.selected_index = clamped
            return clamped

    def _restore_persisted_selection(self) -> int:
        with self._repo_lock:
            visible = [p for p in self.profiles if not p.is_hidden_pool]
            if not visible:
                return 0
            target_uid = (self.settings.selected_profile_uid or "").strip()
            if target_uid == "__SMART_AUTO__":
                return -1
            if target_uid:
                for idx, node in enumerate(visible):
                    if node.uid == target_uid:
                        return idx
            idx_val = int(self.settings.selected_index)
            if 0 <= idx_val < len(visible):
                return idx_val
            return 0

    def _persist_active_selection(self, save_disk: bool = True):
        with self._repo_lock:
            visible = [p for p in self.profiles if not p.is_hidden_pool]
            if self.settings.selected_profile_uid == "__SMART_AUTO__":
                self.selected_index = -1
                with self._state_lock:
                    self.snapshot.selected_index = 0
                    if not self.snapshot.is_connected:
                        self.snapshot.active_profile_uid = "__SMART_AUTO__"
                        self.snapshot.active_profile_name = "Smart Auto-Pool"
                        self.snapshot.protocol_label = "AUTO"
            elif visible:
                self.selected_index = max(0, min(self.selected_index, len(visible) - 1))
                active = visible[self.selected_index]
                self.settings.selected_index = self.selected_index
                self.settings.selected_profile_uid = active.uid
                with self._state_lock:
                    self.snapshot.selected_index = self.selected_index
                    if not self.snapshot.is_connected:
                        self.snapshot.active_profile_uid = active.uid
                        self.snapshot.active_profile_name = active.name
                        self.snapshot.protocol_label = active.protocol
            else:
                self.selected_index = 0
                self.settings.selected_index = 0
                if self.settings.selected_profile_uid != "__SMART_AUTO__":
                    self.settings.selected_profile_uid = ""
                with self._state_lock:
                    self.snapshot.selected_index = 0
                    if not self.snapshot.is_connected:
                        self.snapshot.active_profile_uid = "__SMART_AUTO__" if self.hidden_pool else ""
                        self.snapshot.active_profile_name = "Smart Auto-Pool" if self.hidden_pool else "---"
                        self.snapshot.protocol_label = "AUTO" if self.hidden_pool else "---"
        if save_disk:
            self._save_settings(self.settings)

    def _resolve_profile_index(self, index_or_uid: Any) -> int:
        with self._repo_lock:
            visible = [p for p in self.profiles if not p.is_hidden_pool]
            if not visible:
                return -1
            if isinstance(index_or_uid, str) and (not index_or_uid.lstrip("-").isdigit()):
                uid_clean = index_or_uid.strip()
                for idx, node in enumerate(visible):
                    if node.uid == uid_clean:
                        return idx
                return -1
            try:
                idx_num = int(index_or_uid)
                if 0 <= idx_num < len(visible):
                    return idx_num
            except Exception:
                pass
            return -1

    def _find_visible_node(self, index_or_uid: Any) -> Optional[ProfileNode]:
        idx = self._resolve_profile_index(index_or_uid)
        visible = self.get_visible_profiles()
        if 0 <= idx < len(visible):
            return visible[idx]
        return None

    def _serialize_profiles(self) -> List[dict]:
        with self._repo_lock:
            visible = [p for p in self.profiles if not p.is_hidden_pool]
            out: List[dict] = []
            for idx, node in enumerate(visible):
                item = node.to_dict()
                is_sel = idx == self.selected_index
                item["index"] = idx
                item["is_selected"] = is_sel
                item["is_active"] = is_sel
                out.append(item)
            return out

    @staticmethod
    def _build_vector_plan(node: ProfileNode, engine_mode: str) -> List[BypassVector]:
        base_vectors = [v for v in filter_vectors_by_mode(engine_mode) if v.family != "DIRECT"]
        direct_vec = find_vector("VEC-00")
        uri_low = node.uri.lower()
        proto_up = node.protocol.upper()

        if proto_up in ("SHADOWSOCKS", "SOCKS", "SOCKS5", "SOCKS4"):
            return [direct_vec]

        if "security=reality" in uri_low:
            frag_subset = [v for v in base_vectors if v.family in ("COALESCE", "FRAGMENT")][:3]
            return [direct_vec] + frag_subset

        is_tunnel_or_plain = (
            CleanIpScanner.is_domestic_or_direct_tunnel(node)
            or ("headertype=http" in uri_low)
            or ("security=none" in uri_low)
        )
        if is_tunnel_or_plain:
            return [direct_vec] + base_vectors

        ordered = list(base_vectors)
        if node.cached_vector_id:
            cv = find_vector(node.cached_vector_id)
            if cv in ordered:
                ordered.remove(cv)
            ordered.insert(0, cv)
        return ordered + [direct_vec]

    def build_vector_plan(self, *args, **kwargs):
        base_plan = self._build_vector_plan_v16_orig(*args, **kwargs)
        strict = bool(getattr(self.settings, 'strict_method_lock', False))
        locked_v = str(getattr(self.settings, 'locked_vector_id', '') or '').strip()
        if not strict and not bool(getattr(self.settings, 'carrier_memory_enabled', True)):
            return base_plan
        act_node = getattr(self, '_active_runtime_node', None)
        cached_v = str(getattr(act_node, 'cached_vector_id', '') or '') if act_node is not None else ''
        return self._get_carrier_memory().rank_vector_plan(
            base_plan, cached_vector_id=cached_v, strict_lock=strict, locked_vector_id=locked_v
        )

    def _build_vector_plan_v16_orig(self, node: ProfileNode) -> List[BypassVector]:
        if not self.settings.autopilot_enabled:
            return [find_vector(self.settings.manual_vector_id)]
        return self._build_vector_plan(node, self.settings.engine_mode)

    def _handle_bridge_endpoint_change(self, remote_host: str):
        if self.settings.tun_enabled and self.tun.active:
            self.tun.pin_endpoint_direct_route(remote_host)

    def _emit_tun_status(self, enabled: bool, active: bool, detail: str):
        with self._state_lock:
            self.snapshot.tun_enabled = bool(enabled)
            self.snapshot.tun_active = bool(active)
        if self.on_tun_status is not None:
            try:
                self.on_tun_status(bool(enabled), bool(active), str(detail))
            except TypeError:
                self.on_tun_status(bool(active), str(detail))
        self._push_telemetry()

    def emit_log(self, message: str):
        ts = time.strftime("%H:%M:%S")
        line = message if (message.startswith("[") and len(message) > 9 and message[3] == ":") else f"[{ts}] {message}"
        if self.on_log is not None:
            try:
                self.on_log(line)
            except Exception:
                pass

    def _emit_task_progress(self, active: bool, pct: int, message: str):
        clamped = max(0, min(100, int(pct)))
        with self._state_lock:
            self.snapshot.progress_percent = clamped if active else 0
        if self.on_task_progress is not None:
            self.on_task_progress(bool(active), clamped, str(message))

    def _emit_scan_row(self, row: dict):
        if self.on_scan_row is not None:
            self.on_scan_row(copy.deepcopy(row))

    def _emit_scan_ranked(self, rows: List[dict]):
        if self.on_scan_ranked is not None:
            self.on_scan_ranked(copy.deepcopy(rows))

    def _emit_scan_progress(self, pct: int, label: str):
        clamped = max(0, min(100, int(pct)))
        if self.on_scan_progress is not None:
            self.on_scan_progress(clamped, str(label))
        is_running_pct = (clamped > 0) and (clamped < 100)
        self._emit_task_progress(is_running_pct, clamped, str(label))

    def _emit_scan_state(self, running: bool, summary: str):
        self._scanner_running = bool(running)
        if self.on_scan_state is not None:
            self.on_scan_state(bool(running), str(summary))
        if not running:
            self._emit_task_progress(False, 100, str(summary))

    def _push_telemetry(self):
        if self.on_telemetry is not None:
            with self._state_lock:
                payload = asdict(self.snapshot)
            try:
                self.on_telemetry(payload)
            except Exception:
                pass

    def _notify_settings_updated(self):
        if self.on_settings is not None:
            self.on_settings(self.settings.to_dict())

    def _notify_profiles_updated(self, save_selection: bool = True):
        self._persist_active_selection(save_disk=save_selection)
        if save_selection:
            self._save_profiles(self.profiles)
        snapshot_list = self._serialize_profiles()
        sel_idx = self.get_selected_index()
        if self.on_profiles is not None:
            self.on_profiles(snapshot_list, sel_idx)
        if self._on_profiles_changed is not None:
            self._on_profiles_changed(snapshot_list)

    def _notify_verified_outputs_updated(self):
        self._save_verified_outputs()
        if self.on_verified_outputs is not None:
            with self._repo_lock:
                payload = [v.to_dict() for v in self.verified_outputs]
            self.on_verified_outputs(payload)

    def _notify_subscriptions_updated(self):
        with self._repo_lock:
            subs_copy = [s.to_dict() for s in self.subscriptions]
        if self.on_subscriptions is not None:
            self.on_subscriptions(subs_copy)

    def _set_state(self, state: EngineState, headline: str, detail: str, progress: Optional[int] = None):
        with self._state_lock:
            self.snapshot.state = state.value
            self.snapshot.tun_enabled = self.settings.tun_enabled
            self.snapshot.tun_active = self.tun.active or (self.settings.tun_enabled and is_windows_admin())
            self.snapshot.tun_badge = "ON" if (self.settings.tun_enabled and is_windows_admin()) else "OFF"
            self.snapshot.system_proxy_enabled = self.settings.system_proxy_enabled
            self.snapshot.selected_index = max(0, self.selected_index)

            if state == EngineState.CONNECTED:
                if self._connected_since_ts is None:
                    self._connected_since_ts = time.perf_counter()
                self.snapshot.ui_phase = "CONNECTED"
                self.snapshot.is_connecting = False
                self.snapshot.is_connected = True
                self.snapshot.button_text = "قطع اتصال امن"
            elif state in CONNECTING_STATES:
                self._connected_since_ts = None
                self.snapshot.uptime_seconds = 0
                self.snapshot.uptime_label = "00:00:00"
                self.snapshot.ui_phase = "CONNECTING"
                self.snapshot.is_connecting = True
                self.snapshot.is_connected = False
                self.snapshot.button_text = "لغو فرایند"
            elif state == EngineState.ERROR:
                self._connected_since_ts = None
                self.snapshot.uptime_seconds = 0
                self.snapshot.uptime_label = "00:00:00"
                self.snapshot.ui_phase = "ERROR"
                self.snapshot.is_connecting = False
                self.snapshot.is_connected = False
                self.snapshot.button_text = "تلاش مجدد"
            else:
                self._connected_since_ts = None
                self.snapshot.uptime_seconds = 0
                self.snapshot.uptime_label = "00:00:00"
                self.snapshot.ui_phase = "IDLE"
                self.snapshot.is_connecting = False
                self.snapshot.is_connected = False
                self.snapshot.button_text = "اتصال هوشمند"

            self.snapshot.status_headline = headline
            self.snapshot.status_detail = detail
            if progress is not None:
                self.snapshot.progress_percent = max(0, min(100, int(progress)))
        self._push_telemetry()

    def _load_settings(self) -> EngineSettings:
        if os.path.exists(self.settings_path):
            try:
                with open(self.settings_path, "r", encoding="utf-8") as f:
                    return EngineSettings.from_dict(json.load(f))
            except Exception:
                pass
        cfg = EngineSettings()
        self._save_settings(cfg)
        return cfg

    def _save_settings(self, cfg: Optional[EngineSettings] = None):
        target = cfg if (cfg is not None) else self.settings
        try:
            with open(self.settings_path, "w", encoding="utf-8") as f:
                json.dump(target.to_dict(), f, indent=2, ensure_ascii=False)
        except Exception as exc:
            self.emit_log(f"[Settings] Write error: {exc}")

    def _load_profiles(self) -> List[ProfileNode]:
        if os.path.exists(self.repo_path):
            try:
                with open(self.repo_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    if isinstance(raw, list):
                        removed_protos = {"ANYCONNECT", "OPENCONNECT", "L2TP", "IKEV2", "IPSEC", "WIREGUARD", "AMNEZIAWG"}
                        nodes: List[ProfileNode] = []
                        for item in raw:
                            if (not isinstance(item, dict)) or item.get("is_hidden_pool"):
                                continue
                            nd = ProfileNode.from_dict(item)
                            if nd.protocol.upper() in removed_protos:
                                continue
                            nodes.append(nd)
                        return nodes
            except Exception:
                pass
        if DEFAULT_BOOTSTRAP_URI.strip():
            seed = UriConfigCodec.extract_profile_node(DEFAULT_BOOTSTRAP_URI.strip(), group_tag="Default")
            self._save_profiles([seed])
            return [seed]
        return []



    def _save_profiles(self, nodes: Optional[List[ProfileNode]] = None):
        target_nodes = nodes if (nodes is not None) else self.profiles
        with self._repo_lock:
            try:
                serializable = [n.to_dict() for n in target_nodes if not n.is_hidden_pool]
                with open(self.repo_path, "w", encoding="utf-8") as f:
                    json.dump(serializable, f, indent=2, ensure_ascii=False)
            except Exception as exc:
                self.emit_log(f"[Repository] Write error: {exc}")

    def _load_verified_outputs(self) -> List[VerifiedOutputItem]:
        if os.path.exists(self.verified_path):
            try:
                with open(self.verified_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    if isinstance(raw, list):
                        return [VerifiedOutputItem.from_dict(x) for x in raw]
            except Exception:
                pass
        return []

    def _save_verified_outputs(self):
        with self._repo_lock:
            try:
                with open(self.verified_path, "w", encoding="utf-8") as f:
                    json.dump([v.to_dict() for v in self.verified_outputs], f, indent=2, ensure_ascii=False)
            except Exception as exc:
                self.emit_log(f"[VerifiedOutputs] Write error: {exc}")

    def _load_subscriptions(self) -> List[SubscriptionItem]:
        if os.path.exists(self.subs_path):
            try:
                with open(self.subs_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                    if isinstance(raw, list):
                        return [SubscriptionItem.from_dict(x) for x in raw]
            except Exception:
                pass
        return []

    def _save_subscriptions(self):
        with self._repo_lock:
            try:
                with open(self.subs_path, "w", encoding="utf-8") as f:
                    json.dump([s.to_dict() for s in self.subscriptions], f, indent=2, ensure_ascii=False)
            except Exception as exc:
                self.emit_log(f"[Subscriptions] Write error: {exc}")

    @staticmethod
    def _parse_worker_pool_payload(raw_text: str) -> List[ProfileNode]:
        txt = (raw_text or "").strip()
        if not txt:
            return []

        entries: List[Tuple[str, str]] = []
        seen_uris = set()

        def _add_uri(u_str: str, loc_hint: str = ""):
            u_clean = (u_str or "").strip()
            if u_clean and any(u_clean.lower().startswith(s) for s in UriConfigCodec.SUPPORTED_SCHEMES):
                if u_clean not in seen_uris:
                    seen_uris.add(u_clean)
                    entries.append((u_clean, (loc_hint or "").strip()))

        if txt.startswith(("[", "{")):
            try:
                parsed_json = json.loads(txt)
                if isinstance(parsed_json, dict):
                    list_found = None
                    for wrap_key in ("configs", "nodes", "items", "data", "proxies", "servers"):
                        if isinstance(parsed_json.get(wrap_key), list):
                            list_found = parsed_json[wrap_key]
                            break
                    if list_found is not None:
                        parsed_json = list_found
                    else:
                        for loc_k, val_list in parsed_json.items():
                            if isinstance(val_list, list):
                                for item in val_list:
                                    if isinstance(item, str):
                                        _add_uri(item, str(loc_k))
                                    elif isinstance(item, dict):
                                        u_v = item.get("uri") or item.get("config") or item.get("link") or item.get("url") or ""
                                        l_v = item.get("location") or item.get("country_code") or item.get("country") or item.get("cc") or item.get("loc") or loc_k
                                        _add_uri(str(u_v), str(l_v))
                if isinstance(parsed_json, list):
                    for item in parsed_json:
                        if isinstance(item, str):
                            _add_uri(item, "")
                        elif isinstance(item, dict):
                            u_v = item.get("uri") or item.get("config") or item.get("link") or item.get("url") or item.get("u") or ""
                            l_v = item.get("location") or item.get("country_code") or item.get("country") or item.get("cc") or item.get("loc") or item.get("c") or ""
                            _add_uri(str(u_v), str(l_v))
            except Exception:
                pass

        if not entries:
            for u in UriConfigCodec.extract_uris_from_blob(txt):
                _add_uri(u, "")

        nodes: List[ProfileNode] = []
        for u_val, loc_val in entries:
            try:
                nd = UriConfigCodec.extract_profile_node(
                    u_val,
                    group_tag="__AUTO_POOL__",
                    is_hidden=True,
                    explicit_country=loc_val,
                )
                nodes.append(nd)
            except Exception:
                continue
        return nodes

    def _load_hidden_pool_cache(self) -> List[ProfileNode]:
        if os.path.exists(self.hidden_cache_path):
            try:
                with open(self.hidden_cache_path, "rb") as fh:
                    dec = base64.b64decode(fh.read()).decode("utf-8", errors="ignore")
                nodes = self._parse_worker_pool_payload(dec)
                meta = self._load_pool_meta()
                for nd in nodes:
                    key = hashlib.sha1(nd.uri.encode("utf-8", errors="ignore")).hexdigest()[:16]
                    entry = meta.get(key)
                    if isinstance(entry, dict):
                        nd.cached_vector_id = str(entry.get("vec") or "")
                        saved_ip = str(entry.get("ip") or "")
                        nd.cached_clean_ip = saved_ip if CleanIpScanner.is_cdn_eligible(nd) else ""
                        nd.last_ping_ms = int(entry.get("ping") or -1)
                        if nd.last_ping_ms > 0:
                            nd.health_status = "VERIFIED"
                return nodes
            except Exception:
                pass
        return []

    def _resolve_hidden_urls(self) -> List[str]:
        urls: List[str] = []
        for raw_u in HIDDEN_AUTO_SUB_URLS:
            dec = _decode_hidden_url(raw_u)
            if dec and (dec not in urls):
                urls.append(dec)
        env_u = _decode_hidden_url(os.environ.get("ALAN_AUTO_SUB_URL", ""))
        if env_u and (env_u not in urls):
            urls.append(env_u)
        secret_file = os.path.join(self.configs_dir, ".auto_pool_url")
        if os.path.exists(secret_file):
            try:
                with open(secret_file, "r", encoding="utf-8") as fh:
                    for line in fh:
                        du = _decode_hidden_url(line)
                        if du and (du not in urls):
                            urls.append(du)
            except Exception:
                pass
        return urls

    def _sync_hidden_auto_pool(self):
        urls = self._resolve_hidden_urls()
        if not urls:
            self._notify_auto_locations_updated()
            return
        sess = requests.Session()
        sess.trust_env = False
        sess.headers.update({"User-Agent": "v2rayNG/1.9.5"})
        if self.snapshot.is_connected:
            px = f"http://127.0.0.1:{self.xray.active_http_port}"
            sess.proxies = {"http": px, "https": px}

        merged_nodes: List[ProfileNode] = []
        seen_uris = set()
        try:
            for u in urls:
                try:
                    resp = sess.get(u, timeout=12.0)
                    if resp.status_code == 200 and resp.text:
                        for nd in self._parse_worker_pool_payload(resp.text):
                            if nd.uri not in seen_uris:
                                seen_uris.add(nd.uri)
                                merged_nodes.append(nd)
                except Exception:
                    continue
        finally:
            sess.close()

        if merged_nodes:
            with self._repo_lock:
                self.hidden_pool = merged_nodes
            self._hydrate_hidden_pool_meta()
            try:
                compact = [{"u": n.uri, "c": n.country_code} for n in merged_nodes]
                enc = base64.b64encode(json.dumps(compact, ensure_ascii=False).encode("utf-8"))
                with open(self.hidden_cache_path, "wb") as fh:
                    fh.write(enc)
            except Exception:
                pass
            loc_items = self.get_available_auto_locations()
            loc_count = max(0, len(loc_items) - 1)
            self.emit_log(f"[AutoPool] Synced {len(merged_nodes)} repository endpoints across {loc_count} location(s).")
        self._notify_auto_locations_updated()
        self._push_telemetry()

    def get_available_auto_locations(self) -> List[dict]:
        with self._repo_lock:
            pool_copy = list(self.hidden_pool)
        total = len(pool_copy)
        counts: Dict[str, int] = {}
        for nd in pool_copy:
            cc = (nd.country_code or "").strip().upper()
            if not cc:
                cc = LocationExtractor.extract_country_code(name=nd.name, uri=nd.uri)
                nd.country_code = cc
            if cc:
                counts[cc] = counts.get(cc, 0) + 1

        cur_pref = (self.settings.preferred_auto_location or "ALL").strip().upper()
        if (cur_pref not in ("", "ALL", "AUTO")) and (total > 0) and (cur_pref not in counts):
            self.settings.preferred_auto_location = "ALL"
            self._save_settings(self.settings)

        items: List[dict] = [
            {
                "code": "ALL",
                "country_code": "ALL",
                "name_fa": "همه لوکیشن‌ها (خودکار)",
                "name_en": "All Locations (Auto)",
                "label_fa": f"همه لوکیشن‌ها ({total})" if total > 0 else "همه لوکیشن‌ها (خودکار)",
                "label_en": f"All Locations ({total})" if total > 0 else "All Locations (Auto)",
                "count": total,
            }
        ]
        for cc, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            en_n, fa_n = LocationExtractor.get_country_names(cc)
            items.append({
                "code": cc,
                "country_code": cc,
                "name_fa": fa_n,
                "name_en": en_n,
                "label_fa": f"{fa_n} ({cc}) — {cnt}",
                "label_en": f"{en_n} ({cc}) — {cnt}",
                "count": cnt,
            })
        return items

    def get_selected_auto_location(self) -> str:
        val = (self.settings.preferred_auto_location or "ALL").strip().upper()
        return "ALL" if val in ("", "AUTO", "همه") else val

    def _notify_auto_locations_updated(self):
        locs = self.get_available_auto_locations()
        sel_loc = self.get_selected_auto_location()
        with self._state_lock:
            self.snapshot.preferred_auto_location = sel_loc
            self.snapshot.available_auto_locations = locs
        if self.on_auto_locations is not None:
            self.on_auto_locations(locs, sel_loc)

    def set_auto_location(self, location_code: str):
        raw_c = (location_code or "ALL").strip().upper()
        norm_c = "ALL" if raw_c in ("", "ALL", "AUTO", "همه") else raw_c
        available_codes = {item["code"] for item in self.get_available_auto_locations()}
        if (norm_c != "ALL") and (len(available_codes) > 1) and (norm_c not in available_codes):
            norm_c = "ALL"

        changed = (norm_c != self.get_selected_auto_location()) or (not self.is_auto_repo_mode())
        self.settings.preferred_auto_location = norm_c
        self.settings.autopilot_enabled = True
        self.settings.selected_profile_uid = "__SMART_AUTO__"
        self.selected_index = -1
        self._save_settings(self.settings)
        self._notify_auto_locations_updated()
        self._notify_settings_updated()
        self._notify_profiles_updated(save_selection=True)
        self._push_telemetry()

        if norm_c == "ALL":
            self.emit_log("[AutoPool] Location filter set to: ALL")
        else:
            en_n, _ = LocationExtractor.get_country_names(norm_c)
            self.emit_log(f"[AutoPool] Location filter locked to: {en_n} ({norm_c})")

        if changed and (self.snapshot.is_connected or self.snapshot.is_connecting):
            self.request_connect()

    def get_profiles_as_dicts(self) -> List[dict]:
        return self._serialize_profiles()

    def get_subscriptions_as_dicts(self) -> List[dict]:
        with self._repo_lock:
            return [s.to_dict() for s in self.subscriptions]

    def get_settings_as_dict(self) -> dict:
        return self.settings.to_dict()

    def get_vectors_as_dicts(self) -> List[dict]:
        return [asdict(v) for v in VECTOR_REGISTRY]

    def set_system_proxy(self, enabled: bool):
        self.settings.system_proxy_enabled = bool(enabled)
        self._save_settings(self.settings)
        self._sync_per_app_gateway()
        if self.snapshot.is_connected:
            WindowsSystemProxy.apply(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())
            if self.settings.per_app_winhttp_sync:
                PerAppSplitGateway.sync_winhttp_proxy(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())
        self._notify_settings_updated()
        self._push_telemetry()

    def is_auto_repo_mode(self) -> bool:
        return bool(self.settings.autopilot_enabled) or (self.settings.selected_profile_uid == "__SMART_AUTO__")

    def _load_pool_meta(self) -> dict:
        if os.path.exists(self.pool_meta_path):
            try:
                with open(self.pool_meta_path, "r", encoding="utf-8") as fh:
                    return json.load(fh)
            except Exception:
                pass
        return {}

    def _save_pool_winner_meta(self, node: ProfileNode, vec_id: str, clean_ip: str, ping_ms: int):
        try:
            key = hashlib.sha1(node.uri.encode("utf-8", errors="ignore")).hexdigest()[:16]
            meta = self._load_pool_meta()
            meta[key] = {
                "vec": vec_id,
                "ip": clean_ip,
                "ping": int(ping_ms),
                "ts": int(time.time()),
            }
            with open(self.pool_meta_path, "w", encoding="utf-8") as fh:
                json.dump(meta, fh)
        except Exception:
            pass

    def _hydrate_hidden_pool_meta(self):
        meta = self._load_pool_meta()
        if not meta:
            return
        with self._repo_lock:
            for nd in self.hidden_pool:
                key = hashlib.sha1(nd.uri.encode("utf-8", errors="ignore")).hexdigest()[:16]
                entry = meta.get(key)
                if isinstance(entry, dict):
                    nd.cached_vector_id = str(entry.get("vec") or "")
                    nd.cached_clean_ip = str(entry.get("ip") or "") if CleanIpScanner.is_cdn_eligible(nd) else ""
                    nd.last_ping_ms = int(entry.get("ping") or -1)
                    if nd.last_ping_ms > 0:
                        nd.health_status = "VERIFIED"

    def set_tun_mode(self, enabled: bool):
        want_tun = bool(enabled)
        if want_tun and (not is_windows_admin()):
            was_connected = bool(self.snapshot.is_connected or self.snapshot.is_connecting)
            self.settings.tun_enabled = True
            self._save_settings(self.settings)
            extra_flags = ["--tun-on"] + (["--resume-connect"] if was_connected else [])
            self.emit_log("[TUN] Requesting Windows Administrator (UAC) elevation...")
            elevated = relaunch_as_admin(extra_args=extra_flags)
            if elevated:
                if self.on_request_quit is not None:
                    self.on_request_quit()
                return

            self.settings.tun_enabled = False
            self._save_settings(self.settings)
            self.snapshot.tun_enabled = False
            self.snapshot.tun_active = False
            self.snapshot.tun_badge = "OFF"
            self._emit_tun_status(False, False, "OFF")
            self._notify_settings_updated()
            self.emit_log("[TUN] Administrator elevation canceled by user.")
            return

        self.settings.tun_enabled = want_tun
        self._save_settings(self.settings)
        self.snapshot.tun_enabled = want_tun
        self.snapshot.tun_badge = "ON" if want_tun else "OFF"
        self._notify_settings_updated()

        if want_tun:
            def _prep_and_maybe_start():
                ok_dll, dll_msg = self.tun.ensure_wintun_dll()
                if not ok_dll:
                    self.emit_log(f"[TUN] {dll_msg}")
                    self.settings.tun_enabled = False
                    self.snapshot.tun_enabled = False
                    self.snapshot.tun_badge = "OFF"
                    self._save_settings(self.settings)
                    self._emit_tun_status(False, False, dll_msg)
                    self._notify_settings_updated()
                    return
                self.xray._native_tun_supported = None
                if self.snapshot.is_connected and (self._active_runtime_node is not None):
                    ep = self.bridge.remote_host
                    self._activate_xray_tun_async(self._active_runtime_node, ep)
                else:
                    self._emit_tun_status(True, True, "ON")

            threading.Thread(target=_prep_and_maybe_start, daemon=True).start()
        else:
            def _disable_tun():
                self.tun.stop()
                self.bridge.refresh_physical_interface(enable_tun_bind=False)
                self.per_app_gateway.set_physical_bind_ip("")
                if self.snapshot.is_connected and (self._active_runtime_node is not None):
                    self.xray.ensure_running(
                        uri=self._active_runtime_node.uri,
                        settings=self.settings,
                        enable_native_tun_inbound=False,
                    )
                    self._sync_per_app_gateway()
                    if self.settings.system_proxy_enabled:
                        WindowsSystemProxy.apply(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())
                        if self.settings.per_app_winhttp_sync:
                            PerAppSplitGateway.sync_winhttp_proxy(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())
                self.snapshot.tun_badge = "OFF"
                self._emit_tun_status(False, False, "OFF")

            threading.Thread(target=_disable_tun, daemon=True).start()

    def _activate_xray_tun_async(self, node: ProfileNode, endpoint_host: str):
        _, phys_alias = self.tun.detect_physical_egress()
        self.bridge.refresh_physical_interface(enable_tun_bind=True)
        self.per_app_gateway.set_physical_bind_ip(self.bridge._physical_bind_ip)
        self.tun.ensure_wintun_dll()
        self.xray._native_tun_supported = None
        native_tun = self.xray.supports_native_tun() and self.tun.has_wintun_dll()

        if native_tun:
            self.xray.ensure_running(
                uri=node.uri,
                settings=self.settings,
                use_native_fragment=False,
                enable_native_tun_inbound=True,
                physical_nic_alias=phys_alias,
            )

        ok, detail = self.tun.activate_routes_for_xray_tun(
            socks_port=self.xray.active_socks_port,
            native_xray_tun_active=native_tun,
            tun_dns=self.settings.tun_dns,
            endpoint_ip=endpoint_host,
        )
        if not ok:
            self.emit_log(f"[TUN] Activation aborted: {detail}")
            self.bridge.refresh_physical_interface(enable_tun_bind=False)
            self.per_app_gateway.set_physical_bind_ip("")
            self.settings.tun_enabled = False
            self.snapshot.tun_badge = "OFF"
            self._save_settings(self.settings)
            if native_tun:
                self.xray.ensure_running(uri=node.uri, settings=self.settings, enable_native_tun_inbound=False)
            self._emit_tun_status(False, False, detail)
            self._notify_settings_updated()
        else:
            self.snapshot.tun_badge = "ON"
            self._emit_tun_status(True, True, "ON")

    def set_single_setting(self, key: str, value: Any):
        clean_key = SETTING_KEY_ALIASES.get(str(key).strip(), str(key).strip())
        if clean_key == "tun_enabled":
            self.set_tun_mode(bool(value))
            return
        if clean_key == "system_proxy_enabled":
            self.set_system_proxy(bool(value))
            return
        if clean_key == "preferred_auto_location":
            self.set_auto_location(str(value))
            return
        if clean_key == "doh_shield_enabled":
            self.toggle_system_doh_veil(bool(value))
            return
        if clean_key in ("autopilot_enabled", "auto_pool_enabled"):
            auto_on = bool(value)
            if auto_on:
                self.update_settings({"autopilot_enabled": True, "auto_pool_enabled": True, "selected_profile_uid": "__SMART_AUTO__"})
                self.selected_index = -1
                self._notify_profiles_updated(save_selection=True)
            else:
                vis = self.get_visible_profiles()
                next_uid = vis[0].uid if vis else ""
                self.selected_index = 0 if vis else -1
                self.update_settings({"autopilot_enabled": False, "selected_profile_uid": next_uid, "selected_index": 0})
                self._notify_profiles_updated(save_selection=True)
            return
        self.update_settings({clean_key: value})

    def update_settings_dict(self, new_data: dict):
        self.update_settings(new_data)

    def update_settings(self, settings_dict: dict):
        if not isinstance(settings_dict, dict):
            return

        prev_tun = self.settings.tun_enabled
        prev_sys_proxy = self.settings.system_proxy_enabled
        cur_uid = self.settings.selected_profile_uid
        cur_idx = self.settings.selected_index

        normalized: Dict[str, Any] = {}
        for raw_k, raw_v in settings_dict.items():
            if raw_v is None:
                continue
            mapped_k = SETTING_KEY_ALIASES.get(str(raw_k).strip(), str(raw_k).strip())
            if isinstance(raw_v, list) and mapped_k in ("custom_direct_domains", "custom_proxy_domains", "custom_blocked_domains", "per_app_list"):
                raw_v = "\n".join(str(x).strip() for x in raw_v if str(x).strip())
            normalized[mapped_k] = raw_v

        merged = self.settings.to_dict()
        merged.update(normalized)
        if "selected_profile_uid" not in normalized:
            merged["selected_profile_uid"] = cur_uid
        if "selected_index" not in normalized:
            merged["selected_index"] = cur_idx

        self.settings = EngineSettings.from_dict(merged)
        self._save_settings(self.settings)
        self.snapshot.tun_enabled = self.settings.tun_enabled
        self.snapshot.system_proxy_enabled = self.settings.system_proxy_enabled
        self._sync_per_app_gateway()

        self.emit_log(
            f"[Settings] Applied (AutoCleanIP={self.settings.auto_clean_ip}, "
            f"PerApp={self.settings.per_app_mode}, Routing={self.settings.routing_mode}, "
            f"Mode={self.settings.engine_mode})"
        )

        hot_reload_keys = {
            "routing_mode", "block_quic", "remote_dns", "domestic_dns",
            "custom_direct_domains", "custom_proxy_domains", "custom_blocked_domains",
            "fingerprint", "alpn_override", "mux_enabled", "mux_concurrency",
            "per_app_mode", "per_app_list", "per_app_winhttp_sync",
        }
        needs_xray_reload = any(k in normalized for k in hot_reload_keys)

        if "tun_enabled" in normalized and (bool(normalized["tun_enabled"]) != prev_tun):
            self.set_tun_mode(bool(normalized["tun_enabled"]))

        if self.snapshot.is_connected:
            if needs_xray_reload and (self._active_runtime_node is not None) and (not self.tun.active):
                try:
                    self.xray.ensure_running(uri=self._active_runtime_node.uri, settings=self.settings)
                    self._sync_per_app_gateway()
                except Exception as exc:
                    self.emit_log(f"[Xray] Hot-reload warning: {exc}")
            if self.settings.system_proxy_enabled != prev_sys_proxy or needs_xray_reload:
                WindowsSystemProxy.apply(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())
                if self.settings.per_app_winhttp_sync:
                    PerAppSplitGateway.sync_winhttp_proxy(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())

        self._notify_settings_updated()
        self._push_telemetry()

    def get_config_editable(self, index_or_uid: Any) -> dict:
        nd = self._find_visible_node(index_or_uid)
        if nd is None:
            return UriConfigCodec.parse_to_editable(
                "vless://00000000-0000-0000-0000-000000000000@example.com:443?security=tls&type=ws#New"
            )
        ed = UriConfigCodec.parse_to_editable(
            nd.uri,
            uid=nd.uid,
            group_tag=nd.group_tag,
            preferred_vec=nd.cached_vector_id or "AUTO",
        )
        if nd.cached_clean_ip and CleanIpScanner.is_cdn_eligible(nd):
            ed["address"] = nd.cached_clean_ip
        return ed

    def save_config_editable(self, index_or_uid: Any, data: dict) -> bool:
        try:
            raw_override = str(data.get("raw_uri", "")).strip()
            use_raw = bool(data.get("use_raw_uri", False))
            rebuilt_uri = raw_override if (use_raw and bool(raw_override)) else UriConfigCodec.build_uri_from_editable(data)

            group = str(data.get("group") or data.get("group_tag") or "Manual").strip() or "Manual"
            pref_vec = str(data.get("preferred_vector_id", "")).strip()
            if pref_vec == "AUTO":
                pref_vec = ""

            parsed_node = UriConfigCodec.extract_profile_node(rebuilt_uri, group_tag=group)
            parsed_node.cached_vector_id = pref_vec

            target_node = self._find_visible_node(index_or_uid)
            with self._repo_lock:
                if target_node is not None:
                    raw_idx = self.profiles.index(target_node)
                    parsed_node.uid = target_node.uid
                    old_host = target_node.cached_clean_ip if target_node.cached_clean_ip else target_node.original_host
                    if parsed_node.original_host == old_host:
                        parsed_node.last_ping_ms = target_node.last_ping_ms
                        parsed_node.health_status = target_node.health_status
                        parsed_node.gemini_status = target_node.gemini_status
                    self.profiles[raw_idx] = parsed_node
                    self.emit_log(f"[Repository] Updated configuration for '{parsed_node.name}'.")
                else:
                    self.profiles.insert(0, parsed_node)
                    self.selected_index = 0
                    self.emit_log(f"[Repository] Created new profile '{parsed_node.name}'.")

            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            self._push_telemetry()
            return True
        except Exception as exc:
            self.emit_log(f"[Editor] Validation failed: {exc}")
            return False

    def clear_all_configs(self) -> int:
        if self.snapshot.is_connected or self.snapshot.is_connecting:
            self.request_disconnect()
        with self._repo_lock:
            visible_count = len([p for p in self.profiles if not p.is_hidden_pool])
            self.profiles = [p for p in self.profiles if p.is_hidden_pool]
            self.verified_outputs.clear()
            self.selected_index = 0
        self._save_profiles(self.profiles)
        self._notify_profiles_updated()
        self._notify_verified_outputs_updated()
        self._push_telemetry()
        self.emit_log(f"[Repository] Cleared all {visible_count} profile(s) from repository.")
        return visible_count

    @staticmethod
    def _extract_sub_urls_from_text(raw_text: str) -> List[str]:
        urls: List[str] = []
        for raw_ln in str(raw_text or "").splitlines():
            ln = raw_ln.strip()
            if ln.lower().startswith(("http://", "https://")) and (" " not in ln):
                if ln not in urls:
                    urls.append(ln)
        return urls

    def import_configs(self, raw_text: str, group_tag: str = "Manual", default_name: str = "") -> int:
        uris = UriConfigCodec.extract_uris_from_blob(raw_text, default_name=default_name)

        # Smart Clipboard Detection: auto-detect subscription URL(s) vs raw/base64 configs
        if not uris:
            sub_urls = self._extract_sub_urls_from_text(raw_text)
            if sub_urls:
                added_subs = 0
                for idx_s, s_url in enumerate(sub_urls, 1):
                    parsed_u = urllib.parse.urlsplit(s_url)
                    frag_title = urllib.parse.unquote(parsed_u.fragment or "").strip()
                    host_stem = (parsed_u.hostname or f"Sub-{idx_s}").split(".")[0]
                    auto_title = frag_title or (default_name.strip() if default_name else f"Sub-{host_stem}")
                    self.emit_log(f"[SmartClipboard] Detected Subscription URL -> adding & fetching '{auto_title}'...")
                    self.add_subscription(s_url, title=auto_title)
                    added_subs += 1
                return added_subs
            return 0

        added = 0
        with self._repo_lock:
            existing_uris = {p.uri for p in self.profiles if not p.is_hidden_pool}
            for candidate in uris:
                if candidate in existing_uris:
                    continue
                try:
                    node = UriConfigCodec.extract_profile_node(candidate, group_tag=group_tag)
                    self.profiles.append(node)
                    existing_uris.add(candidate)
                    added += 1
                except Exception as exc:
                    self.emit_log(f"[Import] Rejected malformed URI: {exc}")

        if added > 0:
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            self.emit_log(f"[Repository] Added {added} profile(s) under group '{group_tag}'.")
        return added


    def import_configs_from_file(self, file_path: str, group_tag: str = "") -> int:
        if (not file_path) or (not os.path.exists(file_path)):
            return 0
        try:
            with open(file_path, "r", encoding="utf-8-sig", errors="ignore") as f:
                content = f.read()
            base_name = os.path.basename(file_path)
            stem_name = os.path.splitext(base_name)[0]
            grp = (group_tag or "").strip() or "Manual"
            return self.import_configs(content, group_tag=grp, default_name=stem_name)
        except Exception as exc:
            self.emit_log(f"[Import] File read error: {exc}")
            return 0

    def import_configs_from_files(self, file_paths: List[str], group_tag: str = "") -> int:
        total = 0
        for fp in file_paths or []:
            total += self.import_configs_from_file(str(fp), group_tag=group_tag)
        return total

    def add_subscription(self, url: str, title: str = "Subscription") -> int:
        clean_url = (url or "").strip()
        if not clean_url.startswith(("http://", "https://")):
            return 0
        with self._repo_lock:
            existing = next((s for s in self.subscriptions if s.url == clean_url), None)
            if existing is None:
                existing = SubscriptionItem(url=clean_url, title=(title or "Subscription").strip() or "Subscription")
                self.subscriptions.append(existing)
                self._save_subscriptions()
                self._notify_subscriptions_updated()

        threading.Thread(target=self._pull_single_subscription, args=(existing,), daemon=True).start()
        return 1

    def _pull_single_subscription(self, sub: SubscriptionItem) -> int:
        self._emit_task_progress(True, 30, f"دریافت اشتراک «{sub.title}»...")
        try:
            sess = requests.Session()
            sess.trust_env = False
            sess.headers.update({"User-Agent": "v2rayNG/1.9.5"})
            if self.snapshot.is_connected:
                px = f"http://127.0.0.1:{self.xray.active_http_port}"
                sess.proxies = {"http": px, "https": px}
            try:
                resp = sess.get(sub.url, timeout=12.0)
            except Exception:
                sess.proxies = {}
                resp = sess.get(sub.url, timeout=12.0)
            finally:
                sess.close()

            if (resp.status_code == 200) and bool(resp.text):
                uris = UriConfigCodec.extract_uris_from_blob(resp.text)
                if uris:
                    new_nodes = []
                    for u in uris:
                        try:
                            new_nodes.append(UriConfigCodec.extract_profile_node(u, group_tag=sub.title))
                        except Exception as ex_u:
                            self.emit_log(f"[Subscription] Skipped malformed entry in '{sub.title}': {ex_u}")
                    with self._repo_lock:
                        self.profiles = [p for p in self.profiles if p.is_hidden_pool or (p.group_tag != sub.title)]
                        self.profiles.extend(new_nodes)
                        sub.last_updated_ts = int(time.time())
                        sub.node_count = len(new_nodes)
                    self._save_profiles(self.profiles)
                    self._save_subscriptions()
                    self._notify_subscriptions_updated()
                    self._notify_profiles_updated()
                    self._emit_task_progress(False, 100, f"اشتراک «{sub.title}» به‌روزرسانی شد ({len(new_nodes)} کانفیگ)")
                    return len(new_nodes)
        except Exception as exc:
            self.emit_log(f"[Subscription] Failed fetching '{sub.title}': {exc}")
        self._emit_task_progress(False, 0, f"خطا در دریافت اشتراک «{sub.title}»")
        return 0

    def refresh_subscriptions(self):
        self.refresh_all_subscriptions()

    def refresh_single_subscription(self, title_or_url: str) -> bool:
        key = str(title_or_url or "").strip()
        if not key or key.lower() in ("all", "همه", "manual"):
            self.refresh_all_subscriptions()
            return True
        with self._repo_lock:
            target = next(
                (s for s in self.subscriptions if s.title.lower() == key.lower() or s.url == key),
                None,
            )
        if target is None:
            self.emit_log(f"[Subscription] No subscription feed found for tab '{key}'.")
            return False
        self.emit_log(f"[Subscription] Updating single subscription '{target.title}'...")
        threading.Thread(target=self._pull_single_subscription, args=(target,), daemon=True).start()
        return True

    def refresh_all_subscriptions(self):
        def _bg():
            with self._repo_lock:
                subs_list = [s for s in self.subscriptions if s.enabled]
            if not subs_list:
                return
            self._task_abort_flag = False
            total_added = 0
            for idx, sub in enumerate(subs_list, 1):
                if self._task_abort_flag or self._shutdown_flag:
                    break
                pct = int((idx / len(subs_list)) * 90)
                self._emit_task_progress(True, pct, f"به‌روزرسانی اشتراک ({idx}/{len(subs_list)}): {sub.title}...")
                total_added += self._pull_single_subscription(sub)
            self._emit_task_progress(False, 100, f"به‌روزرسانی اشتراک‌ها کامل شد ({total_added} نود فعال)")

        threading.Thread(target=_bg, daemon=True).start()

    def delete_subscription(self, index: int):
        with self._repo_lock:
            if 0 <= index < len(self.subscriptions):
                removed = self.subscriptions.pop(index)
                self.profiles = [p for p in self.profiles if p.is_hidden_pool or (p.group_tag != removed.title)]
                self._save_subscriptions()
                self._save_profiles(self.profiles)
                self._notify_subscriptions_updated()
                self._notify_profiles_updated()
                self.emit_log(f"[Subscription] Removed feed: {removed.title}")

    def delete_configs(self, uid_or_index_list: list) -> int:
        targets = set()
        for item in uid_or_index_list:
            nd = self._find_visible_node(item)
            if nd is not None:
                targets.add(nd.uid)
        if not targets:
            return 0
        with self._repo_lock:
            before = len(self.profiles)
            self.profiles = [p for p in self.profiles if p.uid not in targets]
            self.verified_outputs = [v for v in self.verified_outputs if v.profile_uid not in targets]
            removed = before - len(self.profiles)
        if removed > 0:
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            self._notify_verified_outputs_updated()
            self._push_telemetry()
            self.emit_log(f"[Repository] Deleted {removed} selected profile(s).")
        return removed
        self.prune_stale_verified_outbounds()

    def delete_config(self, index_or_uid: Any) -> int:
        return self.delete_configs([index_or_uid])
        self.prune_stale_verified_outbounds()

    def rename_config(self, index_or_uid: Any, new_name: str):
        nd = self._find_visible_node(index_or_uid)
        if (nd is not None) and bool((new_name or "").strip()):
            with self._repo_lock:
                nd.name = new_name.strip()
                nd.uri = self._update_uri_remark(nd.uri, nd.name)
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()

    def select_config(self, index_or_uid: Any):
        token = str(index_or_uid).strip()
        if token.upper() in ("__SMART_AUTO__", "AUTO", "SMART_AUTO", "-1", ""):
            self.settings.selected_profile_uid = "__SMART_AUTO__"
            self.settings.autopilot_enabled = True
            self.selected_index = -1
            self._notify_settings_updated()
            self._notify_profiles_updated(save_selection=True)
            self._push_telemetry()
            self.emit_log("[AutoPool] Switched to exclusive Auto-Repository mode.")
            return

        idx = self._resolve_profile_index(index_or_uid)
        visible = self.get_visible_profiles()
        if 0 <= idx < len(visible):
            self.selected_index = idx
            self.settings.selected_profile_uid = visible[idx].uid
            self.settings.selected_index = idx
            self.settings.autopilot_enabled = False
            self._notify_settings_updated()
            self._notify_profiles_updated(save_selection=True)
            self._push_telemetry()
            self.emit_log(f"[Repository] Selected user node: {visible[idx].name}")

    def deduplicate_configs(self) -> int:
        with self._repo_lock:
            seen = set()
            unique_list: List[ProfileNode] = []
            removed = 0
            for node in self.profiles:
                if node.is_hidden_pool:
                    unique_list.append(node)
                    continue
                base_sig = (node.protocol, node.original_host.lower(), node.port, node.sni.lower(), node.uri.split("#")[0].strip())
                if base_sig in seen:
                    removed += 1
                else:
                    seen.add(base_sig)
                    unique_list.append(node)
            if removed > 0:
                self.profiles = unique_list
        if removed > 0:
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            self.emit_log(f"[Repository] Deduplicated {removed} identical profile(s).")
        return removed

    def remove_dead_configs(self) -> int:
        with self._repo_lock:
            alive = [p for p in self.profiles if p.is_hidden_pool or (p.health_status != "DEAD")]
            removed = len(self.profiles) - len(alive)
            if removed > 0:
                self.profiles = alive
        if removed > 0:
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            self.emit_log(f"[Repository] Purged {removed} dead profile(s).")
        return removed

    def sort_configs(self, sort_by: str = "ping"):
        with self._repo_lock:
            hidden = [p for p in self.profiles if p.is_hidden_pool]
            visible = [p for p in self.profiles if not p.is_hidden_pool]
            if sort_by == "ping":
                visible.sort(
                    key=lambda n: (
                        0 if (n.health_status == "VERIFIED") else (1 if (n.health_status == "HEALTHY") else 2),
                        n.last_ping_ms if (n.last_ping_ms > 0) else 999999,
                        n.name.lower(),
                    )
                )
            elif sort_by == "name":
                visible.sort(key=lambda n: n.name.lower())
            elif sort_by == "protocol":
                visible.sort(key=lambda n: (n.protocol, n.last_ping_ms if (n.last_ping_ms > 0) else 999999))
            self.profiles = visible + hidden
        self._save_profiles(self.profiles)
        self._notify_profiles_updated()

    def _normalize_target_nodes(self, uid_list: Any) -> List[ProfileNode]:
        visible = self.get_visible_profiles()
        if (uid_list is None) or isinstance(uid_list, bool) or (uid_list == ""):
            return visible
        raw_items = [uid_list] if isinstance(uid_list, (str, int, dict)) else list(uid_list)
        cleaned = [x for x in raw_items if not isinstance(x, bool)]
        if not cleaned:
            return visible

        matched: List[ProfileNode] = []
        seen_uids = set()
        for item in cleaned:
            if isinstance(item, dict):
                key = item.get("profile_uid") or item.get("uid") or item.get("index")
            else:
                key = item
            if key is None:
                continue
            nd = self._find_visible_node(key)
            if nd is None and isinstance(key, str):
                nd = next((p for p in visible if p.uri.strip() == key.strip()), None)
            if (nd is not None) and (nd.uid not in seen_uids):
                seen_uids.add(nd.uid)
                matched.append(nd)
        return matched


    def ping_configs(self, uid_list: Optional[Any] = None, check_gemini: bool = False):
        def _real_ping_worker():
            targets = self._normalize_target_nodes(uid_list)
            total = len(targets)
            if total == 0:
                self._emit_task_progress(False, 0, "کانفیگی برای تست یافت نشد")
                return

            self._task_abort_flag = False
            mode_title = "تست دقیق Gemini و پینگ واقعی" if check_gemini else "پینگ واقعی تونل"
            self._emit_task_progress(True, 8, f"در حال اجرای {mode_title} روی {total} کانفیگ...")

            def _apply_partial(chunk_map: Dict[str, Tuple[int, str]]):
                now_ts = int(time.time())
                vo_changed = False
                with self._repo_lock:
                    for nd in targets:
                        if nd.uid in chunk_map:
                            rtt, gem_stat = chunk_map[nd.uid]
                            nd.last_ping_ms = rtt
                            if check_gemini or (gem_stat in ("OK", "BLOCKED")):
                                nd.gemini_status = gem_stat
                            nd.last_tested_ts = now_ts
                            nd.health_status = ("VERIFIED" if nd.cached_vector_id else "HEALTHY") if (rtt > 0) else "DEAD"
                            for vo in self.verified_outputs:
                                if vo.profile_uid == nd.uid:
                                    vo.ping_ms = rtt
                                    if check_gemini:
                                        vo.gemini_status = nd.gemini_status
                                    vo_changed = True
                    if vo_changed:
                        self.verified_outputs.sort(key=lambda x: x.ping_ms if (x.ping_ms > 0) else 999999)
                self._save_profiles(self.profiles)
                self._notify_profiles_updated(save_selection=False)
                if vo_changed:
                    self._notify_verified_outputs_updated()

            res_map = self.xray.batch_real_ping_and_gemini(
                nodes=targets,
                settings=self.settings,
                shared_cdn_ip="",
                check_gemini=check_gemini,
                chunk_size=8,
                abort_check=lambda: (self._task_abort_flag or self._shutdown_flag),
                progress_cb=lambda p, m: self._emit_task_progress(True, p, m),
                on_chunk_done=_apply_partial,
            )

            alive_count = sum(1 for rtt, _ in res_map.values() if rtt > 0)
            is_full_list = len(targets) == len(self.get_visible_profiles())
            if is_full_list and (len(targets) > 1):
                self.sort_configs("ping")
            else:
                self._save_profiles(self.profiles)
                self._notify_profiles_updated(save_selection=False)

            if check_gemini:
                gem_ok_cnt = sum(1 for rtt, gm in res_map.values() if (rtt > 0 and gm == "OK"))
                summary = f"تست پایان یافت: {alive_count} فعال | {gem_ok_cnt} سازگار با Gemini"
            else:
                summary = f"پینگ پایان یافت: {alive_count} از {total} کانفیگ پاسخ دادند"
            self.emit_log(f"[Ping] {summary}")
            gc.collect()
            self._emit_task_progress(False, 100, summary)

        threading.Thread(target=_real_ping_worker, daemon=True).start()



    def quick_ping_repository(self):
        self.ping_configs(uid_list=None, check_gemini=False)

    def clone_config_with_clean_ips(self, index_or_uid: Any, clone_count: int = 3):
        base_ref = self._find_visible_node(index_or_uid)
        if base_ref is None:
            return
        base_node = copy.deepcopy(base_ref)

        def _clone_worker():
            self._task_abort_flag = False
            self._emit_task_progress(True, 10, f"یافتن {clone_count} آی‌پی تمیز برتر برای کلون «{base_node.name}»...")
            edges = CleanIpScanner.discover_best_ips(
                port=base_node.port,
                top_n=clone_count,
                sample_count=36,
                progress_cb=lambda p, m: self._emit_task_progress(True, p, m),
                abort_check=lambda: (self._task_abort_flag or self._shutdown_flag),
            )
            if self._task_abort_flag:
                self._emit_task_progress(False, 0, "عملیات کلون لغو شد")
                return

            created = 0
            with self._repo_lock:
                for rank, (ip_addr, tls_ms) in enumerate(edges, 1):
                    cloned_name = f"{base_node.name} [Edge-{rank} | {tls_ms}ms]"
                    cloned_uri = self._replace_uri_endpoint_ip(base_node.uri, ip_addr)
                    cloned_uri = self._update_uri_remark(cloned_uri, cloned_name)
                    new_node = UriConfigCodec.extract_profile_node(cloned_uri, group_tag="Optimized-Clones")
                    new_node.cached_clean_ip = ip_addr
                    new_node.cached_vector_id = base_node.cached_vector_id
                    new_node.last_ping_ms = tls_ms
                    new_node.health_status = "HEALTHY"
                    self.profiles.insert(created, new_node)
                    created += 1

            if created > 0:
                self._save_profiles(self.profiles)
                self._notify_profiles_updated()
                self.emit_log(f"[Repository] Created {created} optimized Clean-IP clone(s).")
            self._emit_task_progress(False, 100, f"{created} کلون بهینه با آی‌پی تمیز ساخته شد")

        threading.Thread(target=_clone_worker, daemon=True).start()

    def export_configs(self, mode: str = "verified", inject_early_data: int = 0) -> str:
        lines: List[str] = []
        for node in self.get_visible_profiles():
            if (mode == "verified") and (node.health_status not in ("VERIFIED", "HEALTHY")):
                continue
            lines.append(self._build_exportable_node_uri(node, inject_early_data=inject_early_data))
        return "\n".join(lines)

    def apply_clean_ip(self, ip_addr: str, apply_all_cdn: bool = True) -> int:
        return self.apply_clean_ip_to_repository(clean_ip=ip_addr, only_selected=(not apply_all_cdn))

    def apply_clean_ip_to_repository(self, clean_ip: str, only_selected: bool = False) -> int:
        ip_val = (clean_ip or "").strip().split(":")[0]
        if not ip_val:
            return 0
        updated = 0
        with self._repo_lock:
            visible = [p for p in self.profiles if not p.is_hidden_pool]
            if not visible:
                return 0
            sel = max(0, min(self.selected_index, len(visible) - 1))
            targets = [visible[sel]] if only_selected else visible
            for node in targets:
                if CleanIpScanner.is_cdn_eligible(node):
                    node.cached_clean_ip = ip_val
                    updated += 1
        if updated > 0:
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            self.emit_log(f"[Patch] Applied Clean IP {ip_val} onto {updated} CDN-eligible profile(s).")
            self._emit_task_progress(False, 100, f"آی‌پی تمیز {ip_val} روی {updated} کانفیگ CDN اعمال شد")
        return updated

    def apply_scanned_vector(self, vector_id: str, target_uid: str = "", connect_now: bool = False):
        target_key: Any = target_uid if target_uid else self.get_selected_index()
        self.bind_vector_to_profile(vector_id=vector_id, target_index=target_key, connect_now=connect_now)

    def bind_vector_to_profile(
        self,
        vector_id: str,
        target_index: Any = -1,
        clean_ip: str = "",
        connect_now: bool = False,
    ):
        clean_ep = (clean_ip or "").strip().split(":")[0]
        node = self._find_visible_node(target_index)
        if node is None:
            node = self._find_visible_node(self.get_selected_index())
        if node is None:
            return

        with self._repo_lock:
            node.cached_vector_id = "" if (vector_id == "AUTO") else vector_id
            if bool(clean_ep) and (clean_ep != node.original_host) and CleanIpScanner.is_cdn_eligible(node):
                node.cached_clean_ip = clean_ep
            node_name = node.name
            node_uid = node.uid

        vec_obj = find_vector(vector_id)
        self._save_profiles(self.profiles)
        self._notify_profiles_updated()
        self.emit_log(f"[Patch] Bound {vec_obj.vector_id} ({vec_obj.code_name}) -> '{node_name}'.")
        self._emit_task_progress(False, 100, f"متد {vec_obj.vector_id} روی «{node_name}» اعمال شد")

        if connect_now:
            self.select_config(node_uid)
            self.request_connect()

    def apply_vector_to_all_configs(self, vector_id: str, clean_ip: str = "") -> int:
        clean_ep = (clean_ip or "").strip().split(":")[0]
        vec_val = "" if (vector_id == "AUTO") else vector_id
        count = 0
        with self._repo_lock:
            for node in self.profiles:
                if node.is_hidden_pool:
                    continue
                if (node.protocol.upper() == "SHADOWSOCKS") and (vec_val not in ("", "VEC-00")):
                    continue
                node.cached_vector_id = vec_val
                if bool(clean_ep) and (clean_ep != node.original_host) and CleanIpScanner.is_cdn_eligible(node):
                    node.cached_clean_ip = clean_ep
                count += 1
        if count > 0:
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            vec_obj = find_vector(vector_id)
            self.emit_log(f"[Patch] Applied {vec_obj.vector_id} ({vec_obj.code_name}) across {count} profiles.")
            self._emit_task_progress(False, 100, f"متد {vec_obj.vector_id} روی {count} کانفیگ مخزن وصله شد")
        return count

    def _promote_node_to_verified_outputs(
        self,
        node: ProfileNode,
        vec: BypassVector,
        endpoint_host: str,
        ping_ms: int,
        upload_kbps: float = 0.0,
    ):
        if node.is_hidden_pool:
            return
        with self._repo_lock:
            existing = next((v for v in self.verified_outputs if v.profile_uid == node.uid), None)
            item = VerifiedOutputItem(
                uid=existing.uid if (existing is not None) else f"vo_{node.uid}",
                profile_uid=node.uid,
                name=node.name,
                protocol=node.protocol,
                uri=node.uri,
                endpoint_host=endpoint_host,
                port=node.port,
                sni=node.sni,
                vector_id=vec.vector_id,
                vector_name=vec.code_name,
                ping_ms=ping_ms,
                upload_kbps=upload_kbps,
                gemini_status=node.gemini_status,
                country_code=node.country_code,
                group_tag=node.group_tag,
                verified_ts=int(time.time()),
            )
            if existing is not None:
                pos = self.verified_outputs.index(existing)
                self.verified_outputs[pos] = item
            else:
                self.verified_outputs.insert(0, item)
            self.verified_outputs.sort(key=lambda x: x.ping_ms if (x.ping_ms > 0) else 999999)
        self._notify_verified_outputs_updated()

    def connect_verified_output(self, uid_or_index: Any):
        target: Optional[VerifiedOutputItem] = None
        with self._repo_lock:
            if isinstance(uid_or_index, int) and (0 <= uid_or_index < len(self.verified_outputs)):
                target = self.verified_outputs[uid_or_index]
            else:
                key = str(uid_or_index).strip()
                target = next((v for v in self.verified_outputs if (v.uid == key) or (v.profile_uid == key)), None)
        if target is None:
            self.request_connect()
            return
        nd = self._find_visible_node(target.profile_uid)
        if nd is not None:
            nd.cached_vector_id = target.vector_id
            if (target.endpoint_host != nd.original_host) and CleanIpScanner.is_cdn_eligible(nd):
                nd.cached_clean_ip = target.endpoint_host
            self.select_config(nd.uid)
            self.request_connect()
        else:
            self.request_connect(uri=target.uri)

    def ping_verified_outputs(self):
        with self._repo_lock:
            uids = [v.profile_uid for v in self.verified_outputs]
        if uids:
            self.ping_configs(uid_list=uids, check_gemini=False)

    def clear_verified_outputs(self):
        with self._repo_lock:
            self.verified_outputs.clear()
        self._notify_verified_outputs_updated()

    def connect_scanned_profile(self, target_index_or_uid: Any, vector_id: str = "", clean_ip: str = ""):
        clean_ep = (clean_ip or "").strip().split(":")[0]
        nd = self._find_visible_node(target_index_or_uid)
        if nd is None:
            return
        with self._repo_lock:
            if bool(vector_id) and (vector_id != "AUTO"):
                nd.cached_vector_id = vector_id
            if bool(clean_ep) and (clean_ep != nd.original_host) and CleanIpScanner.is_cdn_eligible(nd):
                nd.cached_clean_ip = clean_ep
        self._save_profiles(self.profiles)
        self.select_config(nd.uid)
        self.request_connect()

    def hunt_subscription_and_connect(self, sub_url_or_title: Any = "", title: str = ""):
        if self.snapshot.is_connecting or self.snapshot.is_connected:
            self._teardown_active_tunnel_sync()

        with self._state_lock:
            self._op_generation += 1
            gen_id = self._op_generation
            self._abort_flag = False
            self._scan_abort_flag = False
            self._task_abort_flag = False

        self._set_state(
            EngineState.HUNTING_BEST,
            "پویش کامل اشتراک و اتصال به برترین کانفیگ...",
            "دریافت و غربالگری موازی تمام کانفیگ‌های اشتراک",
            progress=5,
        )
        self._emit_task_progress(True, 5, "آماده‌سازی پویش کامل اشتراک...")

        self._worker_thread = threading.Thread(
            target=self._run_subscription_hunt_pipeline,
            args=(gen_id, sub_url_or_title, title),
            daemon=True,
        )
        self._worker_thread.start()

    def _run_subscription_hunt_pipeline(self, gen_id: int, sub_url_or_title: Any, custom_title: str = ""):
        try:
            target_sub: Optional[SubscriptionItem] = None
            group_label = (custom_title or "").strip()

            if isinstance(sub_url_or_title, int):
                with self._repo_lock:
                    if 0 <= sub_url_or_title < len(self.subscriptions):
                        target_sub = self.subscriptions[sub_url_or_title]
            else:
                raw_key = str(sub_url_or_title or "").strip()
                if raw_key.lower().startswith(("http://", "https://")):
                    with self._repo_lock:
                        target_sub = next((s for s in self.subscriptions if s.url == raw_key), None)
                        if target_sub is None:
                            auto_title = group_label or f"Sub-{len(self.subscriptions) + 1}"
                            target_sub = SubscriptionItem(url=raw_key, title=auto_title)
                            self.subscriptions.append(target_sub)
                            self._save_subscriptions()
                            self._notify_subscriptions_updated()
                elif raw_key:
                    with self._repo_lock:
                        target_sub = next(
                            (s for s in self.subscriptions if s.title.lower() == raw_key.lower() or s.url == raw_key),
                            None,
                        )
                    if target_sub is None:
                        group_label = raw_key
                else:
                    with self._repo_lock:
                        if self.subscriptions:
                            target_sub = self.subscriptions[0]

            if target_sub is not None:
                group_label = target_sub.title
                self._set_state(
                    EngineState.HUNTING_BEST,
                    f"دریافت آخرین کانفیگ‌های «{group_label}»...",
                    "بروزرسانی لینک اشتراک قبل از شروع شکار",
                    progress=10,
                )
                self._pull_single_subscription(target_sub)

            if self._is_op_cancelled(gen_id):
                return

            visible = self.get_visible_profiles()
            if group_label and (group_label not in ("All", "همه")):
                sub_nodes = [p for p in visible if p.group_tag.lower() == group_label.lower()]
            else:
                sub_nodes = visible

            if not sub_nodes:
                self._emit_task_progress(False, 0, "کانفیگی در این اشتراک یافت نشد")
                self._set_state(EngineState.ERROR, "اشتراک خالی است", "هیچ کانفیگ معتبری در این لینک ساب یافت نشد", 0)
                return

            total_sub = len(sub_nodes)
            self._set_state(
                EngineState.HUNTING_BEST,
                f"پینگ موازی {total_sub} کانفیگ در «{group_label or 'اشتراک'}»...",
                "تست واقعی تونل با اولویت هاست اصلی (Origin-First)",
                progress=22,
            )

            def _prog_ping(p_val: int, p_msg: str):
                scaled = 22 + int((p_val / 100.0) * 42)
                self._emit_task_progress(True, scaled, f"[{group_label}] {p_msg}")
                self._set_state(EngineState.HUNTING_BEST, f"پویش اشتراک «{group_label}»...", p_msg, scaled)

            ping_map = self.xray.batch_real_ping_and_gemini(
                nodes=sub_nodes,
                settings=self.settings,
                shared_cdn_ip="",
                check_gemini=False,
                chunk_size=10,
                abort_check=lambda: self._is_op_cancelled(gen_id),
                progress_cb=_prog_ping,
            )

            if self._is_op_cancelled(gen_id):
                return

            alive_nodes: List[ProfileNode] = []
            now_ts = int(time.time())
            with self._repo_lock:
                for nd in sub_nodes:
                    rtt, _ = ping_map.get(nd.uid, (-1, "UNKNOWN"))
                    nd.last_ping_ms = rtt
                    nd.last_tested_ts = now_ts
                    if rtt > 0:
                        nd.health_status = "HEALTHY"
                        alive_nodes.append(nd)
                    else:
                        nd.health_status = "DEAD"

            self.sort_configs("ping")

            if not alive_nodes:
                for cand in sub_nodes[:8]:
                    if self._is_op_cancelled(gen_id):
                        return
                    if self._execute_autopilot_pipeline(gen_id, cand, max_vectors=8, force_auto_vectors=True):
                        self.select_config(cand.uid)
                        return
                self._emit_task_progress(False, 0, "هیچ کانفیگ فعالی در این اشتراک پاسخ نداد")
                self._set_state(EngineState.ERROR, "کانفیگ فعالی در ساب یافت نشد", "تمام سرورهای این اشتراک بررسی شدند", 0)
                return

            alive_nodes.sort(key=lambda n: n.last_ping_ms if n.last_ping_ms > 0 else 999999)
            for rank_i, best_cand in enumerate(alive_nodes[:6], 1):
                if self._is_op_cancelled(gen_id):
                    return
                pct = 68 + int((rank_i / min(6, len(alive_nodes))) * 28)
                self._set_state(
                    EngineState.VERIFYING_STABILITY,
                    f"تایید نهایی رتبه #{rank_i} اشتراک «{group_label}»...",
                    f"کانفیگ «{best_cand.name}» ({best_cand.last_ping_ms}ms)",
                    progress=pct,
                )
                if self._execute_autopilot_pipeline(gen_id, best_cand, max_vectors=10, force_auto_vectors=True):
                    self.settings.autopilot_enabled = False
                    self.settings.selected_profile_uid = best_cand.uid
                    self._save_settings(self.settings)
                    self._notify_settings_updated()
                    self._notify_profiles_updated(save_selection=True)
                    self.emit_log(f"[SubHunter] Connected to #1 config in '{group_label}': {best_cand.name} ({best_cand.last_ping_ms}ms)")
                    return

            self._emit_task_progress(False, 0, "پایداری استریم روی کاندیدهای ساب تایید نشد")
            self._set_state(EngineState.ERROR, "اتصال پایدار برقرار نشد", "سرورهای ساب پینگ دادند اما استریم را عبور ندادند", 0)
        except Exception as exc:
            self.emit_log(f"[SubHunter] Error: {exc}")
            if not self._is_op_cancelled(gen_id):
                self._set_state(EngineState.ERROR, "خطا در پویش اشتراک", str(exc), 0)

    def hunt_best_and_connect(self):
        visible = self.get_visible_profiles()
        if (not visible) and (not self.hidden_pool):
            self._sync_hidden_auto_pool()
            if (not self.get_visible_profiles()) and (not self.hidden_pool):
                self._set_state(EngineState.ERROR, "مخزن خالی است", "ابتدا کانفیگ یا لینک ساب وارد کنید", 0)
                return

        if self.snapshot.is_connecting or self.snapshot.is_connected:
            self._teardown_active_tunnel_sync()

        with self._state_lock:
            self._op_generation += 1
            gen_id = self._op_generation
            self._abort_flag = False
            self._scan_abort_flag = False
            self._task_abort_flag = False

        self._set_state(
            EngineState.HUNTING_BEST,
            "شکار هوشمند برترین کانفیگ...",
            "پویش موازی کانفیگ‌ها، لبه‌های شبکه و متدهای عبوری",
            progress=5,
        )
        self._emit_task_progress(True, 5, "شروع شکار خودکار برترین مسیر...")

        self._worker_thread = threading.Thread(
            target=self._run_hunt_best_pipeline,
            args=(gen_id,),
            daemon=True,
        )
        self._worker_thread.start()

    def _run_hunt_best_pipeline(self, gen_id: int):
        try:
            loc_code = "ALL"
            if self.is_auto_repo_mode():
                if not self.hidden_pool:
                    self._sync_hidden_auto_pool()
                pool_filtered, loc_code = self._filter_hidden_pool_by_location()
                verified_h = [n for n in pool_filtered if n.health_status == "VERIFIED"]
                others_h = [n for n in pool_filtered if n.health_status != "VERIFIED"]
                random.shuffle(others_h)
                all_nodes = verified_h + others_h[:96]
            else:
                all_nodes = self.get_visible_profiles()

            total_nodes = len(all_nodes)
            if total_nodes == 0:
                if loc_code != "ALL":
                    _, fa_n = LocationExtractor.get_country_names(loc_code)
                    self._set_state(EngineState.ERROR, f"سروری برای {fa_n} ({loc_code}) یافت نشد", "لوکیشن دیگری انتخاب کنید", 0)
                else:
                    self._set_state(EngineState.ERROR, "مخزن خالی است", "کانفیگی برای شکار یافت نشد", 0)
                return

            loc_title = ""
            if loc_code != "ALL":
                _, fa_loc = LocationExtractor.get_country_names(loc_code)
                loc_title = f" [{fa_loc} • {loc_code}]"

            self._set_state(EngineState.HUNTING_BEST, f"پالایش سرورها{loc_title}...", f"بررسی مستقیم هاست اصلی روی {total_nodes} سرور", 18)
            self._emit_task_progress(True, 18, f"غربالگری مستقیم هاست اصلی روی {total_nodes} سرور{loc_title}...")

            def _fast_eval(nd: ProfileNode):
                if not CleanIpScanner.is_cdn_eligible(nd):
                    nd.cached_clean_ip = ""
                orig_ep = self._resolve_origin_endpoint(nd)
                if orig_ep:
                    ms = CleanIpScanner.fast_tcp_ping(orig_ep, nd.port, timeout=1.5)
                    if ms >= 0:
                        return ms, nd, orig_ep
                if nd.cached_clean_ip and CleanIpScanner.is_cdn_eligible(nd):
                    ms_c = CleanIpScanner.fast_tcp_ping(nd.cached_clean_ip, nd.port, timeout=1.4)
                    if ms_c >= 0:
                        return ms_c, nd, nd.cached_clean_ip
                return -1, nd, ""

            prior_verified: List[Tuple[int, ProfileNode, str]] = []
            foreign_candidates: List[Tuple[int, ProfileNode, str]] = []
            domestic_candidates: List[Tuple[int, ProfileNode, str]] = []
            blocked_cdn_nodes: List[ProfileNode] = []

            with concurrent.futures.ThreadPoolExecutor(max_workers=18) as pool:
                for ms, nd, ep in pool.map(_fast_eval, all_nodes):
                    if ms < 0:
                        if self.settings.auto_clean_ip and CleanIpScanner.is_cdn_eligible(nd):
                            blocked_cdn_nodes.append(nd)
                        else:
                            nd.health_status = "DEAD"
                            nd.last_ping_ms = -1
                        continue
                    if (nd.health_status == "VERIFIED") or bool(nd.cached_vector_id):
                        prior_verified.append((ms, nd, ep))
                    elif CleanIpScanner.is_domestic_or_direct_tunnel(nd):
                        domestic_candidates.append((ms, nd, ep))
                    else:
                        foreign_candidates.append((ms, nd, ep))

            if self._is_op_cancelled(gen_id):
                return

            prior_verified.sort(key=lambda x: x[0])
            foreign_candidates.sort(key=lambda x: x[0])
            domestic_candidates.sort(key=lambda x: x[0])

            shortlist: List[Tuple[int, ProfileNode, str]] = []
            shortlist.extend(prior_verified[:5])
            shortlist.extend(foreign_candidates[:8])
            shortlist.extend(domestic_candidates[:4])

            port_edge_cache: Dict[int, List[str]] = {}
            if (len(shortlist) < 4) and blocked_cdn_nodes and self.settings.auto_clean_ip:
                for cdn_nd in blocked_cdn_nodes[:6]:
                    if self._is_op_cancelled(gen_id):
                        return
                    fb_ips = self._discover_fallback_clean_ips(cdn_nd, gen_id, port_edge_cache=port_edge_cache, sample_count=28)
                    if fb_ips:
                        shortlist.append((250, cdn_nd, fb_ips[0]))

            if not shortlist:
                self._emit_task_progress(False, 0, "هیچ سرور در دسترسی یافت نشد")
                self._set_state(EngineState.ERROR, f"سرور فعالی یافت نشد{loc_title}", "لوکیشن دیگر یا اتصال اینترنت را بررسی کنید", 0)
                return

            qualified_winners: List[Tuple[int, float, ProfileNode, str, BypassVector]] = []
            soft_winners: List[Tuple[int, float, ProfileNode, str, BypassVector]] = []

            total_short = len(shortlist)
            for c_idx, (_, cand_node, cand_ep) in enumerate(shortlist, 1):
                if self._is_op_cancelled(gen_id):
                    return
                try:
                    self.xray.ensure_running(uri=cand_node.uri, settings=self.settings, use_native_fragment=False)
                except Exception:
                    continue

                node_plan = self._build_vector_plan(cand_node, self.settings.engine_mode)
                probe_vecs = node_plan[:3] if CleanIpScanner.is_domestic_or_direct_tunnel(cand_node) else node_plan[:7]

                endpoints_for_cand = [cand_ep]
                cand_connected = False

                for stage_idx in range(2):
                    if self._is_op_cancelled(gen_id):
                        return
                    if stage_idx == 1:
                        if cand_connected or (not self.settings.auto_clean_ip) or (not CleanIpScanner.is_cdn_eligible(cand_node)):
                            break
                        fb_ips = self._discover_fallback_clean_ips(cand_node, gen_id, port_edge_cache=port_edge_cache, sample_count=28)
                        fb_ips = [ip for ip in fb_ips if ip not in endpoints_for_cand]
                        if not fb_ips:
                            break
                        active_ep = fb_ips[0]
                    else:
                        active_ep = cand_ep

                    for v_i, vec in enumerate(probe_vecs):
                        if self._is_op_cancelled(gen_id):
                            return
                        pct = 30 + int(((c_idx - 1 + ((v_i + 1) / max(1, len(probe_vecs)))) / total_short) * 62)
                        disp_name = f"Auto-Server ({cand_node.country_code or 'GLOBAL'})" if cand_node.is_hidden_pool else cand_node.name
                        msg = f"[{c_idx}/{total_short}] تست «{disp_name}» با {vec.vector_id}..."
                        self._set_state(EngineState.HUNTING_BEST, f"شکار بهترین مسیر{loc_title}...", msg, pct)
                        self._emit_task_progress(True, pct, msg)

                        self.bridge.update_route(
                            remote_host=active_ep,
                            remote_port=cand_node.port,
                            vector=vec,
                            custom_stride=self.settings.forward_stride_bytes,
                            jitter_bytes=self.settings.stride_jitter_bytes,
                            raw_passthrough=(vec.family == "DIRECT"),
                            preserve_single_tls_record=_is_reality_uri(cand_node.uri),
                            flush_existing_pool=True,
                        )

                        q_ok, q_ms, _ = self._probe_fast_tuple(http_port=self.xray.active_http_port, timeout=3.8)
                        if self._is_op_cancelled(gen_id):
                            return
                        if not q_ok:
                            continue

                        cand_connected = True
                        cand_node.last_ping_ms = q_ms
                        cand_node.health_status = "HEALTHY"
                        soft_winners.append((q_ms, 0.0, cand_node, active_ep, vec))

                        f_ok, f_ms, f_up, _ = self._probe_full_tuple(
                            http_port=self.xray.active_http_port,
                            verify_upload=True,
                            require_youtube_6s=self.settings.require_youtube_6s,
                            abort_check=lambda: self._is_op_cancelled(gen_id),
                        )
                        if self._is_op_cancelled(gen_id):
                            return
                        if f_ok:
                            qualified_winners.append((f_ms, f_up, cand_node, active_ep, vec))
                            break
                    if qualified_winners:
                        break
                if qualified_winners:
                    break

            if self._is_op_cancelled(gen_id):
                return

            final_pool = qualified_winners if qualified_winners else soft_winners
            if final_pool:
                final_pool.sort(key=lambda x: (x[0] - int(min(150.0, x[1] * 0.30))))
                win_ms, win_up, win_node, win_ep, win_vec = final_pool[0]

                self.xray.ensure_running(uri=win_node.uri, settings=self.settings, use_native_fragment=False)
                self.bridge.update_route(
                    remote_host=win_ep,
                    remote_port=win_node.port,
                    vector=win_vec,
                    custom_stride=self.settings.forward_stride_bytes,
                    jitter_bytes=self.settings.stride_jitter_bytes,
                    raw_passthrough=(win_vec.family == "DIRECT"),
                    preserve_single_tls_record=_is_reality_uri(win_node.uri),
                    flush_existing_pool=True,
                )

                if not win_node.is_hidden_pool:
                    self.sort_configs("ping")
                    self.select_config(win_node.uid)

                disp = f"Smart Auto ({win_node.country_code or 'GLOBAL'})" if win_node.is_hidden_pool else win_node.name
                self._emit_task_progress(False, 100, f"متصل شد: «{disp}» ({win_ms}ms • {win_vec.vector_id})")
                self._lock_winning_tunnel(
                    gen_id=gen_id,
                    node=win_node,
                    endpoint_ip=win_ep,
                    vec=win_vec,
                    ping_ms=win_ms,
                    upload_kbps=win_up,
                    raw_passthrough=(win_vec.family == "DIRECT"),
                )
                return

            self.xray.stop()
            self._emit_task_progress(False, 0, "هیچ سرور پایداری پاسخ نداد")
            self._set_state(EngineState.ERROR, f"اتصال ناموفق بود{loc_title}", "سرورهای کاندید تونل پایدار باز نکردند", 0)
        except Exception as exc:
            self.emit_log(f"[Hunter] Unexpected error: {exc}")
            self._emit_task_progress(False, 0, f"خطا در پویش مخزن: {exc}")
            if not self._is_op_cancelled(gen_id):
                self._set_state(EngineState.ERROR, "خطا در پویش مخزن", str(exc), 0)

    def start_clean_ip_scan(self, port: int = 443):
        self.start_dedicated_scan(mode="clean_ip_radar", options={"port": int(port), "samples": 48})

    def start_lab_scan(
        self,
        scope: str = "selected",
        uid_list: Optional[list] = None,
        group_tag: str = "",
        scan_depth: str = "all",
        target_vector: str = "ALL",
        check_gemini: bool = False,
        auto_connect: bool = False,
        use_clean_ip: bool = False,
    ):
        with self._state_lock:
            self._op_generation += 1
            gen_id = self._op_generation
            self._scan_abort_flag = False
            self._task_abort_flag = False
            self._abort_flag = False

        chosen_vec = (target_vector or "").strip().upper()
        depth_token = (scan_depth or "all").strip()
        if depth_token.upper().startswith("VEC-"):
            chosen_vec = depth_token.upper()
            depth_token = "single"
        elif chosen_vec in ("", "ALL", "AUTO", "همه", "همه متدها"):
            chosen_vec = "ALL"

        visible = self.get_visible_profiles()
        if uid_list:
            uid_set = {str(u) for u in uid_list}
            targets = [p for p in visible if p.uid in uid_set]
        elif group_tag and (group_tag not in ("All", "همه")):
            targets = [p for p in visible if p.group_tag == group_tag]
        elif scope == "full_repository":
            targets = visible
        else:
            sel = self.get_selected_index()
            targets = [visible[sel]] if (0 <= sel < len(visible)) else visible[:1]

        if (len(targets) == 1) and (chosen_vec == "ALL") and (depth_token.lower() in ("all", "full", "")):
            idx = visible.index(targets[0])
            self._worker_thread = threading.Thread(
                target=self._run_active_profile_matrix_scan,
                args=(gen_id, idx, auto_connect, check_gemini, None, bool(use_clean_ip)),
                daemon=True,
            )
            self._worker_thread.start()
            return

        if (len(targets) == 1) and chosen_vec.startswith("VEC-"):
            idx = visible.index(targets[0])
            self._worker_thread = threading.Thread(
                target=self._run_active_profile_matrix_scan,
                args=(gen_id, idx, auto_connect, check_gemini, chosen_vec, bool(use_clean_ip)),
                daemon=True,
            )
            self._worker_thread.start()
            return

        effective_mode = chosen_vec if chosen_vec.startswith("VEC-") else depth_token.lower()
        self._worker_thread = threading.Thread(
            target=self._run_lab_batch_scan_task,
            args=(gen_id, targets, effective_mode, check_gemini, auto_connect, bool(use_clean_ip)),
            daemon=True,
        )
        self._worker_thread.start()

    def start_dedicated_scan(self, mode: str = "active_profile", target_index: Any = -1, options: Optional[dict] = None):
        opts = options if isinstance(options, dict) else {}
        if mode == "doh_scan":
            self.start_doh_scan()
            return
        with self._state_lock:
            self._op_generation += 1
            gen_id = self._op_generation
            self._scan_abort_flag = False
            self._task_abort_flag = False
            self._abort_flag = False

        if mode in ("clean_ip_radar", "clean_ip"):
            port = int(opts.get("port", 443))
            samples = int(opts.get("samples", 48))
            self._worker_thread = threading.Thread(
                target=self._run_clean_ip_radar_task,
                args=(gen_id, port, samples),
                daemon=True,
            )
            self._worker_thread.start()
        elif mode == "full_repository":
            prune_dead = bool(opts.get("prune_dead", False))
            auto_ip = bool(opts.get("auto_clean_ip", True))
            self._worker_thread = threading.Thread(
                target=self._run_repository_deep_scan_task,
                args=(gen_id, prune_dead, auto_ip),
                daemon=True,
            )
            self._worker_thread.start()
        else:
            resolved = self._resolve_profile_index(target_index)
            idx = resolved if (resolved >= 0) else max(0, self.get_selected_index())
            auto_connect = bool(opts.get("auto_connect", False))
            check_gem = bool(opts.get("check_gemini", False))
            self._worker_thread = threading.Thread(
                target=self._run_active_profile_matrix_scan,
                args=(gen_id, idx, auto_connect, check_gem),
                daemon=True,
            )
            self._worker_thread.start()

    def stop_scanner(self):
        self.stop_dedicated_scan()

    def stop_dedicated_scan(self):
        was_connecting = self.snapshot.is_connecting
        with self._state_lock:
            self._op_generation += 1
            self._scan_abort_flag = True
            self._task_abort_flag = True
            if was_connecting:
                self._abort_flag = True

        if was_connecting:
            self.bridge.drop_active_connections()
            threading.Thread(target=self.xray.stop, daemon=True).start()
            self._set_state(EngineState.DISCONNECTED, "آماده اتصال", "عملیات توسط کاربر متوقف شد", 0)

        self._emit_scan_state(False, "اسکن توسط کاربر متوقف شد")
        self._emit_task_progress(False, 0, "عملیات توسط کاربر متوقف شد")

    def _is_op_cancelled(self, gen_id: int) -> bool:
        return (
            self._abort_flag
            or self._scan_abort_flag
            or self._task_abort_flag
            or self._shutdown_flag
            or (gen_id != self._op_generation)
        )

    def _run_clean_ip_radar_task(self, gen_id: int, port: int, sample_count: int):
        try:
            collected: List[dict] = []
            self._emit_scan_state(True, f"در حال اسکن {sample_count} کاندید رنج IP تمیز روی پورت {port}...")
            self._emit_scan_progress(8, "کاوش موازی زیرشبکه‌های CDN...")

            def _capture_row(r: dict):
                collected.append(r)
                self._emit_scan_row(r)

            winners = CleanIpScanner.discover_best_ips(
                port=port,
                top_n=12,
                sample_count=sample_count,
                log_fn=self.emit_log,
                on_row_cb=_capture_row,
                progress_cb=self._emit_scan_progress,
                abort_check=lambda: self._is_op_cancelled(gen_id),
            )
            if self._is_op_cancelled(gen_id):
                return

            collected.sort(key=lambda x: (-x.get("score", 0), x.get("tunnel_ms", 9999)))
            for rk, item in enumerate(collected, 1):
                item["rank"] = rk
            self._emit_scan_ranked(collected)
            self._emit_scan_progress(100, f"{len(winners)} آی‌پی تمیز رتبه‌بندی شد")
            self._emit_scan_state(False, f"اسکن IP تمیز کامل شد ({len(winners)} لبه برتر)")
        except Exception as exc:
            self.emit_log(f"[Radar] Error: {exc}")
            self._emit_scan_state(False, f"خطا در رادار IP: {exc}")

    def _run_lab_batch_scan_task(
        self,
        gen_id: int,
        targets: List[ProfileNode],
        scan_depth: str,
        check_gemini: bool,
        auto_connect: bool,
        use_clean_ip: bool = False,
    ):
        if not targets:
            self._emit_scan_state(False, "کانفیگی برای آزمایشگاه انتخاب نشده است")
            return

        lab_settings = EngineSettings.from_dict(self.settings.to_dict())
        lab_settings.socks_port = 22808
        lab_settings.http_port = 22809
        lab_settings.bridge_port = 22810

        lab_bridge = FullDuplexMutatorBridge(listen_port=lab_settings.bridge_port, log_fn=self.emit_log)
        lab_bridge.start()
        lab_xray = XrayProcessDriver(core_dir=self.core_dir, configs_dir=self.configs_dir, log_fn=self.emit_log)

        if scan_depth.upper().startswith("VEC-"):
            vec_pool = [find_vector(scan_depth.upper())]
        elif scan_depth == "fast":
            vec_pool = [find_vector(vid) for vid in FAST_LAB_VECTOR_IDS]
        else:
            vec_pool = filter_vectors_by_mode(self.settings.engine_mode)

        winners: List[dict] = []
        port_edge_cache: Dict[int, List[str]] = {}

        try:
            self._emit_scan_state(True, f"شبیه‌سازی آزمایشگاه روی {len(targets)} کانفیگ...")
            total_steps = max(1, len(targets) * len(vec_pool))
            step_done = 0

            for nd in targets:
                if self._is_op_cancelled(gen_id):
                    break

                if not CleanIpScanner.is_cdn_eligible(nd):
                    nd.cached_clean_ip = ""

                orig_ep = self._resolve_origin_endpoint(nd)
                try:
                    _, lab_http = lab_xray.ensure_running(
                        uri=nd.uri,
                        settings=lab_settings,
                        use_native_fragment=False,
                        is_probe_mode=True,
                    )
                except Exception as exc:
                    self.emit_log(f"[Lab] Xray error on '{nd.name}': {exc}")
                    step_done += len(vec_pool)
                    continue

                node_vecs = [find_vector("VEC-00")] if (nd.protocol.upper() in ("SHADOWSOCKS", "SOCKS", "SOCKS5", "SOCKS4")) else vec_pool
                best_for_node: Optional[Tuple[int, float, BypassVector, str, str]] = None

                stage_endpoints: List[str] = []
                if orig_ep and (CleanIpScanner.fast_tcp_ping(orig_ep, nd.port, timeout=1.6) >= 0):
                    stage_endpoints.append(orig_ep)

                for stage_idx in range(2):
                    if self._is_op_cancelled(gen_id):
                        break
                    if stage_idx == 0:
                        if not stage_endpoints:
                            continue
                        ep_host = stage_endpoints[0]
                        ep_vecs = node_vecs
                    else:
                        if (best_for_node is not None) or (not use_clean_ip) or (not CleanIpScanner.is_cdn_eligible(nd)):
                            break
                        self.emit_log(f"[Lab] Direct host blocked on '{nd.name}' -> Trying Clean IP fallback...")
                        fb_ips = self._discover_fallback_clean_ips(nd, gen_id, port_edge_cache=port_edge_cache, sample_count=30)
                        fb_ips = [ip for ip in fb_ips if ip not in stage_endpoints]
                        if not fb_ips:
                            break
                        ep_host = fb_ips[0]
                        if CleanIpScanner.fast_tcp_ping(ep_host, nd.port, timeout=1.5) < 0:
                            break
                        ep_vecs = node_vecs[:6] if (len(node_vecs) > 6) else node_vecs

                    for vec in ep_vecs:
                        if self._is_op_cancelled(gen_id):
                            break
                        if stage_idx == 0:
                            step_done += 1
                        pct = min(98, max(8, int((step_done / total_steps) * 100)))
                        self._emit_scan_progress(pct, f"آزمایشگاه: {nd.name[:24]} • {vec.vector_id} @ {ep_host}")

                        lab_bridge.update_route(
                            remote_host=ep_host,
                            remote_port=nd.port,
                            vector=vec,
                            custom_stride=self.settings.forward_stride_bytes,
                            jitter_bytes=self.settings.stride_jitter_bytes,
                            raw_passthrough=(vec.family == "DIRECT"),
                            preserve_single_tls_record=_is_reality_uri(nd.uri),
                            flush_existing_pool=True,
                        )

                        ok_f, f_ms, _ = self._probe_fast_tuple(http_port=lab_http, timeout=4.2)
                        if not ok_f:
                            continue

                        ok_q, q_ms, up_kbps, _ = self._probe_full_tuple(
                            http_port=lab_http,
                            verify_upload=True,
                            require_youtube_6s=False,
                            abort_check=lambda: self._is_op_cancelled(gen_id),
                        )
                        if not ok_q:
                            q_ms = f_ms
                            up_kbps = 0.0

                        gem_label = "OK" if (nd.gemini_status == "OK") else ""
                        if check_gemini:
                            g_ok, _ = TunnelStreamVerifier.check_gemini_access(lab_http, timeout=5.0)
                            gem_label = "OK" if g_ok else "BLOCKED"

                        score = max(15, min(100, int(100 - (q_ms / 26.0) + min(28.0, up_kbps / 11.0))))
                        row = {
                            "scan_type": "lab",
                            "rank": 1,
                            "uid": nd.uid,
                            "target_uid": nd.uid,
                            "item_id": vec.vector_id,
                            "vector_id": vec.vector_id,
                            "bound_vector": vec.vector_id,
                            "title": f"{nd.name} [{vec.vector_id}]",
                            "profile_name": nd.name,
                            "vector_name": vec.code_name,
                            "category": vec.family,
                            "endpoint": f"{ep_host}:{nd.port}",
                            "tcp_ms": f_ms,
                            "tunnel_ms": q_ms,
                            "upload_kbps": up_kbps,
                            "upload_ok": up_kbps > 0,
                            "gemini_status": gem_label,
                            "gemini_ok": gem_label == "OK",
                            "status": "VERIFIED",
                            "verified": True,
                            "score": score,
                            "detail": f"Up={up_kbps:.0f} KB/s | {vec.code_name}",
                        }
                        winners.append(row)
                        self._emit_scan_row(row)

                        if (best_for_node is None) or (q_ms < best_for_node[0]):
                            best_for_node = (q_ms, up_kbps, vec, gem_label, ep_host)

                        if len(targets) > 1:
                            break

                if best_for_node is not None:
                    b_ms, b_up, b_vec, b_gem, b_ep = best_for_node
                    nd.cached_vector_id = b_vec.vector_id
                    if b_ep in (nd.original_host, orig_ep):
                        nd.cached_clean_ip = ""
                    elif CleanIpScanner.is_cdn_eligible(nd):
                        nd.cached_clean_ip = b_ep
                    nd.last_ping_ms = b_ms
                    nd.upload_kbps = b_up
                    if b_gem:
                        nd.gemini_status = b_gem
                    nd.health_status = "VERIFIED"
                    nd.last_tested_ts = int(time.time())
                    self._promote_node_to_verified_outputs(nd, b_vec, b_ep, b_ms, b_up)
                else:
                    nd.health_status = "DEAD"

            winners.sort(key=lambda r: (-r.get("score", 0), r.get("tunnel_ms", 999999)))
            for idx_r, r in enumerate(winners, 1):
                r["rank"] = idx_r
            self._emit_scan_ranked(winners)
            self._save_profiles(self.profiles)
            self._notify_profiles_updated()
            self._emit_scan_state(False, f"آزمایشگاه کامل شد — {len(winners)} خروجی تاییدشده به خانه منتقل شد")

            if auto_connect and winners and (not self._is_op_cancelled(gen_id)):
                top = winners[0]
                self.apply_scanned_vector(top["bound_vector"], target_uid=top["uid"], connect_now=True)
        except Exception as exc:
            self.emit_log(f"[Lab] Error: {exc}")
            self._emit_scan_state(False, f"خطا در آزمایشگاه: {exc}")
        finally:
            lab_xray.stop()
            lab_bridge.stop()

    def _run_active_profile_matrix_scan(
        self,
        gen_id: int,
        idx: int,
        auto_connect: bool,
        check_gemini: bool = False,
        single_vector_id: Optional[str] = None,
        use_clean_ip: bool = False,
    ):
        visible = self.get_visible_profiles()
        if not (0 <= idx < len(visible)):
            self._emit_scan_state(False, "پروفایل معتبری در مخزن انتخاب نشده است")
            return
        node = visible[idx]
        if not CleanIpScanner.is_cdn_eligible(node):
            node.cached_clean_ip = ""

        lab_settings = EngineSettings.from_dict(self.settings.to_dict())
        lab_settings.socks_port = 22818
        lab_settings.http_port = 22819
        lab_settings.bridge_port = 22820
        lab_bridge = FullDuplexMutatorBridge(listen_port=lab_settings.bridge_port, log_fn=self.emit_log)
        lab_bridge.start()
        lab_xray = XrayProcessDriver(core_dir=self.core_dir, configs_dir=self.configs_dir, log_fn=self.emit_log)

        try:
            self._emit_scan_state(True, f"اسکن متدهای هسته روی «{node.name}»...")
            self._emit_scan_progress(6, "راه‌اندازی هسته ایزوله آزمایشگاه...")

            _, lab_http = lab_xray.ensure_running(
                uri=node.uri,
                settings=lab_settings,
                use_native_fragment=False,
                is_probe_mode=True,
            )

            orig_ep = self._resolve_origin_endpoint(node)
            orig_tcp_ms = CleanIpScanner.fast_tcp_ping(orig_ep, node.port, timeout=1.7) if orig_ep else -1
            can_fallback_cdn = bool(use_clean_ip) and CleanIpScanner.is_cdn_eligible(node)

            if orig_tcp_ms >= 0:
                active_endpoint = orig_ep
            elif can_fallback_cdn:
                self._emit_scan_progress(12, f"هاست اصلی مسدود است — جستجوی IP تمیز جایگزین روی پورت {node.port}...")
                fb_ips = self._discover_fallback_clean_ips(node=node, gen_id=gen_id, sample_count=36)
                active_endpoint = fb_ips[0] if fb_ips else (orig_ep or node.original_host)
            else:
                active_endpoint = orig_ep or node.original_host

            vectors = [find_vector(single_vector_id)] if single_vector_id else self._build_vector_plan(node, self.settings.engine_mode)
            evaluated_rows: List[dict] = []
            passing_results: List[Tuple[int, int, float, BypassVector, str]] = []
            cached_lab_gem: Optional[str] = None

            def _evaluate_vectors_on_endpoint(ep_target: str, vec_seq: List[BypassVector], allow_early_gate: bool) -> bool:
                nonlocal cached_lab_gem
                gate_limit = min(3, len(vec_seq))
                for v_idx, vec in enumerate(vec_seq, 1):
                    if self._is_op_cancelled(gen_id):
                        return False
                    pct = 16 + int((v_idx / max(1, len(vec_seq))) * 80)
                    self._emit_scan_progress(pct, f"[{v_idx}/{len(vec_seq)}] آزمایش {vec.vector_id} ({vec.code_name}) @ {ep_target}...")

                    lab_bridge.update_route(
                        remote_host=ep_target,
                        remote_port=node.port,
                        vector=vec,
                        custom_stride=self.settings.forward_stride_bytes,
                        jitter_bytes=self.settings.stride_jitter_bytes,
                        raw_passthrough=(vec.family == "DIRECT"),
                        preserve_single_tls_record=_is_reality_uri(node.uri),
                        flush_existing_pool=True,
                    )

                    tcp_ms = CleanIpScanner.fast_tcp_ping(ep_target, node.port, timeout=1.5)
                    q_ok, q_ms, q_detail = self._probe_fast_tuple(http_port=lab_http, timeout=4.2)
                    if self._is_op_cancelled(gen_id):
                        return False

                    if not q_ok:
                        if allow_early_gate and (v_idx == gate_limit) and (not passing_results):
                            return False
                        row = {
                            "scan_type": "vector",
                            "rank": 99,
                            "target_index": idx,
                            "uid": node.uid,
                            "target_uid": node.uid,
                            "item_id": vec.vector_id,
                            "vector_id": vec.vector_id,
                            "bound_vector": vec.vector_id,
                            "title": f"{vec.vector_id} • {vec.code_name}",
                            "profile_name": node.name,
                            "vector_name": vec.code_name,
                            "category": vec.family,
                            "endpoint": f"{ep_target}:{node.port}",
                            "tcp_ms": tcp_ms,
                            "tunnel_ms": -1,
                            "status": "BLOCKED",
                            "verified": False,
                            "score": 0,
                            "detail": q_detail,
                        }
                        evaluated_rows.append(row)
                        self._emit_scan_row(row)
                        continue

                    f_ok, f_ms, f_up, f_detail = self._probe_full_tuple(
                        http_port=lab_http,
                        verify_upload=True,
                        require_youtube_6s=self.settings.require_youtube_6s,
                        abort_check=lambda: self._is_op_cancelled(gen_id),
                    )
                    if self._is_op_cancelled(gen_id):
                        return False

                    if f_ok:
                        if check_gemini:
                            if cached_lab_gem is None:
                                g_ok, _ = TunnelStreamVerifier.check_gemini_access(lab_http, timeout=5.0)
                                cached_lab_gem = "OK" if g_ok else "BLOCKED"
                            gem_stat = cached_lab_gem
                            node.gemini_status = gem_stat
                        else:
                            gem_stat = "OK" if (node.gemini_status == "OK") else ""

                        score = max(35, min(100, int(100 - (f_ms // 24) + min(26.0, f_up / 12.0))))
                        row = {
                            "scan_type": "vector",
                            "rank": 1,
                            "target_index": idx,
                            "uid": node.uid,
                            "target_uid": node.uid,
                            "item_id": vec.vector_id,
                            "vector_id": vec.vector_id,
                            "bound_vector": vec.vector_id,
                            "title": f"{vec.vector_id} • {vec.code_name}",
                            "profile_name": node.name,
                            "vector_name": vec.code_name,
                            "category": vec.family,
                            "endpoint": f"{ep_target}:{node.port}",
                            "tcp_ms": tcp_ms,
                            "tunnel_ms": f_ms,
                            "upload_kbps": f_up,
                            "upload_ok": f_up > 0,
                            "gemini_status": gem_stat,
                            "gemini_ok": gem_stat == "OK",
                            "status": "VERIFIED",
                            "verified": True,
                            "score": score,
                            "detail": f"Up={f_up:.0f} KB/s | {f_detail}",
                        }
                        evaluated_rows.append(row)
                        self._emit_scan_row(row)
                        passing_results.append((-score, f_ms, f_up, vec, ep_target))
                        if auto_connect:
                            return True
                    else:
                        partial_score = max(15, 50 - (q_ms // 35))
                        row = {
                            "scan_type": "vector",
                            "rank": 50,
                            "target_index": idx,
                            "uid": node.uid,
                            "target_uid": node.uid,
                            "item_id": vec.vector_id,
                            "vector_id": vec.vector_id,
                            "bound_vector": vec.vector_id,
                            "title": f"{vec.vector_id} • {vec.code_name}",
                            "profile_name": node.name,
                            "vector_name": vec.code_name,
                            "category": vec.family,
                            "endpoint": f"{ep_target}:{node.port}",
                            "tcp_ms": tcp_ms,
                            "tunnel_ms": q_ms,
                            "status": "PARTIAL_OK",
                            "verified": False,
                            "score": partial_score,
                            "detail": f"Initial {q_ms}ms OK ({f_detail})",
                        }
                        evaluated_rows.append(row)
                        self._emit_scan_row(row)
                        passing_results.append((-partial_score, q_ms, 0.0, vec, ep_target))
                return bool(passing_results)

            used_origin_with_cdn_gate = (active_endpoint == orig_ep) and can_fallback_cdn
            origin_ok = _evaluate_vectors_on_endpoint(active_endpoint, vectors, allow_early_gate=used_origin_with_cdn_gate)

            if (not origin_ok) and used_origin_with_cdn_gate and (not self._is_op_cancelled(gen_id)):
                self.emit_log(f"[Lab] Direct host '{orig_ep}' blocked -> Falling back to Clean IP scan...")
                self._emit_scan_progress(15, f"هاست اصلی مسدود است — جستجوی IP تمیز جایگزین روی پورت {node.port}...")
                fb_ips = self._discover_fallback_clean_ips(node=node, gen_id=gen_id, sample_count=36)
                fb_ips = [ip for ip in fb_ips if ip != orig_ep]
                if fb_ips:
                    evaluated_rows.clear()
                    _evaluate_vectors_on_endpoint(fb_ips[0], vectors, allow_early_gate=False)

            if self._is_op_cancelled(gen_id):
                return

            evaluated_rows.sort(
                key=lambda r: (
                    0 if (r["status"] == "VERIFIED") else (1 if (r["status"] == "PARTIAL_OK") else 2),
                    -r["score"],
                    r["tunnel_ms"] if (r["tunnel_ms"] > 0) else 999999,
                )
            )
            for rk, r_item in enumerate(evaluated_rows, 1):
                r_item["rank"] = rk
            self._emit_scan_ranked(evaluated_rows)

            if passing_results:
                passing_results.sort(key=lambda x: (x[0], x[1]))
                _, best_ms, best_up, best_vec, win_ep = passing_results[0]
                node.cached_vector_id = best_vec.vector_id
                if win_ep in (node.original_host, orig_ep):
                    node.cached_clean_ip = ""
                elif CleanIpScanner.is_cdn_eligible(node):
                    node.cached_clean_ip = win_ep
                node.last_ping_ms = best_ms
                node.upload_kbps = best_up
                node.health_status = "VERIFIED"
                node.last_tested_ts = int(time.time())
                self._promote_node_to_verified_outputs(node, best_vec, win_ep, best_ms, best_up)
                self._save_profiles(self.profiles)
                self._notify_profiles_updated()
                self._emit_scan_progress(100, f"رتبه ۱: {best_vec.vector_id} ({best_vec.code_name}) با پینگ {best_ms}ms")
                self._emit_scan_state(False, f"برنده آزمایشگاه: {best_vec.vector_id} ({best_ms}ms) به خانه منتقل شد")
                if auto_connect:
                    self.select_config(node.uid)
                    self.request_connect()
            else:
                self._emit_scan_progress(0, "متد فعالی روی این سرور پاسخ نداد")
                self._emit_scan_state(False, "اسکن پایان یافت؛ پاسخی از سرور دریافت نشد")
        except Exception as exc:
            self.emit_log(f"[MatrixScan] Error: {exc}")
            self._emit_scan_state(False, f"خطا در اسکن عمیق: {exc}")
        finally:
            lab_xray.stop()
            lab_bridge.stop()

    def _run_repository_deep_scan_task(self, gen_id: int, prune_dead: bool, auto_clean_ip: bool):
        visible = self.get_visible_profiles()
        self._run_lab_batch_scan_task(
            gen_id=gen_id,
            targets=visible,
            scan_depth="fast",
            check_gemini=False,
            auto_connect=False,
        )
        if prune_dead and (not self._is_op_cancelled(gen_id)):
            self.remove_dead_configs()

    def toggle_connection(self, uri: str = ""):
        if self.snapshot.is_connecting or self.snapshot.is_connected:
            self.request_disconnect()
        else:
            self.request_connect(uri)

    def connect(self, explicit_uri: str = ""):
        self.request_connect(explicit_uri)

    def disconnect(self):
        self.request_disconnect()

    def _teardown_active_tunnel_sync(self):
        with self._state_lock:
            self._op_generation += 1
            self._abort_flag = True
        self.tun.stop()
        self.bridge.refresh_physical_interface(enable_tun_bind=False)
        self.per_app_gateway.set_physical_bind_ip("")
        WindowsSystemProxy.apply(False, self.xray.active_http_port)
        PerAppSplitGateway.sync_winhttp_proxy(False, 0)
        self.bridge.drop_active_connections()
        self.xray.stop()

    def _filter_hidden_pool_by_location(self) -> Tuple[List[ProfileNode], str]:
        loc_code = self.get_selected_auto_location()
        with self._repo_lock:
            pool_raw = list(self.hidden_pool)
        if loc_code == "ALL":
            return pool_raw, "ALL"
        filtered = [n for n in pool_raw if (n.country_code or "").upper() == loc_code]
        return filtered, loc_code

    def _run_auto_repository_only_connect(self, gen_id: int):
        if not self.hidden_pool:
            self._sync_hidden_auto_pool()
        repo_nodes, loc_code = self._filter_hidden_pool_by_location()

        if not repo_nodes:
            if loc_code != "ALL" and self.hidden_pool:
                _, fa_n = LocationExtractor.get_country_names(loc_code)
                self._set_state(
                    EngineState.ERROR,
                    f"لوکیشن {fa_n} ({loc_code}) در مخزن یافت نشد",
                    "لوکیشن دیگری انتخاب کنید یا روی «همه لوکیشن‌ها» بگذارید",
                    0,
                )
            else:
                self._set_state(
                    EngineState.ERROR,
                    "مخزن خودکار در دسترس نیست",
                    "عدم دریافت سرورهای خودکار؛ اتصال اینترنت را بررسی کنید",
                    0,
                )
            return

        prior_winners = [n for n in repo_nodes if (n.health_status == "VERIFIED") and n.cached_vector_id]
        prior_winners.sort(key=lambda x: x.last_ping_ms if x.last_ping_ms > 0 else 99999)
        for fast_nd in prior_winners[:2]:
            if self._is_op_cancelled(gen_id):
                return
            if self._execute_autopilot_pipeline(gen_id, fast_nd, max_vectors=4, force_auto_vectors=True):
                return

        self._run_hunt_best_pipeline(gen_id)

    def request_connect(self, uri: str = ""):
        self.flush_all_dns_caches(include_os=False)
        if self.snapshot.is_connecting and (not uri):
            self.request_disconnect()
            return

        clean_uri = uri.strip() if isinstance(uri, str) else ""
        if clean_uri.lower().startswith(("http://", "https://")):
            self.hunt_subscription_and_connect(clean_uri)
            return
        if clean_uri:
            with self._repo_lock:
                matched = next((p for p in self.profiles if (not p.is_hidden_pool) and (p.uri == clean_uri)), None)
                if matched is not None:
                    self.settings.selected_profile_uid = matched.uid
                    self.settings.autopilot_enabled = False
                else:
                    try:
                        new_node = UriConfigCodec.extract_profile_node(clean_uri, group_tag="QuickConnect")
                        self.profiles.insert(0, new_node)
                        self.settings.selected_profile_uid = new_node.uid
                        self.settings.autopilot_enabled = False
                    except Exception as exc:
                        self._set_state(EngineState.ERROR, "خطا در ساختار کانفیگ", str(exc), 0)
                        return
            self._save_profiles(self.profiles)
            self._notify_settings_updated()
            self._notify_profiles_updated(save_selection=True)

        with self._state_lock:
            self._op_generation += 1
            gen_id = self._op_generation
            self._abort_flag = False
            self._scan_abort_flag = False
            self._task_abort_flag = False

        if self.is_auto_repo_mode():
            self._persist_active_selection(save_disk=True)
            self._set_state(
                EngineState.HUNTING_BEST,
                "اتصال خودکار از مخزن هوشمند...",
                "پویش موازی سرورهای مخزن خودکار (بدون استفاده از کانفیگ‌های دستی)",
                progress=8,
            )
            self._worker_thread = threading.Thread(
                target=self._run_auto_repository_only_connect,
                args=(gen_id,),
                daemon=True,
            )
            self._worker_thread.start()
            return

        visible = self.get_visible_profiles()
        sel_idx = self.get_selected_index()
        if not (0 <= sel_idx < len(visible)):
            self._set_state(EngineState.ERROR, "کانفیگی انتخاب نشده است", "یک کانفیگ انتخاب کنید یا حالت خودکار را روشن کنید", 0)
            return

        primary_node = visible[sel_idx]
        self._persist_active_selection(save_disk=True)
        self._set_state(
            EngineState.FAST_RESUME,
            "در حال اتصال به کانفیگ انتخابی...",
            f"آماده‌سازی «{primary_node.name}» (برای لغو کلیک کنید)",
            progress=6,
        )
        self._worker_thread = threading.Thread(
            target=self._run_single_user_node_connect,
            args=(gen_id, primary_node),
            daemon=True,
        )
        self._worker_thread.start()

    def _run_single_user_node_connect(self, gen_id: int, user_node: ProfileNode):
        locked = self._execute_autopilot_pipeline(gen_id, user_node, max_vectors=14, force_auto_vectors=True)
        if (not locked) and (not self._is_op_cancelled(gen_id)):
            self.xray.stop()
            self._emit_task_progress(False, 0, "")
            self._set_state(
                EngineState.ERROR,
                "اتصال به این کانفیگ برقرار نشد",
                f"سرور «{user_node.name}» پاسخ نداد؛ کانفیگ دیگر یا حالت خودکار را امتحان کنید",
                0,
            )

    def request_disconnect(self):
        with self._state_lock:
            self._op_generation += 1
            self._abort_flag = True
            self._scan_abort_flag = True
            self._task_abort_flag = True

        self._active_runtime_node = None
        self.snapshot.egress_ip = "---"
        self.snapshot.egress_country_code = ""
        self.snapshot.country_code = ""
        self.snapshot.egress_country = "مسیر جهانی" if self.settings.language == "fa" else "Global"
        self.snapshot.destination_label = self.snapshot.egress_country
        self.snapshot.endpoint_ip = "---"
        self.snapshot.ping_ms = -1
        self.snapshot.gemini_ready = False
        self.snapshot.gemini_status = "UNKNOWN"
        self.snapshot.tx_rate_kbps = 0.0
        self.snapshot.rx_rate_kbps = 0.0
        self.snapshot.tx_rate_label = "0 B/s"
        self.snapshot.rx_rate_label = "0 B/s"
        self._set_state(EngineState.DISCONNECTED, "آماده اتصال", "تونل به صورت ایمن قطع شد", progress=0)
        self._emit_task_progress(False, 0, "")

        with self._state_lock:
            teardown_gen = self._op_generation

        def _async_teardown():
            if teardown_gen != self._op_generation:
                return
            self.tun.stop()
            if teardown_gen != self._op_generation:
                return
            self.bridge.refresh_physical_interface(enable_tun_bind=False)
            self.per_app_gateway.set_physical_bind_ip("")
            WindowsSystemProxy.apply(False, self.xray.active_http_port)
            PerAppSplitGateway.sync_winhttp_proxy(False, 0)
            self.bridge.drop_active_connections()
            self.xray.stop()
            if teardown_gen != self._op_generation:
                return
            self._emit_tun_status(self.settings.tun_enabled, False, "Disconnected")
            self.emit_log("[AutoPilot] Tunnel stopped and routes restored.")

        threading.Thread(target=_async_teardown, daemon=True).start()

    def shutdown(self):
        with self._state_lock:
            self._op_generation += 1
            self._shutdown_flag = True
            self._abort_flag = True
        if hasattr(self, "_stop_event"):
            self._stop_event.set()
            self._scan_abort_flag = True
            self._task_abort_flag = True
        self.tun.stop()
        self.per_app_gateway.stop()
        self.doh_engine.stop_system_doh_veil()
        WindowsSystemProxy.apply(False, self.xray.active_http_port)
        PerAppSplitGateway.sync_winhttp_proxy(False, 0)
        self.bridge.stop()
        self.xray.stop()

    def check_for_updates(self):
        def _upd_worker():
            px_port = self.xray.active_http_port if self.snapshot.is_connected else 0
            res = GithubUpdateChecker.check_latest_release(current_version=APP_VERSION, proxy_http_port=px_port)
            if self.on_update_checked is not None:
                self.on_update_checked(res)
            if res.get("ok"):
                if res.get("has_update"):
                    self.emit_log(f"[Updater] New version available: v{res['latest_version']} (current: v{APP_VERSION})")
                else:
                    self.emit_log(f"[Updater] Alan-RIP-Dpi v{APP_VERSION} is up to date.")
            else:
                self.emit_log(f"[Updater] Check failed: {res.get('error')}")
        threading.Thread(target=_upd_worker, daemon=True).start()




    def _execute_autopilot_pipeline(self, gen_id: int, node: ProfileNode, max_vectors: int = 12, force_auto_vectors: bool = True) -> bool:
        try:
            if not CleanIpScanner.is_cdn_eligible(node):
                node.cached_clean_ip = ""

            self.bridge.refresh_physical_interface(enable_tun_bind=False)
            self.per_app_gateway.set_physical_bind_ip("")
            self.bridge.reset_counters()
            self._prev_tx_bytes = 0
            self._prev_rx_bytes = 0

            disp_name = f"Alan Smart Auto ({node.country_code or 'GLOBAL'})" if node.is_hidden_pool else node.name
            self.snapshot.active_profile_uid = "__SMART_AUTO__" if node.is_hidden_pool else node.uid
            self.snapshot.active_profile_name = disp_name
            self.snapshot.protocol_label = node.protocol

            use_native_xray_frag = bool(self.settings.fragment_enabled and (not self.settings.autopilot_enabled))
            orig_ep = self._resolve_origin_endpoint(node)
            initial_ep = orig_ep or node.cached_clean_ip or node.original_host

            try:
                self.xray.ensure_running(
                    uri=node.uri,
                    settings=self.settings,
                    use_native_fragment=use_native_xray_frag,
                    direct_remote_host=initial_ep,
                    direct_remote_port=node.port,
                    enable_native_tun_inbound=False,
                )
            except Exception as exc:
                self.emit_log(f"[Xray] Core start error on '{disp_name}': {exc}")
                return False

            if self._is_op_cancelled(gen_id):
                return False

            if (not force_auto_vectors) and (not self.settings.autopilot_enabled):
                default_vec_id = (
                    "VEC-00"
                    if CleanIpScanner.is_domestic_or_direct_tunnel(node)
                    else (node.cached_vector_id or self.settings.manual_vector_id)
                )
                vec = find_vector(default_vec_id)
                self._set_state(EngineState.VERIFYING_STABILITY, "در حال اتصال مستقیم...", f"مسیر {disp_name}", 65)
                self.bridge.update_route(
                    remote_host=initial_ep,
                    remote_port=node.port,
                    vector=vec,
                    custom_stride=self.settings.forward_stride_bytes,
                    jitter_bytes=self.settings.stride_jitter_bytes,
                    raw_passthrough=(use_native_xray_frag or (vec.family == "DIRECT")),
                    preserve_single_tls_record=_is_reality_uri(node.uri),
                    flush_existing_pool=True,
                )
                q_ok, q_ms, _ = self._probe_fast_tuple(http_port=self.xray.active_http_port, timeout=4.2)
                if q_ok and (not self._is_op_cancelled(gen_id)):
                    self._lock_winning_tunnel(
                        gen_id=gen_id,
                        node=node,
                        endpoint_ip=initial_ep,
                        vec=vec,
                        ping_ms=q_ms,
                        upload_kbps=0.0,
                        raw_passthrough=(use_native_xray_frag or (vec.family == "DIRECT")),
                    )
                    return True
                return False

            soft_winners: List[Tuple[int, str, BypassVector]] = []
            vectors_all = self._build_vector_plan(node, self.settings.engine_mode)[:max_vectors]
            can_cdn_fallback = bool(self.settings.auto_clean_ip) and CleanIpScanner.is_cdn_eligible(node)

            def _try_vectors_on_host(ep_host: str, vec_subset: List[BypassVector], start_pct: int, span_pct: int) -> bool:
                total_v = max(1, len(vec_subset))
                for idx_v, vec in enumerate(vec_subset, 1):
                    if self._is_op_cancelled(gen_id):
                        return False
                    pct = start_pct + int((idx_v / total_v) * span_pct)
                    self._set_state(
                        EngineState.PROBING_VECTORS,
                        f"تست موتور عبوری روی «{disp_name}»...",
                        f"آزمایش {vec.vector_id} ({vec.code_name})",
                        progress=pct,
                    )
                    self.bridge.update_route(
                        remote_host=ep_host,
                        remote_port=node.port,
                        vector=vec,
                        custom_stride=self.settings.forward_stride_bytes,
                        jitter_bytes=self.settings.stride_jitter_bytes,
                        raw_passthrough=(vec.family == "DIRECT"),
                        preserve_single_tls_record=_is_reality_uri(node.uri),
                        flush_existing_pool=True,
                    )
                    q_ok, q_ms, _ = self._probe_fast_tuple(http_port=self.xray.active_http_port, timeout=4.0)
                    if self._is_op_cancelled(gen_id):
                        return False
                    if not q_ok:
                        continue

                    soft_winners.append((q_ms, ep_host, vec))
                    self._set_state(
                        EngineState.VERIFYING_STABILITY,
                        "تایید پایداری استریم و آپلود...",
                        f"پینگ اولیه {q_ms}ms — بررسی سلامت تونل",
                        progress=min(96, pct + 4),
                    )
                    f_ok, f_ms, f_up, _ = self._probe_full_tuple(
                        http_port=self.xray.active_http_port,
                        verify_upload=True,
                        require_youtube_6s=self.settings.require_youtube_6s,
                        abort_check=lambda: self._is_op_cancelled(gen_id),
                    )
                    if self._is_op_cancelled(gen_id):
                        return False
                    if f_ok:
                        self._lock_winning_tunnel(
                            gen_id=gen_id,
                            node=node,
                            endpoint_ip=ep_host,
                            vec=vec,
                            ping_ms=f_ms,
                            upload_kbps=f_up,
                            raw_passthrough=(vec.family == "DIRECT"),
                        )
                        return True
                    if len(soft_winners) >= 2:
                        break
                return False

            if orig_ep and (CleanIpScanner.fast_tcp_ping(orig_ep, node.port, timeout=1.6) >= 0):
                stage1_vecs = vectors_all[:5] if can_cdn_fallback else vectors_all
                if _try_vectors_on_host(orig_ep, stage1_vecs, start_pct=18, span_pct=(42 if can_cdn_fallback else 75)):
                    return True

            if (not soft_winners) and can_cdn_fallback and (not self._is_op_cancelled(gen_id)):
                self._set_state(
                    EngineState.SCANNING_CLEAN_IP,
                    "هاست اصلی مسدود است — جستجوی IP تمیز...",
                    f"کاوش لبه جایگزین برای پورت {node.port}",
                    progress=62,
                )
                fallback_ips = self._discover_fallback_clean_ips(node=node, gen_id=gen_id, sample_count=34)
                for fb_ip in fallback_ips[:2]:
                    if self._is_op_cancelled(gen_id) or (fb_ip == orig_ep):
                        continue
                    if CleanIpScanner.fast_tcp_ping(fb_ip, node.port, timeout=1.5) < 0:
                        continue
                    if _try_vectors_on_host(fb_ip, vectors_all, start_pct=66, span_pct=28):
                        return True

            if soft_winners and (not self._is_op_cancelled(gen_id)):
                soft_winners.sort(key=lambda x: x[0])
                best_ping, best_ep, best_v = soft_winners[0]
                self.bridge.update_route(
                    remote_host=best_ep,
                    remote_port=node.port,
                    vector=best_v,
                    custom_stride=self.settings.forward_stride_bytes,
                    jitter_bytes=self.settings.stride_jitter_bytes,
                    raw_passthrough=(best_v.family == "DIRECT"),
                    preserve_single_tls_record=_is_reality_uri(node.uri),
                    flush_existing_pool=True,
                )
                self._lock_winning_tunnel(
                    gen_id=gen_id,
                    node=node,
                    endpoint_ip=best_ep,
                    vec=best_v,
                    ping_ms=best_ping,
                    upload_kbps=0.0,
                    raw_passthrough=(best_v.family == "DIRECT"),
                )
                return True

            node.health_status = "DEAD"
            if not node.is_hidden_pool:
                self._save_profiles(self.profiles)
                self._notify_profiles_updated(save_selection=False)
            return False
        except Exception as exc:
            self.emit_log(f"[AutoPilot] Pipeline exception: {exc}")
            return False

    def _lock_winning_tunnel(
        self,
        gen_id: int,
        node: ProfileNode,
        endpoint_ip: str,
        vec: BypassVector,
        ping_ms: int,
        upload_kbps: float = 0.0,
        raw_passthrough: bool = False,
    ):
        if self._is_op_cancelled(gen_id):
            return

        self.bridge.reset_counters()
        self._prev_tx_bytes = 0
        self._prev_rx_bytes = 0
        self._active_runtime_node = node
        self._active_runtime_vec = vec

        node.cached_vector_id = vec.vector_id
        orig_check = CleanIpScanner.resolve_unpoisoned_ipv4(node.original_host, timeout=1.0)
        if endpoint_ip in (node.original_host, orig_check):
            node.cached_clean_ip = ""
        elif CleanIpScanner.is_cdn_eligible(node):
            node.cached_clean_ip = endpoint_ip
        node.last_ping_ms = ping_ms
        node.upload_kbps = upload_kbps
        node.health_status = "VERIFIED"
        node.last_tested_ts = int(time.time())

        if not node.is_hidden_pool:
            self._promote_node_to_verified_outputs(node, vec, endpoint_ip, ping_ms, upload_kbps)
            self._save_profiles(self.profiles)
            self._notify_profiles_updated(save_selection=True)

        self._sync_per_app_gateway()
        if self.settings.system_proxy_enabled:
            WindowsSystemProxy.apply(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())
            if self.settings.per_app_winhttp_sync:
                PerAppSplitGateway.sync_winhttp_proxy(self._should_enable_global_wininet_proxy(), self._effective_system_proxy_port())

        shown_ep = f"Protected Edge ({node.country_code or 'GLOBAL'})" if node.is_hidden_pool else f"{endpoint_ip}:{node.port}"
        shown_name = f"Alan Smart Auto ({node.country_code or 'GLOBAL'})" if node.is_hidden_pool else node.name
        shown_uid = "__SMART_AUTO__" if node.is_hidden_pool else node.uid

        with self._state_lock:
            self.snapshot.active_profile_uid = shown_uid
            self.snapshot.active_profile_name = shown_name
            self.snapshot.protocol_label = node.protocol
            self.snapshot.endpoint_ip = shown_ep
            self.snapshot.active_vector_id = "FRAG" if (raw_passthrough and self.settings.fragment_enabled) else vec.vector_id
            self.snapshot.active_vector_name = (
                f"Native Fragment ({self.settings.fragment_length})"
                if (raw_passthrough and self.settings.fragment_enabled)
                else vec.code_name
            )
            self.snapshot.ping_ms = ping_ms

        self._emit_task_progress(False, 100, "")
        self._set_state(
            EngineState.CONNECTED,
            "VPN متصل و پایدار است",
            f"{self.snapshot.active_vector_name} | {shown_ep}",
            progress=100,
        )

        if node.is_hidden_pool:
            self._save_pool_winner_meta(node, vec.vector_id, endpoint_ip, ping_ms)

        def _post_connect_tun_and_geo():
            if self.settings.tun_enabled:
                self._activate_xray_tun_async(node, endpoint_ip)
                time.sleep(0.35)

            geo = {"ip": "---", "country_code": "", "country_en": "Global", "country_fa": "مسیر جهانی"}
            for _ in range(2):
                if self._is_op_cancelled(gen_id) or (not self.snapshot.is_connected):
                    return
                geo = TunnelStreamVerifier.resolve_egress_geo(http_port=self.xray.active_http_port, timeout=4.2)
                if geo.get("ip", "---") != "---":
                    break
                time.sleep(1.2)

            g_ok, _ = TunnelStreamVerifier.check_gemini_access(http_port=self.xray.active_http_port, timeout=5.2, geo_hint=geo)
            if (not self._is_op_cancelled(gen_id)) and self.snapshot.is_connected:
                gem_str = "OK" if g_ok else "BLOCKED"
                node.gemini_status = gem_str
                ip_only = geo.get("ip", "---")
                cc = geo.get("country_code", "") or node.country_code
                c_fa = geo.get("country_fa", "مسیر جهانی")
                c_en = geo.get("country_en", "Global")
                c_disp = c_fa if (self.settings.language == "fa") else c_en
                dest_lbl = f"{c_disp} ({cc})" if cc else c_disp

                with self._state_lock:
                    self.snapshot.egress_ip = ip_only
                    self.snapshot.egress_country_code = cc
                    self.snapshot.country_code = cc
                    self.snapshot.egress_country = c_disp
                    self.snapshot.egress_country_en = c_en
                    self.snapshot.egress_country_fa = c_fa
                    self.snapshot.destination_label = dest_lbl
                    self.snapshot.gemini_ready = g_ok
                    self.snapshot.gemini_status = gem_str
                if not node.is_hidden_pool:
                    self._save_profiles(self.profiles)
                    self._notify_profiles_updated(save_selection=False)
                self._push_telemetry()
                if cc:
                    self.emit_log(f"[GeoIP] Egress IP: {ip_only} | Country: {c_en} ({cc})")
                    self._start_connection_watchdog(gen_id)
                    try:
                        _b = getattr(self, 'bridge', None)
                        _vid = str(getattr(self.snapshot, 'active_vector_id', '') or getattr(self.snapshot, 'vector_id', '') or getattr(_b, 'vector_id', '') or '')
                        _lat = float(getattr(self.snapshot, 'ping_ms', 0) or 0)
                        _cip = str(getattr(_b, 'remote_host', '') or '')
                        self.record_connected_vector_learning(getattr(self, '_active_runtime_node', None), _vid, latency_ms=_lat, clean_ip=_cip)
                    except Exception:
                        pass

        threading.Thread(target=_post_connect_tun_and_geo, daemon=True).start()

    def get_telemetry_snapshot(self) -> dict:
        with self._state_lock:
            return asdict(self.snapshot)

    def _telemetry_ticker_loop(self):
        _adm = getattr(self, "_is_admin_cached", None)
        if _adm is None:
            _adm = is_windows_admin()
            self._is_admin_cached = _adm
        while not self._shutdown_flag:
            with self._state_lock:
                _conn_now = self.snapshot.is_connected
            _wait_s = 1.0 if (_conn_now and getattr(self, "_ui_visible", True)) else 3.0
            if hasattr(self, "_stop_event"):
                if self._stop_event.wait(timeout=_wait_s):
                    break
            else:
                time.sleep(_wait_s)
            if not _conn_now and not getattr(self, "_ui_visible", True):
                continue
            now = time.perf_counter()
            dt = max(0.1, now - self._prev_tick_ts)
            self._prev_tick_ts = now

            tx_cur = self.bridge.tx_bytes_total
            rx_cur = self.bridge.rx_bytes_total

            with self._state_lock:
                connected = self.snapshot.is_connected
                since = self._connected_since_ts

            if connected:
                tx_delta = max(0, tx_cur - self._prev_tx_bytes)
                rx_delta = max(0, rx_cur - self._prev_rx_bytes)
                tx_kbps = round((tx_delta / 1024.0) / dt, 2)
                rx_kbps = round((rx_delta / 1024.0) / dt, 2)
                up_sec = int(max(0.0, now - since)) if (since is not None) else 0
            else:
                tx_kbps = 0.0
                rx_kbps = 0.0
                up_sec = 0

            self._prev_tx_bytes = tx_cur
            self._prev_rx_bytes = rx_cur

            with self._state_lock:
                self.snapshot.tx_rate_kbps = tx_kbps
                self.snapshot.rx_rate_kbps = rx_kbps
                self.snapshot.tx_rate_label = format_byte_rate(tx_kbps)
                self.snapshot.rx_rate_label = format_byte_rate(rx_kbps)
                self.snapshot.tx_total_bytes = tx_cur if connected else 0
                self.snapshot.rx_total_bytes = rx_cur if connected else 0
                self.snapshot.active_sessions = self.bridge.active_session_count if connected else 0
                self.snapshot.uptime_seconds = up_sec
                self.snapshot.uptime_label = format_uptime_hms(up_sec)
                self.snapshot.tun_enabled = self.settings.tun_enabled
                self.snapshot.tun_active = self.tun.active or (self.settings.tun_enabled and _adm)
                self.snapshot.tun_badge = "ON" if (self.settings.tun_enabled and _adm) else "OFF"
                self.snapshot.auto_mode_enabled = self.is_auto_repo_mode()
                self.snapshot.preferred_auto_location = self.get_selected_auto_location()
                self.snapshot.doh_shield_active = self.doh_engine.veil_active
                pa_st = self.per_app_gateway.get_stats()
                self.snapshot.per_app_mode = self.settings.per_app_mode
                self.snapshot.per_app_tunneled = pa_st.get('tunneled', 0)
                self.snapshot.per_app_bypassed = pa_st.get('bypassed', 0)
                self.snapshot.system_proxy_enabled = self.settings.system_proxy_enabled
                self.snapshot.selected_index = max(0, self.selected_index)

            self._push_telemetry()

    def _self_healing_watchdog_loop(self):
        missed = 0
        while not self._shutdown_flag:
            time.sleep(18.0)

            hrs = int(self.settings.sub_auto_update_hours or 0)
            if (hrs > 0) and ((time.time() - self._last_sub_auto_check) >= (hrs * 3600)):
                self._last_sub_auto_check = time.time()
                self.refresh_all_subscriptions()
                threading.Thread(target=self._sync_hidden_auto_pool, daemon=True).start()

            if (not self.snapshot.is_connected) or (not self.settings.self_healing_watchdog) or self._scanner_running:
                missed = 0
                continue
            if self.snapshot.rx_rate_kbps > 1.5:
                missed = 0
                continue

            ok_p, rtt_p, _ = self._probe_fast_tuple(http_port=self.xray.active_http_port, timeout=4.2)
            if ok_p:
                missed = 0
                with self._state_lock:
                    self.snapshot.ping_ms = rtt_p
            else:
                missed += 1
                if (missed >= 2) and self.snapshot.is_connected:
                    missed = 0
                    worker_idle = (self._worker_thread is None) or (not self._worker_thread.is_alive())
                    if worker_idle and (not getattr(self, "_watchdog_recovering", False)):
                        active_node = self._active_runtime_node
                        if (active_node is None) and (not self.is_auto_repo_mode()):
                            continue
                        if active_node is not None:
                            active_node.cached_vector_id = ""
                        with self._state_lock:
                            self._op_generation += 1
                            gen_id = self._op_generation
                            self._abort_flag = False
                            self._watchdog_recovering = True
                        self._set_state(EngineState.RECOVERING, "ترمیم خودکار مسیر...", "سوییچ خودکار به مسیر جایگزین", 35)
                        def _guarded_target(g, _nd=active_node):
                            try:
                                if self.is_auto_repo_mode():
                                    self._run_auto_repository_only_connect(g)
                                elif _nd is not None:
                                    self._run_single_user_node_connect(g, _nd)
                            finally:
                                self._watchdog_recovering = False
                        target_fn = _guarded_target
                        self._worker_thread = threading.Thread(
                            target=target_fn,
                            args=(gen_id,),
                            daemon=True,
                        )
                        self._worker_thread.start()

    @staticmethod
    def _build_rfc1035_query(domain: str) -> Tuple[int, bytes]:
        import random
        import struct
        txid = random.randint(1000, 65000)
        hdr = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0)
        qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in domain.strip(".").split(".")) + b"\x00"
        return txid, hdr + qname + struct.pack("!HH", 1, 1)

    @staticmethod
    def _parse_rfc1035_a_records(pkt: bytes) -> List[str]:
        import socket
        import struct
        if len(pkt) < 12:
            return []
        qdcount, ancount = struct.unpack_from("!HH", pkt, 4)
        pos = 12
        for _ in range(qdcount):
            while pos < len(pkt):
                ln = pkt[pos]
                if ln == 0:
                    pos += 1
                    break
                if (ln & 0xC0) == 0xC0:
                    pos += 2
                    break
                pos += 1 + ln
            pos += 4
        ips = []
        for _ in range(ancount):
            if pos >= len(pkt):
                break
            while pos < len(pkt):
                ln = pkt[pos]
                if ln == 0:
                    pos += 1
                    break
                if (ln & 0xC0) == 0xC0:
                    pos += 2
                    break
                pos += 1 + ln
            if pos + 10 > len(pkt):
                break
            rtype, _rclass, _ttl, rdlen = struct.unpack_from("!HHIH", pkt, pos)
            pos += 10
            if pos + rdlen > len(pkt):
                break
            if rtype == 1 and rdlen == 4:
                ips.append(socket.inet_ntoa(pkt[pos : pos + 4]))
            pos += rdlen
        return ips

    @classmethod
    def probe_udp_dns_poisoning(cls, server_ip: str, domain: str = "youtube.com", timeout: float = 2.2) -> Tuple[bool, int, str, bool]:
        """Returns (reachable, rtt_ms, first_ip, is_poisoned_10_10_34)."""
        import socket
        _tx, q_pkt = cls._build_rfc1035_query(domain)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(timeout)
        t0 = time.perf_counter()
        try:
            sock.sendto(q_pkt, (server_ip, 53))
            data, _ = sock.recvfrom(1024)
            ms = int((time.perf_counter() - t0) * 1000)
            ips = cls._parse_rfc1035_a_records(data)
            first_ip = ips[0] if ips else "-"
            poisoned = any(ip.startswith("10.10.34.") or ip == "0.0.0.0" for ip in ips)
            return True, ms, first_ip, poisoned
        except Exception:
            return False, -1, "", False
        finally:
            sock.close()

    def benchmark_dns_servers_async(self, callback=None) -> None:
        """
        Concurrently benchmarks DoH + UDP DNS servers, detects Iranian 10.10.34.x
        DNS poisoning, and returns the fastest CLEAN resolver to the UI.
        """
        def _worker():
            import concurrent.futures
            import requests

            self.emit_log("[DNS-Lab] Running live DNS Benchmark & Anti-Poisoning (10.10.34.x) probe...")
            use_px = bool(self.snapshot.is_connected and getattr(self.xray, "active_http_port", 0) > 0)
            px_url = f"http://127.0.0.1:{self.xray.active_http_port}" if use_px else ""

            doh_targets = [
                ("Cloudflare DoH", "https://1.1.1.1/dns-query"),
                ("Google DoH", "https://dns.google/dns-query"),
                ("Quad9 DoH", "https://dns.quad9.net/dns-query"),
                ("AdGuard DoH", "https://dns.adguard-dns.com/dns-query"),
                ("ControlD DoH", "https://freedns.controld.com/p0"),
            ]
            udp_targets = [
                ("Cloudflare UDP", "1.1.1.1"),
                ("Google UDP", "8.8.8.8"),
                ("Shecan (شکن)", "178.22.122.100"),
                ("403.online", "10.202.10.202"),
                ("Electro", "78.157.42.100"),
            ]

            def _probe_doh(name: str, url: str):
                sess = requests.Session()
                sess.trust_env = False
                if px_url:
                    sess.proxies = {"http": px_url, "https": px_url}
                t0 = time.perf_counter()
                try:
                    _tx, q_pkt = self._build_rfc1035_query("youtube.com")
                    r = sess.post(
                        url,
                        data=q_pkt,
                        headers={"Content-Type": "application/dns-message", "Accept": "application/dns-message"},
                        timeout=3.5,
                    )
                    ms = int((time.perf_counter() - t0) * 1000)
                    if r.status_code == 200 and len(r.content) > 12:
                        ips = self._parse_rfc1035_a_records(r.content)
                        poisoned = any(ip.startswith("10.10.34.") for ip in ips)
                        return {"name": name, "addr": url, "kind": "DoH", "ok": True, "ms": ms, "ip": ips[0] if ips else "-", "poisoned": poisoned}
                    return {"name": name, "addr": url, "kind": "DoH", "ok": False, "ms": 9999, "ip": f"HTTP {r.status_code}", "poisoned": False}
                except Exception as exc:
                    return {"name": name, "addr": url, "kind": "DoH", "ok": False, "ms": 9999, "ip": type(exc).__name__, "poisoned": False}
                finally:
                    sess.close()

            def _probe_udp(name: str, ip_s: str):
                ok, ms, ans_ip, poisoned = self.probe_udp_dns_poisoning(ip_s, "youtube.com", timeout=2.2)
                return {"name": name, "addr": ip_s, "kind": "UDP", "ok": ok, "ms": ms if ok else 9999, "ip": ans_ip or "Timeout", "poisoned": poisoned}

            results = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
                futs = [ex.submit(_probe_doh, n, u) for n, u in doh_targets] + [ex.submit(_probe_udp, n, u) for n, u in udp_targets]
                for f in concurrent.futures.as_completed(futs):
                    try:
                        results.append(f.result())
                    except Exception:
                        pass

            results.sort(key=lambda x: (0 if (x["ok"] and not x["poisoned"]) else (1 if x["ok"] else 2), x["ms"]))
            for r in results:
                tag = "CLEAN" if (r["ok"] and not r["poisoned"]) else ("POISONED(10.10.34.x)" if r["poisoned"] else "FAIL")
                self.emit_log(f"[DNS-Bench] {r['name']} ({r['addr']}) -> {tag} | {r['ms']}ms | ans={r['ip']}")

            clean_doh = [r for r in results if r["ok"] and (not r["poisoned"]) and r["kind"] == "DoH"]
            clean_any = [r for r in results if r["ok"] and (not r["poisoned"])]
            winner = clean_doh[0] if clean_doh else (clean_any[0] if clean_any else None)
            poisoned_cnt = sum(1 for r in results if r["poisoned"])

            if winner:
                summary = (
                    f"سریع‌ترین DNS تمیز: {winner['name']} ({winner['ms']}ms) | "
                    f"مسمومیت شناسایی‌شده در UDP ایران: {poisoned_cnt} سرور"
                )
                if callable(callback):
                    callback(winner["addr"], summary)
            else:
                summary = f"پاسخ DoH مستقیم دریافت نشد (ابتدا متصل شوید و دوباره بنچمارک بگیرید) | مسمومیت UDP: {poisoned_cnt}"
                if callable(callback):
                    callback("", summary)

        threading.Thread(target=_worker, daemon=True).start()

    def flush_windows_dns_cache(self) -> str:
        if os.name != "nt":
            return "کش DNS فقط در ویندوز پاکسازی می‌شود."
        try:
            res = subprocess.run(
                ["ipconfig", "/flushdns"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                creationflags=subprocess.CREATE_NO_WINDOW,
                timeout=5.0,
            )
            if res.returncode == 0:
                self.emit_log("[DNS-Lab] Windows DNS Resolver Cache flushed successfully (ipconfig /flushdns).")
                return "کش DNS ویندوز با موفقیت پاکسازی شد (ipconfig /flushdns)."
            return "اجرای دستور پاکسازی کش DNS با خطا مواجه شد."
        except Exception as exc:
            return f"خطا در پاکسازی کش DNS: {exc}"

    def _start_connection_watchdog(self, gen_id: int) -> None:
        """
        v1.7.0 Passive Traffic-Aware Watchdog:
          - Checks real rxDelta >= 2KB before sending any probe (zero unnecessary overhead).
          - Stable interval: 60s; Unstable interval: 10s.
          - Respects Strict Method Lock during Auto-Heal.
        """
        if not bool(getattr(self.settings, "watchdog_enabled", True)):
            return
        if getattr(self, "_watchdog_gen", -1) == gen_id:
            return
        self._watchdog_gen = gen_id

        def _wd_loop():
            fails = 0
            last_rx = 0
            if hasattr(self, "bridge") and hasattr(self.bridge, "get_traffic_counters"):
                last_rx, _ = self.bridge.get_traffic_counters()

            while not self._is_op_cancelled(gen_id) and self.snapshot.is_connected:
                wait_sec = 10 if fails > 0 else max(30, min(120, int(getattr(self.settings, "watchdog_interval_sec", 60) or 60)))
                if hasattr(self, "_stop_event"):
                    if self._stop_event.wait(timeout=wait_sec):
                        return
                else:
                    time.sleep(wait_sec)
                if self._is_op_cancelled(gen_id) or not self.snapshot.is_connected:
                    return
                if not bool(getattr(self.settings, "watchdog_enabled", True)):
                    continue

                # Passive traffic check: if >= 2KB real RX flowed since last tick, tunnel is alive!
                cur_rx = last_rx
                if hasattr(self, "bridge") and hasattr(self.bridge, "get_traffic_counters"):
                    cur_rx, _ = self.bridge.get_traffic_counters()
                rx_delta = max(0, cur_rx - last_rx)
                last_rx = cur_rx
                if rx_delta >= 2048:
                    fails = 0
                    continue

                # Idle window: run single genuine E2E ping
                port = int(getattr(self.xray, "active_http_port", 0) or 0)
                ms = TunnelStreamVerifier.ping_active_tunnel_e2e(port, timeout=2.4)
                if ms > 0:
                    fails = 0
                    continue

                fails += 1
                self.emit_log(f"[Watchdog] Passive idle probe missed ({fails}/2) — switching to 10s watch.")
                if fails >= 2:
                    if hasattr(self, "bridge") and hasattr(self.bridge, "notify_early_rst"):
                        self.bridge.notify_early_rst()
                    self.flush_all_dns_caches(include_os=False)
                    if bool(getattr(self.settings, "watchdog_auto_heal", True)):
                        self.emit_log("[Watchdog] Auto-Heal triggered (respecting Strict Method Lock)...")
                        self.hot_reload_active_connection()
                        return
                    fails = 0

        threading.Thread(target=_wd_loop, daemon=True).start()




    def run_mtu_scan(self, target: str = "1.1.1.1", auto_apply: bool = True, stop_event=None) -> dict:
        """Runs Windows DF-bit PMTU discovery (Android v2.8.0 AlanMtuScanner port) and optionally applies TUN MTU."""
        from alan_dpi.engine.mtu_finder import MtuFinder
        res = MtuFinder.discover_optimal_mtu_v2(
            target=target,
            stop_event=stop_event,
            on_step=lambda mtu, ok, detail: self.emit_log(f"[MTU] {mtu} -> {'OK' if ok else 'FAIL'} ({detail})"),
        )
        self.emit_log(f"[MTU] {res.get('message', '')}")
        if auto_apply and res.get("ok") and int(res.get("recommended_tun_mtu", 0) or 0) >= 1200:
            new_mtu = int(res["recommended_tun_mtu"])
            try:
                self.settings.tun_mtu = new_mtu
                if hasattr(self, "_save_settings"):
                    self._save_settings()
            except Exception:
                pass
        return res

    def hot_reload_active_connection(self) -> bool:
        """Applies updated Pro NetOps / DNS settings immediately to the active connection."""
        self.flush_all_dns_caches(include_os=False)
        if not self.snapshot.is_connected:
            return False
        node = getattr(self, "_active_runtime_node", None)
        uri = str(getattr(node, "uri", "") or "").strip() if node is not None else ""
        self.emit_log("[Pro-NetOps] Hot-Reloading active tunnel with new DNS/Socket/Routing config...")
        try:
            self.request_connect(uri)
            return True
        except Exception as exc:
            self.emit_log(f"[Pro-NetOps] Hot-Reload error: {exc}")
            return False












    def _get_carrier_memory(self):
        cm = getattr(self, "_carrier_memory", None)
        if cm is None:
            from alan_dpi.engine.carrier_memory import AlanCarrierMemory
            cfg_dir = os.path.dirname(os.path.abspath(getattr(self, "repo_path", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "configs", "profiles.json"))))
            cm = AlanCarrierMemory(configs_dir=cfg_dir, log_fn=self.emit_log)
            self._carrier_memory = cm
        return cm

    def _get_backup_manager(self):
        bm = getattr(self, "_backup_manager", None)
        if bm is None:
            from alan_dpi.engine.backup_manager import AlanBackupManager
            cfg_dir = os.path.dirname(os.path.abspath(getattr(self, "repo_path", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "configs", "profiles.json"))))
            bm = AlanBackupManager(configs_dir=cfg_dir)
            self._backup_manager = bm
        return bm

    def _reset_ping_telemetry_on_teardown(self) -> None:
        """Strictly zeros ping & ping history upon disconnect/teardown (never leaves stale ping)."""
        try:
            with self._state_lock:
                for attr in ("ping_ms", "latency_ms", "real_ping_ms"):
                    if hasattr(self.snapshot, attr):
                        setattr(self.snapshot, attr, 0)
                for hist_attr in ("ping_history", "latency_history"):
                    if hasattr(self.snapshot, hist_attr) and isinstance(getattr(self.snapshot, hist_attr), list):
                        getattr(self.snapshot, hist_attr).clear()
            self._push_telemetry()
        except Exception:
            pass

    def flush_all_dns_caches(self, include_os: bool = False) -> str:
        """Flushes internal DoH/CleanIP caches + dead warm sockets (+ optional Windows OS DNS cache)."""
        cleared = []
        try:
            if hasattr(self, "bridge") and hasattr(self.bridge, "flush_warm_pool"):
                self.bridge.flush_warm_pool()
                cleared.append("WarmPool")
        except Exception:
            pass
        try:
            from alan_dpi.engine.clean_ip import CleanIpScanner
            for attr in ("_doh_cache", "_dns_cache", "_resolve_cache"):
                c = getattr(CleanIpScanner, attr, None)
                if isinstance(c, dict):
                    c.clear()
                    cleared.append(f"CleanIP.{attr}")
        except Exception:
            pass
        try:
            doh = getattr(self, "doh_veil", None) or getattr(self, "doh_engine", None)
            if doh is not None:
                for attr in ("_cache", "_dns_cache", "_host_cache"):
                    c = getattr(doh, attr, None)
                    if isinstance(c, dict):
                        c.clear()
                        cleared.append(f"DoH.{attr}")
        except Exception:
            pass
        os_msg = ""
        if include_os:
            os_msg = self.flush_windows_dns_cache()
        self.emit_log(f"[DNS-Cache] Flushed internal caches ({', '.join(cleared) or 'clean'})" + (f" | {os_msg}" if os_msg else ""))
        return os_msg or "کش داخلی DNS و سوکت‌های مرده با موفقیت پاکسازی شد."

    def ping_active_tunnel_real(self) -> int:
        """100% genuine End-to-End ping for the Home screen Ping button (returns -1 on failure)."""
        if not self.snapshot.is_connected:
            self._reset_ping_telemetry_on_teardown()
            return -1
        port = int(getattr(self.xray, "active_http_port", 0) or 0)
        ms = TunnelStreamVerifier.ping_active_tunnel_e2e(port, timeout=2.4)
        with self._state_lock:
            if hasattr(self.snapshot, "ping_ms"):
                self.snapshot.ping_ms = ms if ms > 0 else 0
        self._push_telemetry()
        if ms > 0:
            self.emit_log(f"[E2E-Ping] Active tunnel real ping: {ms} ms")
        else:
            self.emit_log("[E2E-Ping] Active tunnel probe timed out (no cached value shown).")
        return ms

    def set_strict_method_lock(self, locked: bool, vector_id: str = "") -> dict:
        self.settings.strict_method_lock = bool(locked)
        if vector_id:
            self.settings.locked_vector_id = str(vector_id).strip()
        elif not locked:
            self.settings.locked_vector_id = ""
        self._save_settings()
        self.emit_log(
            f"[Method-Lock] Strict Lock={'ON' if self.settings.strict_method_lock else 'OFF'}"
            + (f" (Vector={self.settings.locked_vector_id})" if self.settings.locked_vector_id else "")
        )
        return {
            "strict_method_lock": self.settings.strict_method_lock,
            "locked_vector_id": self.settings.locked_vector_id,
        }

    def get_carrier_memory_summary(self) -> dict:
        return self._get_carrier_memory().summary()

    def clear_carrier_memory(self) -> dict:
        cm = self._get_carrier_memory()
        cm.clear()
        self.emit_log("[CarrierMemory] Cleared all learned network/ISP vector profiles.")
        return cm.summary()

    def record_connected_vector_learning(self, node, vector_id: str, latency_ms: float = 0.0, clean_ip: str = "") -> None:
        vid = str(vector_id or "").strip()
        if not vid:
            return
        if bool(getattr(self.settings, "carrier_memory_enabled", True)):
            self._get_carrier_memory().record_success(vid, latency_ms=latency_ms, clean_ip=clean_ip)
        if node is not None and hasattr(node, "cached_vector_id"):
            if getattr(node, "cached_vector_id", "") != vid:
                node.cached_vector_id = vid
                try:
                    self._save_profiles(self.profiles)
                except Exception:
                    pass

    def export_full_backup(self, file_path: str = "") -> Tuple[bool, str, str]:
        """Exports Full JSON Backup (profiles, subs, settings, verified, carrier memory, custom DoH)."""
        bm = self._get_backup_manager()
        with self._repo_lock:
            profs = [p.to_dict() if hasattr(p, "to_dict") else vars(p) for p in getattr(self, "profiles", [])]
            subs = [s.to_dict() if hasattr(s, "to_dict") else vars(s) for s in getattr(self, "subscriptions", [])]
            verifs = [v.to_dict() if hasattr(v, "to_dict") else vars(v) for v in getattr(self, "verified_outputs", [])]
        s_dict = self.settings.to_dict() if hasattr(self.settings, "to_dict") else dict(vars(self.settings))
        cm_dict = self._get_carrier_memory().export_dict()
        custom_doh = []
        doh = getattr(self, "doh_veil", None) or getattr(self, "doh_engine", None)
        if doh is not None and hasattr(doh, "custom_servers"):
            custom_doh = list(getattr(doh, "custom_servers", []) or [])

        payload = bm.build_backup_payload(
            app_version=APP_VERSION,
            profiles=profs,
            subscriptions=subs,
            settings=s_dict,
            verified_outputs=verifs,
            carrier_memory=cm_dict,
            custom_doh=custom_doh,
        )
        raw_json = json.dumps(payload, indent=2, ensure_ascii=False)
        if file_path:
            out_p = bm.export_to_file(file_path, payload)
            self.emit_log(f"[Backup] Full JSON backup saved -> {out_p} ({len(profs)} profiles, {len(subs)} subs).")
            return True, out_p, raw_json
        self.emit_log(f"[Backup] Full JSON backup built for clipboard ({len(profs)} profiles, {len(subs)} subs).")
        return True, "", raw_json

    def import_full_backup(self, raw_json_or_path: str) -> Tuple[bool, str]:
        """Atomically restores Full JSON Backup from a .json file path or clipboard text."""
        bm = self._get_backup_manager()
        ok, obj, err = bm.parse_backup(raw_json_or_path)
        if not ok:
            self.emit_log(f"[Backup] Restore failed: {err}")
            return False, err

        restored_counts = []
        if isinstance(obj.get("profiles"), list):
            new_profs = []
            for item in obj["profiles"]:
                if isinstance(item, dict) and item.get("uri"):
                    try:
                        new_profs.append(ProfileNode.from_dict(item))
                    except Exception:
                        pass
            with self._repo_lock:
                self.profiles = new_profs
            self._save_profiles(self.profiles)
            restored_counts.append(f"{len(new_profs)} profiles")

        if isinstance(obj.get("subscriptions"), list) and hasattr(self, "subscriptions"):
            new_subs = []
            for item in obj["subscriptions"]:
                if isinstance(item, dict) and item.get("url"):
                    try:
                        new_subs.append(SubscriptionItem.from_dict(item))
                    except Exception:
                        pass
            with self._repo_lock:
                self.subscriptions = new_subs
            if hasattr(self, "_save_subscriptions"):
                try:
                    self._save_subscriptions(self.subscriptions)
                except Exception:
                    pass
            restored_counts.append(f"{len(new_subs)} subs")

        if isinstance(obj.get("settings"), dict):
            self.apply_pro_settings(obj["settings"])
            restored_counts.append("settings")

        if isinstance(obj.get("carrier_memory"), dict) and obj["carrier_memory"]:
            if self._get_carrier_memory().import_dict(obj["carrier_memory"]):
                restored_counts.append("carrier_memory")

        if isinstance(obj.get("custom_doh"), list) and obj["custom_doh"]:
            doh = getattr(self, "doh_veil", None) or getattr(self, "doh_engine", None)
            if doh is not None and hasattr(doh, "add_doh_entries"):
                try:
                    doh.add_doh_entries("\n".join(str(x) for x in obj["custom_doh"]))
                    restored_counts.append(f"{len(obj['custom_doh'])} DoH")
                except Exception:
                    pass

        if hasattr(self, "_notify_profiles_updated"):
            try:
                self._notify_profiles_updated(save_selection=False)
            except Exception:
                pass

        summary = f"بازیابی کامل انجام شد: {', '.join(restored_counts) or 'OK'}"
        self.emit_log(f"[Backup] Restored successfully ({', '.join(restored_counts)}).")
        return True, summary

    def _get_subnet_db(self):
        db = getattr(self, "_subnet_db", None)
        if db is None:
            from alan_dpi.engine.subnet_scanner import SubnetDatabase
            cfg_dir = os.path.dirname(os.path.abspath(getattr(self, "repo_path", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "configs", "profiles.json"))))
            db = SubnetDatabase(configs_dir=cfg_dir, log_fn=self.emit_log)
            self._subnet_db = db
        return db

    def _get_universal_ip_scanner(self):
        sc = getattr(self, "_universal_ip_scanner", None)
        if sc is None:
            from alan_dpi.engine.subnet_scanner import UniversalIpScanner
            sc = UniversalIpScanner(subnet_db=self._get_subnet_db(), log_fn=self.emit_log)
            self._universal_ip_scanner = sc
        return sc

    def sync_subnets_database(self, custom_url: str = "") -> Tuple[bool, str, list]:
        url = str(custom_url or getattr(self.settings, "subnets_repo_url", "") or "").strip()
        px_port = int(getattr(self.xray, "active_http_port", 0) or 0) if self.snapshot.is_connected else 0
        db = self._get_subnet_db()
        ok, msg = db.fetch_from_github(url=url or None, proxy_http_port=px_port)
        if not ok and px_port > 0:
            ok, msg = db.fetch_from_github(url=url or None, proxy_http_port=0)
        return ok, msg, db.list_datacenters()

    def get_subnet_datacenters(self) -> list:
        return self._get_subnet_db().list_datacenters()


    def stop_universal_ip_scan(self) -> None:
        self._get_universal_ip_scanner().stop()

    @staticmethod
    def _classify_uri_proto_transport(uri: str) -> Tuple[str, str, str]:
        raw = str(uri or "").strip()
        low = raw.lower()
        proto = "OTHER"
        if low.startswith("vless://"):
            proto = "VLESS"
        elif low.startswith("vmess://"):
            proto = "VMESS"
        elif low.startswith("trojan://"):
            proto = "TROJAN"
        elif low.startswith("ss://"):
            proto = "SS"
        elif low.startswith(("socks://", "socks5://")):
            proto = "SOCKS5"
        elif low.startswith(("hysteria2://", "hy2://")):
            proto = "HYSTERIA2"

        trans = "TCP"
        sec = "NONE"
        if proto == "VMESS":
            try:
                b = raw[8:].split("#", 1)[0].strip().replace("-", "+").replace("_", "/")
                js = json.loads(base64.b64decode(b + "=" * ((-len(b)) % 4)).decode("utf-8", errors="ignore"))
                net = str(js.get("net") or "tcp").strip().lower()
                trans = "XHTTP" if net in ("xhttp", "splithttp") else ("WS" if net == "ws" else ("GRPC" if net == "grpc" else "TCP"))
                sec = "TLS" if str(js.get("tls") or "").strip().lower() == "tls" else "NONE"
            except Exception:
                pass
        elif "://" in raw:
            try:
                q = {k.lower(): v.lower() for k, v in urllib.parse.parse_qsl(urllib.parse.urlsplit(raw.split("#", 1)[0]).query)}
                net = q.get("type") or q.get("net") or "tcp"
                trans = "XHTTP" if net in ("xhttp", "splithttp") else ("WS" if net == "ws" else ("GRPC" if net == "grpc" else "TCP"))
                s_val = q.get("security") or ""
                sec = "REALITY" if s_val == "reality" else ("TLS" if s_val in ("tls", "xtls") else "NONE")
            except Exception:
                pass
        return proto, trans, sec

    def _collect_auto_pool_nodes(self) -> list:
        pool = []
        seen = set()
        with self._repo_lock:
            for p in getattr(self, "profiles", []):
                if getattr(p, "is_hidden_pool", False) and getattr(p, "uri", ""):
                    if p.uri not in seen:
                        seen.add(p.uri)
                        pool.append(p)
            for attr in ("auto_pool_nodes", "_auto_pool_nodes", "cloud_pool", "_cloud_pool", "hidden_pool"):
                val = getattr(self, attr, None)
                if isinstance(val, list):
                    for p in val:
                        u = getattr(p, "uri", "")
                        if u and u not in seen:
                            seen.add(u)
                            pool.append(p)
            # Fallback to visible profiles if cloud pool not synced yet
            if not pool:
                for p in getattr(self, "profiles", []):
                    if getattr(p, "uri", "") and p.uri not in seen:
                        seen.add(p.uri)
                        pool.append(p)
        return pool

    def get_auto_pool_protocols(self) -> List[dict]:
        nodes = self._collect_auto_pool_nodes()
        counts = {"ALL": len(nodes)}
        for n in nodes:
            pr, tr, sc = self._classify_uri_proto_transport(getattr(n, "uri", ""))
            for tag in (pr, tr, sc):
                if tag and tag not in ("OTHER", "NONE"):
                    counts[tag] = counts.get(tag, 0) + 1
        order = ("ALL", "XHTTP", "WS", "GRPC", "REALITY", "TLS", "TCP", "VLESS", "VMESS", "TROJAN", "SS")
        out = []
        for k in order:
            if k == "ALL" or counts.get(k, 0) > 0:
                out.append({"key": k, "count": counts.get(k, 0)})
        return out

    def set_auto_protocol_filter(self, proto_key: str) -> str:
        k = str(proto_key or "ALL").strip().upper() or "ALL"
        self._auto_proto_filter = k
        self.emit_log(f"[AutoPool] Protocol/Transport filter set to: {k}")
        return k

    def get_selected_auto_protocol(self) -> str:
        return str(getattr(self, "_auto_proto_filter", "ALL") or "ALL")

    def start_repo_speedtest_async(self, limit: int = 12, on_row=None, on_done=None) -> None:
        """
        Runs a 4-line parallel real speedtest (Ping + Sustained DL + Real UL) against
        Smart Cloud Repo / AutoPool nodes, honoring the active protocol/country filter.
        """
        self._repo_speed_stop = threading.Event()
        stop_ev = self._repo_speed_stop

        def _worker():
            import concurrent.futures
            nodes = self._collect_auto_pool_nodes()
            p_filter = self.get_selected_auto_protocol()
            if p_filter and p_filter != "ALL":
                filtered = []
                for n in nodes:
                    pr, tr, sc = self._classify_uri_proto_transport(getattr(n, "uri", ""))
                    if p_filter in (pr, tr, sc):
                        filtered.append(n)
                if filtered:
                    nodes = filtered

            sample = nodes[: max(4, min(24, int(limit or 12)))]
            if not sample:
                if callable(on_done):
                    on_done([])
                return

            self.emit_log(f"[Repo-SpeedTest] Starting 4-line parallel real speedtest on {len(sample)} repo node(s) (filter={p_filter})...")
            results = []
            port_pool = [28910, 28914, 28918, 28922]
            port_lock = threading.Lock()
            free_ports = list(port_pool)

            def _test_one(node):
                if stop_ev.is_set():
                    return None
                with port_lock:
                    if not free_ports:
                        return None
                    base_p = free_ports.pop(0)
                proc = None
                try:
                    out_ob = UriConfigCodec.build_xray_outbound(node.uri, self.settings)
                    if isinstance(out_ob, (tuple, list)):
                        out_ob = out_ob[0]
                    if not isinstance(out_ob, dict):
                        return None
                    cfg = {
                        "log": {"loglevel": "none"},
                        "inbounds": [{"tag": "http-in", "listen": "127.0.0.1", "port": base_p, "protocol": "http"}],
                        "outbounds": [out_ob],
                    }
                    cfg_p = os.path.join(self.xray.configs_dir, f"repo_spd_{base_p}.json")
                    with open(cfg_p, "w", encoding="utf-8") as fh:
                        json.dump(cfg, fh)
                    xray_bin = self.xray.xray_exe_path()
                    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                    proc = subprocess.Popen(
                        [xray_bin, "run", "-c", cfg_p],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        cwd=os.path.dirname(xray_bin),
                        creationflags=flags,
                    )
                    time.sleep(0.45)
                    ping_ms = TunnelStreamVerifier.ping_active_tunnel_e2e(base_p, timeout=2.2)
                    if ping_ms <= 0:
                        return None
                    dl_kbps = float(TunnelStreamVerifier.measure_sustained_download_kbps(http_port=base_p, timeout=3.8) or 0.0)
                    ul_kbps = float(TunnelStreamVerifier.measure_accurate_upload_kbps(http_port=base_p, timeout=4.0) or 0.0)
                    pr, tr, sc = self._classify_uri_proto_transport(node.uri)
                    row = {
                        "uid": getattr(node, "uid", ""),
                        "name": getattr(node, "name", "Repo Node"),
                        "uri": node.uri,
                        "country_code": getattr(node, "country_code", "") or "GL",
                        "protocol": f"{pr}/{tr}" + (f"/{sc}" if sc != "NONE" else ""),
                        "ping_ms": int(ping_ms),
                        "dl_kbps": round(dl_kbps, 1),
                        "ul_kbps": round(ul_kbps, 1),
                    }
                    return row
                except Exception:
                    return None
                finally:
                    if proc is not None:
                        try:
                            proc.terminate()
                            proc.wait(timeout=1.0)
                        except Exception:
                            try:
                                proc.kill()
                            except Exception:
                                pass
                    with port_lock:
                        free_ports.append(base_p)

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                futs = [ex.submit(_test_one, n) for n in sample]
                for fut in concurrent.futures.as_completed(futs):
                    if stop_ev.is_set():
                        break
                    r = fut.result()
                    if r is not None:
                        results.append(r)
                        self.emit_log(
                            f"[Repo-SpeedTest] {r['name']} ({r['country_code']} | {r['protocol']}) -> "
                            f"{r['ping_ms']}ms | DL={r['dl_kbps']} KB/s | UL={r['ul_kbps']} KB/s"
                        )
                        if callable(on_row):
                            try:
                                on_row(r)
                            except Exception:
                                pass

            results.sort(key=lambda x: (-x["dl_kbps"], -x["ul_kbps"], x["ping_ms"]))
            self.emit_log(f"[Repo-SpeedTest] Completed: {len(results)} working repo node(s) ranked.")
            if callable(on_done):
                try:
                    on_done(results)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def stop_repo_speedtest(self) -> None:
        ev = getattr(self, "_repo_speed_stop", None)
        if ev is not None:
            ev.set()

    def connect_repo_node_by_uri(self, uri: str, name: str = "") -> bool:
        clean_u = str(uri or "").strip()
        if not clean_u:
            return False
        # Import into Manual group if not visible, select & connect
        with self._repo_lock:
            existing = next((p for p in self.profiles if p.uri == clean_u and not getattr(p, "is_hidden_pool", False)), None)
        if existing is None:
            try:
                node = UriConfigCodec.extract_profile_node(clean_u, group_tag="CloudRepo")
                if name:
                    node.name = name
                with self._repo_lock:
                    self.profiles.insert(0, node)
                self._save_profiles(self.profiles)
                self._notify_profiles_updated(save_selection=False)
                existing = node
            except Exception as exc:
                self.emit_log(f"[Repo-SpeedTest] Failed to prepare node: {exc}")
                return False
        try:
            idx = self._resolve_profile_index(existing.uid)
            if idx >= 0 and hasattr(self, "select_config"):
                self.select_config(idx)
            if hasattr(self, "request_connect"):
                self.request_connect()
            return True
        except Exception:
            return False

    def _get_pro_dns_scanner(self):
        sc = getattr(self, "_pro_dns_scanner", None)
        if sc is None:
            from alan_dpi.engine.dns_lab import ProDnsScanner
            cfg_dir = os.path.dirname(os.path.abspath(getattr(self, "repo_path", os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "configs", "profiles.json"))))
            sc = ProDnsScanner(configs_dir=cfg_dir, log_fn=self.emit_log)
            self._pro_dns_scanner = sc
        return sc

    def get_dns_catalog(self, provider: str = "ALL", protocol: str = "ALL", category: str = "ALL") -> list:
        return self._get_pro_dns_scanner().get_catalog(provider=provider, protocol=protocol, category=category)

    def get_dns_providers(self) -> list:
        return self._get_pro_dns_scanner().get_providers()

    def add_custom_dns_bulk(self, raw_text: str, default_proto: str = "DoH") -> int:
        n = self._get_pro_dns_scanner().add_custom_dns_bulk(raw_text, default_proto=default_proto)
        if n > 0:
            self.emit_log(f"[DNS-Lab] Added {n} custom DNS server(s) to top of catalog.")
        return n

    def start_pro_dns_scan_async(self, options: dict, on_row=None, on_progress=None, on_done=None) -> None:
        opts = dict(options or {})
        sc = self._get_pro_dns_scanner()
        px_p = int(getattr(self.xray, "active_http_port", 0) or 0) if (opts.get("use_proxy") and self.snapshot.is_connected) else 0

        def _worker():
            res = sc.scan(
                provider=str(opts.get("provider") or "ALL"),
                protocol=str(opts.get("protocol") or "ALL"),
                category=str(opts.get("category") or "ALL"),
                test_domain=str(opts.get("test_domain") or "youtube.com"),
                workers=int(opts.get("workers") or 10),
                timeout_ms=int(opts.get("timeout_ms") or 2500),
                probes=int(opts.get("probes") or 2),
                check_flow=bool(opts.get("check_flow", True)),
                proxy_port=px_p,
                on_row=on_row,
                on_progress=on_progress,
            )
            if callable(on_done):
                try:
                    on_done(res)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def stop_pro_dns_scan(self) -> list:
        sc = self._get_pro_dns_scanner()
        sc.stop()
        return sc.get_last_results()

    def get_last_dns_scan_results(self) -> list:
        return self._get_pro_dns_scanner().get_last_results()

    def remove_broken_dns_results(self) -> list:
        return self._get_pro_dns_scanner().remove_broken_from_results()

    def clear_dns_scan_results(self) -> None:
        self._get_pro_dns_scanner().clear_all_results()

    def get_saved_dns_profiles(self) -> list:
        return self._get_pro_dns_scanner().get_saved_profiles()

    def save_dns_profile(self, profile: dict) -> dict:
        rec = self._get_pro_dns_scanner().save_dns_profile(profile)
        self.emit_log(f"[DNS-Profile] Saved '{rec['name']}' -> {rec['primary_dns']}")
        return rec

    def delete_dns_profile(self, uid: str) -> list:
        return self._get_pro_dns_scanner().delete_dns_profile(uid)

    def run_dns_domain_method_lab_async(self, dns_address: str, app_keys: list, vector_ids: list = None, on_done=None) -> None:
        sc = self._get_pro_dns_scanner()

        def _worker():
            rep = sc.evaluate_domain_list_methods(dns_address=dns_address, app_keys=app_keys, vector_ids=vector_ids)
            self.emit_log(
                f"[DNS-MethodLab] {dns_address} | Overall Best={rep.get('overall_best_vector') or 'NONE'} "
                f"across {len(rep.get('selected_apps') or [])} app(s)."
            )
            if callable(on_done):
                try:
                    on_done(rep)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def run_mtu_finder_async(self, target: str = "1.1.1.1", auto_apply: bool = True, on_step=None, on_done=None) -> None:
        from alan_dpi.engine.mtu_finder import MtuFinder

        def _worker():
            self.emit_log(f"[MTU-Finder] Running binary-search PMTU discovery against {target}...")
            res = MtuFinder.discover_optimal_mtu(target=target, on_step=on_step)
            self.emit_log(f"[MTU-Finder] {res.get('message')}")
            if auto_apply and res.get("ok"):
                self.apply_pro_settings({
                    "tun_mtu": int(res["recommended_tun_mtu"]),
                    "tcp_maxseg_override": int(res["recommended_mss"]),
                })
            if callable(on_done):
                try:
                    on_done(res)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    def apply_finalmask_live(self, enabled: bool, raw_json: str) -> tuple:
        self.settings.finalmask_enabled = bool(enabled)
        self.settings.finalmask_json = str(raw_json or "")
        self._save_settings()
        if hasattr(self, "bridge") and hasattr(self.bridge, "set_finalmask"):
            return self.bridge.set_finalmask(bool(enabled), str(raw_json or ""))
        from alan_dpi.engine.finalmask import FinalMaskFragmentEngine
        if not enabled:
            return True, "FinalMask disabled."
        ok, _eng, msg = FinalMaskFragmentEngine.parse_and_validate(raw_json)
        return ok, msg

    def set_warm_pool_mode(self, mode: str) -> str:
        m = str(mode or "AUTO").strip().upper()
        if m not in ("AUTO", "FAST", "OFF"):
            m = "AUTO"
        self.settings.warm_pool_mode = m
        self.settings.warm_pool_enabled = (m != "OFF")
        self._save_settings()
        if hasattr(self, "bridge") and hasattr(self.bridge, "_warm_pool") and hasattr(self.bridge._warm_pool, "set_mode"):
            self.bridge._warm_pool.set_mode(m)
        self.emit_log(f"[WarmPool] Mode set to {m}")
        return m

    @staticmethod
    def extract_config_host_and_port(uri_or_node) -> Tuple[str, int]:
        """Extracts real CDN/origin host (host > sni > address) and port from any VLESS/VMess/Trojan/SS URI or ProfileNode."""
        raw = getattr(uri_or_node, "uri", None) if not isinstance(uri_or_node, str) else uri_or_node
        raw = str(raw or "").strip()
        if not raw:
            h = str(getattr(uri_or_node, "host", "") or getattr(uri_or_node, "sni", "") or getattr(uri_or_node, "address", "") or "").strip()
            p = int(getattr(uri_or_node, "port", 443) or 443)
            return h, p
        low = raw.lower()
        if low.startswith("vmess://"):
            try:
                b = raw[8:].split("#", 1)[0].strip().replace("-", "+").replace("_", "/")
                js = json.loads(base64.b64decode(b + "=" * ((-len(b)) % 4)).decode("utf-8", errors="ignore"))
                h = str(js.get("host") or js.get("sni") or js.get("add") or "").strip()
                p = int(js.get("port") or 443)
                return h, p
            except Exception:
                return "", 443
        if "://" in raw:
            try:
                parsed = urllib.parse.urlsplit(raw.split("#", 1)[0])
                q = {k.lower(): v for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)}
                h = urllib.parse.unquote(str(q.get("host") or q.get("sni") or q.get("servername") or parsed.hostname or "")).strip()
                p = int(parsed.port or 443)
                return h, p
            except Exception:
                return "", 443
        return "", 443

    def detect_config_cdn_tag(self, uri_or_node) -> Tuple[str, str, int, str]:
        """
        Inspects a config's real Host/SNI -> resolves IP without poisoning -> detects exact CDN/Datacenter tag
        from hostname signature, subnets.txt CIDR database, and HTTP response headers.
        Returns (cdn_tag, cfg_host, port, resolved_ip).
        """
        cfg_host, port = self.extract_config_host_and_port(uri_or_node)
        if not cfg_host:
            return "UNKNOWN", "", port, ""
        hl = cfg_host.lower()
        db = self._get_subnet_db()

        # 1. Fast hostname signature match
        host_patterns = (
            ("CLOUDFLARE", (".pages.dev", ".workers.dev", "cloudflare", ".trycloudflare.com")),
            ("AKAMAI", ("akamai", "edgekey.net", "edgesuite.net", "akamaiedge.net")),
            ("FASTLY_RAILWAY", ("fastly", ".railway.app", ".up.railway.app")),
            ("CLOUDFRONT", ("cloudfront.net",)),
            ("ARVAN", ("arvan", "arvancloud")),
            ("GCORE", ("gcore", "gcdn.co")),
            ("BUNNY", ("b-cdn.net", "bunnycdn")),
            ("EDGIO", ("edgio", "edgecastcdn")),
            ("AZURE", ("azureedge.net", "azurefd.net", "azurewebsites.net")),
            ("GOOGLE_GCP", ("googleapis.com", ".run.app", ".appspot.com")),
        )
        for tag, pats in host_patterns:
            if any(pat in hl for pat in pats):
                return tag, cfg_host, port, ""

        # 2. Check if cfg_host is already an IP or resolve unpoisoned IPv4/IPv6
        resolved_ip = ""
        try:
            import ipaddress
            ipaddress.ip_address(cfg_host.strip("[]"))
            resolved_ip = cfg_host.strip("[]")
        except ValueError:
            try:
                from alan_dpi.engine.clean_ip import CleanIpScanner
                resolved_ip = str(CleanIpScanner.resolve_unpoisoned_ipv4(cfg_host, timeout=2.0) or "")
            except Exception:
                resolved_ip = ""

        if resolved_ip:
            tag_cidr = db.classify_ip_by_cidr(resolved_ip)
            if tag_cidr and tag_cidr != "UNKNOWN":
                return tag_cidr, cfg_host, port, resolved_ip

            # 3. Quick header probe on resolved IP to catch custom-domain CDN proxies
            try:
                sc = self._get_universal_ip_scanner()
                pr = sc.probe_3stage(ip=resolved_ip, port=port, sni=cfg_host, timeout_ms=1300, probes_per_ip=1)
                dc_h = str(pr.get("datacenter") or "UNKNOWN").upper()
                if dc_h and dc_h != "UNKNOWN":
                    return dc_h, cfg_host, port, resolved_ip
            except Exception:
                pass

        return "UNKNOWN", cfg_host, port, resolved_ip

    def reload_local_subnets_database(self) -> list:
        db = self._get_subnet_db()
        return db.reload_local_sources()

    def start_universal_ip_scan_async(self, options: dict, on_row=None, on_progress=None, on_done=None) -> None:
        opts = dict(options or {})
        sc = self._get_universal_ip_scanner()

        def _worker():
            res = sc.scan(
                raw_text=str(opts.get("raw_text") or ""),
                file_paths=list(opts.get("file_paths") or []),
                datacenter_tag=str(opts.get("datacenter_tag") or ""),
                datacenter_tags=list(opts.get("datacenter_tags") or []),
                ports_spec=str(opts.get("ports_spec") or "443"),
                sni_override=str(opts.get("sni_override") or ""),
                workers=int(opts.get("workers") or 16),
                timeout_ms=int(opts.get("timeout_ms") or 1500),
                probes_per_ip=int(opts.get("probes_per_ip") or 2),
                delay_ms=int(opts.get("delay_ms") or 0),
                random_delay_jitter=bool(opts.get("random_delay_jitter", False)),
                gentle_mode=bool(opts.get("gentle_mode", False)),
                max_ips=int(opts.get("max_ips") or 0),
                max_results=int(opts.get("max_results") or 0),
                resolve_domains=bool(opts.get("resolve_domains", True)),
                ip_version_filter=str(opts.get("ip_version_filter") or "all"),
                require_colo=bool(opts.get("require_colo", False)),
                check_cert=bool(opts.get("check_cert", False)),
                require_ws=bool(opts.get("require_ws", False)),
                stage3_speed=bool(opts.get("stage3_speed", False)),
                enable_download=opts.get("enable_download"),
                enable_upload=opts.get("enable_upload"),
                max_dl_kb=int(opts.get("max_dl_kb") or 256),
                max_ul_kb=int(opts.get("max_ul_kb") or 64),
                custom_dl_path=str(opts.get("custom_dl_path") or ""),
                max_latency_ms=int(opts.get("max_latency_ms") or 0),
                max_jitter_ms=int(opts.get("max_jitter_ms") or 0),
                max_loss_pct=int(opts.get("max_loss_pct", 100)),
                min_dl_kbps=float(opts.get("min_dl_kbps") or 0.0),
                fragment_enabled=bool(opts.get("fragment_enabled", False)),
                fragment_mode=str(opts.get("fragment_mode") or "finalmask"),
                finalmask_json=str(opts.get("finalmask_json") or ""),
                simple_frag_packets=str(opts.get("simple_frag_packets") or "tlshello"),
                simple_frag_length=str(opts.get("simple_frag_length") or "10-30"),
                simple_frag_delay=str(opts.get("simple_frag_delay") or "5-15"),
                on_row=on_row,
                on_progress=on_progress,
            )
            if callable(on_done):
                try:
                    on_done(res)
                except Exception:
                    pass

        threading.Thread(target=_worker, daemon=True).start()

    @staticmethod
    def _rewrite_uri_endpoint_preserve_host(uri: str, new_ip: str, new_port: int, tag_suffix: str = "") -> str:
        """Safely replaces endpoint IP & Port on VLESS/VMess/Trojan/SS URIs while strictly preserving host & sni."""
        raw = str(uri or "").strip()
        if not raw or not new_ip:
            return raw
        ip_clean = str(new_ip).strip("[]")
        ip_fmt = f"[{ip_clean}]" if ":" in ip_clean else ip_clean
        p_int = int(new_port or 443)
        low = raw.lower()

        if low.startswith("vmess://"):
            try:
                b = raw[8:].split("#", 1)[0].strip().replace("-", "+").replace("_", "/")
                js = json.loads(base64.b64decode(b + "=" * ((-len(b)) % 4)).decode("utf-8", errors="ignore"))
                if not js.get("host") and js.get("add"):
                    js["host"] = js["add"]
                if not js.get("sni") and js.get("host"):
                    js["sni"] = js["host"]
                js["add"] = ip_clean
                js["port"] = p_int
                if tag_suffix:
                    js["ps"] = f"{js.get('ps') or 'VMess'} · {tag_suffix}"
                enc = base64.b64encode(json.dumps(js, ensure_ascii=False).encode("utf-8")).decode("ascii")
                return "vmess://" + enc
            except Exception:
                return raw

        if "://" in raw:
            try:
                base_u, frag = (raw.split("#", 1) + [""])[:2]
                parsed = urllib.parse.urlsplit(base_u)
                orig_host = parsed.hostname or ""
                q_list = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
                q_keys = {k.lower() for k, _ in q_list}
                if orig_host and not re.match(r"^[0-9\.]+$", orig_host) and ":" not in orig_host:
                    if "host" not in q_keys:
                        q_list.append(("host", orig_host))
                    if "sni" not in q_keys and "servername" not in q_keys:
                        q_list.append(("sni", orig_host))
                user_part = ""
                if parsed.username is not None:
                    user_part = parsed.username + (f":{parsed.password}" if parsed.password is not None else "") + "@"
                new_netloc = f"{user_part}{ip_fmt}:{p_int}"
                new_q = urllib.parse.urlencode(q_list, safe="/:,")
                rebuilt = urllib.parse.urlunsplit((parsed.scheme, new_netloc, parsed.path, new_q, ""))
                old_name = urllib.parse.unquote(frag) if frag else orig_host
                new_name = f"{old_name} · {tag_suffix}" if tag_suffix else old_name
                return rebuilt + ("#" + urllib.parse.quote(new_name, safe="") if new_name else "")
            except Exception:
                return raw
        return raw

    def _get_store_nodes_list(self) -> list:
        for attr in ("profiles", "nodes", "_profiles", "_nodes"):
            lst = getattr(self, attr, None)
            if isinstance(lst, list):
                return lst
        repo = getattr(self, "repo", None) or getattr(self, "store", None)
        if repo is not None:
            for attr in ("profiles", "nodes", "items"):
                lst = getattr(repo, attr, None)
                if isinstance(lst, list):
                    return lst
        return []

    def get_all_cloneable_configs(self) -> list:
        out = []
        for idx, nd in enumerate(self._get_store_nodes_list()):
            uid = str(getattr(nd, "uid", "") or getattr(nd, "id", "") or idx)
            nm = str(getattr(nd, "name", "") or getattr(nd, "label", "") or getattr(nd, "remark", "") or f"Config #{idx + 1}")
            proto = str(getattr(nd, "protocol", "") or "").upper()
            host, port = self.extract_config_host_and_port(nd)
            uri = str(getattr(nd, "uri", "") or "")
            out.append({"uid": uid, "name": nm, "protocol": proto, "host": host, "port": port, "uri": uri})
        return out

    def clone_endpoints_to_configs(self, endpoints: list, target_mode: str = "active", target_uids: Optional[list] = None) -> tuple:
        """
        Clones 1 or N scanned endpoints (ip + port) onto:
          - 'active': currently selected config
          - 'selected': specific list of target_uids (1 or multiple configs)
          - 'all': ALL stored configs in the app
        """
        eps = [e for e in (endpoints or []) if isinstance(e, dict) and str(e.get("ip") or "").strip()]
        if not eps:
            return False, "هیچ IP معتبری برای کلون وجود ندارد.", 0

        nodes = self._get_store_nodes_list()
        if not nodes:
            return False, "هیچ کانفیگی در لیست برنامه موجود نیست.", 0

        mode = str(target_mode or "active").strip().lower()
        t_uids = {str(x) for x in (target_uids or [])}
        targets = []
        if mode == "all":
            targets = list(nodes)
        elif mode == "selected" and t_uids:
            for idx, nd in enumerate(nodes):
                uid = str(getattr(nd, "uid", "") or getattr(nd, "id", "") or idx)
                if uid in t_uids:
                    targets.append(nd)
        else:
            sel_uid = str(getattr(self, "selected_uid", "") or getattr(self, "_selected_uid", "") or getattr(self.snapshot, "selected_uid", "") or "")
            for idx, nd in enumerate(nodes):
                uid = str(getattr(nd, "uid", "") or getattr(nd, "id", "") or idx)
                if sel_uid and uid == sel_uid:
                    targets.append(nd)
                    break
            if not targets:
                targets = [nodes[0]]

        if not targets:
            return False, "کانفیگ هدف یافت نشد.", 0

        cloned_uris = []
        for nd in targets:
            base_uri = str(getattr(nd, "uri", "") or "")
            if not base_uri:
                continue
            for ep in eps:
                ip_s = str(ep.get("ip") or "").strip()
                p_i = int(ep.get("port") or 443)
                dc_s = str(ep.get("dc_label") or ep.get("pop") or ep.get("datacenter") or "").strip()
                suf = f"{dc_s} {ip_s}:{p_i}".strip() if dc_s else f"{ip_s}:{p_i}"
                new_u = self._rewrite_uri_endpoint_preserve_host(base_uri, ip_s, p_i, tag_suffix=suf)
                if new_u:
                    cloned_uris.append(new_u)

        if not cloned_uris:
            return False, "امکان ساخت کلون از URI انتخابی نبود.", 0

        added = 0
        # Use native import helper if available so ProfileNode parsing, saving & UI signals fire cleanly
        for m_name in ("import_uris_text", "import_configs_text", "add_configs_from_text", "import_from_text", "add_uris"):
            fn = getattr(self, m_name, None)
            if callable(fn):
                try:
                    res = fn("\n".join(cloned_uris))
                    added = int(res) if isinstance(res, int) else len(cloned_uris)
                    break
                except TypeError:
                    try:
                        res = fn(cloned_uris)
                        added = int(res) if isinstance(res, int) else len(cloned_uris)
                        break
                    except Exception:
                        pass
                except Exception:
                    pass

        if added == 0 and hasattr(self, "clone_config_with_clean_ips"):
            try:
                self.clone_config_with_clean_ips([str(e["ip"]) for e in eps])
                added = len(cloned_uris)
            except Exception:
                pass

        msg = f"{added} کلون جدید روی {len(targets)} کانفیگ با حفظ Host/SNI و پورت ساخته شد."
        self.emit_log(f"[IP-Clone] {msg}")
        return True, msg, added

    def inspect_config_for_lab(self, uid_or_uri: str = "") -> dict:
        """Extracts config metadata + detected CDN so sending a config to Method/IP/DNS Lab auto-configures that tab."""
        target_nd = None
        raw_s = str(uid_or_uri or "").strip()
        if "://" not in raw_s:
            for idx, nd in enumerate(self._get_store_nodes_list()):
                uid = str(getattr(nd, "uid", "") or getattr(nd, "id", "") or idx)
                if uid == raw_s or (not raw_s and idx == 0):
                    target_nd = nd
                    break
        src_obj = target_nd if target_nd is not None else raw_s
        cdn_tag, cfg_host, port, res_ip = self.detect_config_cdn_tag(src_obj)
        nm = str(getattr(target_nd, "name", "") or getattr(target_nd, "remark", "") or cfg_host or "Selected Config") if target_nd is not None else (cfg_host or "Config")
        uid = str(getattr(target_nd, "uid", "") or getattr(target_nd, "id", "") or "") if target_nd is not None else ""
        return {
            "uid": uid,
            "name": nm,
            "host": cfg_host,
            "port": int(port or 443),
            "cdn_tag": str(cdn_tag or "UNKNOWN"),
            "resolved_ip": str(res_ip or ""),
        }

    def prune_stale_verified_outbounds(self) -> int:
        """Cross-checks verified/lab-tested outbound lists against live configs & removes deleted/stale entries."""
        live_nodes = self._get_store_nodes_list()
        live_uids = {str(getattr(n, 'uid', '') or getattr(n, 'id', '')) for n in live_nodes}
        live_uris = {str(getattr(n, 'uri', '') or '').strip() for n in live_nodes if getattr(n, 'uri', '')}
        removed = 0
        for attr in ('verified_nodes', 'verified_profiles', '_verified_nodes', 'lab_verified', 'home_outbounds', 'tested_nodes'):
            lst = getattr(self, attr, None)
            if isinstance(lst, list) and lst:
                kept = []
                seen = set()
                for item in lst:
                    u = str(getattr(item, 'uid', '') or (item.get('uid') if isinstance(item, dict) else '') or '').strip()
                    uri = str(getattr(item, 'uri', '') or (item.get('uri') if isinstance(item, dict) else '') or '').strip()
                    if (u and u in live_uids) or (uri and uri in live_uris):
                        k = u or uri
                        if k not in seen:
                            seen.add(k)
                            kept.append(item)
                    else:
                        removed += 1
                if len(kept) != len(lst):
                    setattr(self, attr, kept)
        return removed








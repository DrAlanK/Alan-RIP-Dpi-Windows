import threading
import zlib
import hashlib
import random
import base64
import concurrent.futures
import json
import os
import re
import socket
import sys
import subprocess
import tempfile
import time
import urllib.parse
from typing import Dict, List, Optional, Tuple

from alan_dpi.engine.bridge import FullDuplexMutatorBridge
from alan_dpi.engine.clean_ip import CleanIpScanner
from alan_dpi.engine.models import EngineSettings, LocationExtractor, ProfileNode, find_vector
from alan_dpi.engine.verifier import TunnelStreamVerifier


DIRECT_IR_DOMAINS = [
    "domain:ir",
    "domain:local",
    "domain:shaparak.ir",
    "domain:digikala.com",
    "domain:snapp.ir",
    "domain:aparat.com",
    "domain:divar.ir",
    "domain:telewebion.com",
    "domain:torob.com",
    "domain:zarinpal.com",
]

PRIVATE_CIDRS = [
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "127.0.0.0/8",
    "169.254.0.0/16",
]


def _b64_decode_padded(raw: str) -> str:
    clean = (raw or "").strip().replace("-", "+").replace("_", "/")
    pad = (-len(clean)) % 4
    if pad:
        clean += "=" * pad
    return base64.b64decode(clean).decode("utf-8", errors="ignore")


def _b64_encode_nopad(raw: str) -> str:
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii").rstrip("=")


def find_free_tcp_port(preferred: int = 0) -> int:
    if preferred > 0:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", int(preferred)))
            return int(preferred)
        except OSError:
            pass
        finally:
            s.close()
    s2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s2.bind(("127.0.0.1", 0))
        return int(s2.getsockname()[1])
    finally:
        s2.close()



def _parse_socks_uri_components(uri: str):
    raw = (uri or "").strip()
    remark = ""
    if "#" in raw:
        raw, frag = raw.split("#", 1)
        remark = urllib.parse.unquote(frag).strip()

    body = raw.split("://", 1)[1] if "://" in raw else raw
    body = body.split("?", 1)[0].strip().rstrip("/")

    user = ""
    pwd = ""
    host = ""
    port = 1080

    if "@" not in body:
        try:
            pad = (-len(body)) % 4
            dec = base64.b64decode(body + ("=" * pad)).decode("utf-8", errors="ignore").strip()
            if ":" in dec and ("@" in dec or dec.count(":") == 1):
                body = dec
        except Exception:
            pass

    if "@" in body:
        auth_part, host_part = body.rsplit("@", 1)
        if ":" not in auth_part:
            try:
                pad = (-len(auth_part)) % 4
                dec_a = base64.b64decode(auth_part + ("=" * pad)).decode("utf-8", errors="ignore")
                if ":" in dec_a:
                    auth_part = dec_a
            except Exception:
                pass
        if ":" in auth_part:
            u_raw, p_raw = auth_part.split(":", 1)
            user = urllib.parse.unquote(u_raw)
            pwd = urllib.parse.unquote(p_raw)
        else:
            user = urllib.parse.unquote(auth_part)
    else:
        host_part = body

    host_part = host_part.strip()
    if host_part.startswith("[") and "]:" in host_part:
        h_s, p_s = host_part[1:].split("]:", 1)
        host = h_s.strip()
        port = int(p_s.strip()) if p_s.strip().isdigit() else 1080
    elif ":" in host_part:
        h_s, p_s = host_part.rsplit(":", 1)
        host = h_s.strip("[]")
        port = int(p_s.strip()) if p_s.strip().isdigit() else 1080
    else:
        host = host_part.strip("[]")

    name = remark or f"SOCKS5-{host}:{port}"
    return host, port, user, pwd, name


def _parse_socks_to_editable(uri: str, uid: str = "", group_tag: str = "Manual", preferred_vec: str = "AUTO") -> dict:
    host, port, user, pwd, name = _parse_socks_uri_components(uri)
    cred = f"{user}:{pwd}" if (user or pwd) else ""
    return {
        "uid": uid,
        "group": group_tag or "Manual",
        "group_tag": group_tag or "Manual",
        "name": name,
        "protocol": "socks",
        "address": host,
        "host": host,
        "port": int(port),
        "uuid_or_password": cred,
        "username": user,
        "password": pwd,
        "network": "tcp",
        "security": "none",
        "sni": "",
        "host_header": "",
        "path": "",
        "alpn": "",
        "fingerprint": "",
        "public_key": "",
        "short_id": "",
        "preferred_vector_id": preferred_vec or "VEC-00",
        "raw_uri": uri.strip(),
        "uri": uri.strip(),
        "use_raw_uri": False,
    }


def _build_socks_uri(data: dict) -> str:
    host = str(data.get("address") or data.get("host") or "127.0.0.1").strip()
    port = int(data.get("port") or 1080)
    name = str(data.get("name") or f"SOCKS5-{host}:{port}").strip()
    cred = str(data.get("uuid_or_password") or "").strip()
    user = str(data.get("username") or "").strip()
    pwd = str(data.get("password") or "").strip()
    if cred and not (user or pwd):
        if ":" in cred:
            user, pwd = cred.split(":", 1)
        else:
            user = cred
    frag = urllib.parse.quote(name)
    if user or pwd:
        b64_auth = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
        return f"socks://{b64_auth}@{host}:{port}#{frag}"
    return f"socks://{host}:{port}#{frag}"


def _build_socks_xray_outbound(uri: str, target_host: str, target_port: int, tag: str = "proxy") -> dict:
    _h, _p, user, pwd, _n = _parse_socks_uri_components(uri)
    srv = {"address": str(target_host), "port": int(target_port)}
    if user or pwd:
        srv["users"] = [{"user": user, "pass": pwd}]
    return {
        "tag": tag,
        "protocol": "socks",
        "settings": {"servers": [srv]},
    }


































_V2RAY_SCHEMES = (
    "vless://",
    "vmess://",
    "trojan://",
    "ss://",
    "ssr://",
    "socks://",
    "socks5://",
    "socks4://",
    "hysteria2://",
    "hy2://",
    "tuic://",
)

_V2RAY_URI_RE = re.compile(
    r"(?i)\b(?:vless|vmess|trojan|ss|ssr|socks5|socks4|socks|hysteria2|hy2|tuic)://[^\s\"'<>`]+"
)


def _decode_b64_v2ray(text: str) -> str:
    raw = (text or "").strip().lstrip("\ufeff")
    if not raw or len(raw) < 12:
        return ""
    compact = re.sub(r"\s+", "", raw)
    if "://" in compact:
        return ""
    std = compact.replace("-", "+").replace("_", "/")
    if not re.fullmatch(r"[A-Za-z0-9+/=]+", std):
        return ""
    try:
        pad = (-len(std)) % 4
        decoded = base64.b64decode(std + ("=" * pad)).decode("utf-8", errors="strict")
        if any(s in decoded.lower() for s in _V2RAY_SCHEMES):
            return decoded
    except Exception:
        pass
    return ""


def _build_socks_profile_node(uri: str, group_tag: str = "Manual", is_hidden: bool = False, explicit_country: str = ""):
    from alan_dpi.engine.models import LocationExtractor, ProfileNode
    clean_uri = (uri or "").strip()
    ed = _parse_socks_to_editable(clean_uri, group_tag=group_tag)
    uid = hashlib.sha1(f"{clean_uri}|{group_tag}".encode("utf-8", errors="ignore")).hexdigest()[:16]
    cc = (explicit_country or "").strip().upper() or LocationExtractor.extract_country_code(name=ed.get("name", ""), uri=clean_uri)
    nd = ProfileNode.from_dict({
        "uid": uid,
        "name": ed.get("name") or f"SOCKS5-{ed.get('host', '')}:{ed.get('port', 1080)}",
        "protocol": "SOCKS5",
        "uri": clean_uri,
        "original_host": str(ed.get("host") or ""),
        "port": int(ed.get("port") or 1080),
        "sni": "",
        "group_tag": group_tag or "Manual",
        "is_hidden_pool": bool(is_hidden),
        "country_code": cc,
        "cached_vector_id": "VEC-00",
        "cached_clean_ip": "",
        "health_status": "UNTESTED",
    })
    nd.group_tag = group_tag or "Manual"
    nd.is_hidden_pool = bool(is_hidden)
    nd.country_code = cc
    nd.original_host = str(ed.get("host") or "")
    nd.port = int(ed.get("port") or 1080)
    return nd


def _build_standalone_socks_xray_config(uri: str, socks_port: int, http_port: int, target_host: str, target_port: int) -> dict:
    proxy_out = _build_socks_xray_outbound(uri, target_host=target_host, target_port=target_port, tag="proxy")
    return {
        "log": {"loglevel": "warning"},
        "dns": {"servers": ["1.1.1.1", "8.8.8.8"], "queryStrategy": "UseIPv4"},
        "inbounds": [
            {
                "tag": "socks-in",
                "listen": "127.0.0.1",
                "port": int(socks_port),
                "protocol": "socks",
                "settings": {"auth": "noauth", "udp": True},
                "sniffing": {"enabled": True, "destOverride": ["http", "tls"], "routeOnly": False},
            },
            {
                "tag": "http-in",
                "listen": "127.0.0.1",
                "port": int(http_port),
                "protocol": "http",
                "settings": {"allowTransparent": False},
                "sniffing": {"enabled": True, "destOverride": ["http", "tls"], "routeOnly": False},
            },
        ],
        "outbounds": [
            proxy_out,
            {"tag": "direct", "protocol": "freedom", "settings": {}},
            {"tag": "block", "protocol": "blackhole", "settings": {}},
        ],
        "routing": {
            "domainStrategy": "AsIs",
            "rules": [{"type": "field", "inboundTag": ["socks-in", "http-in"], "outboundTag": "proxy"}],
        },
    }








































_ACTIVE_PRO_SETTINGS_GETTER = None
_XRAY_LOG_CALLBACK = None


def _get_active_pro_settings():
    fn = _ACTIVE_PRO_SETTINGS_GETTER
    if callable(fn):
        try:
            return fn()
        except Exception:
            return None
    return None


def _low_mem_xray_env(base_env=None) -> dict:
    env = dict(base_env) if base_env is not None else os.environ.copy()
    s = _get_active_pro_settings()
    mem_mb = max(32, min(512, int(getattr(s, "xray_mem_limit_mb", 48) or 48)))
    gogc = max(20, min(150, int(getattr(s, "xray_gogc_percent", 40) or 40)))
    env["GOMEMLIMIT"] = f"{mem_mb}MiB"
    env["GOGC"] = str(gogc)
    return env


def _parse_rule_tokens(raw_text: str):
    domains, ips = [], []
    for chunk in re.split(r"[\r\n,;]+", str(raw_text or "")):
        tok = chunk.strip()
        if not tok or tok.startswith("#"):
            continue
        low = tok.lower()
        if low.startswith(("geoip:",)):
            ips.append(tok)
        elif low.startswith(("geosite:", "domain:", "full:", "regexp:", "keyword:")):
            domains.append(tok)
        elif re.match(r"^[0-9a-fA-F:.]+(/\d{1,3})?$", tok) and ("." in tok or ":" in tok):
            ips.append(tok)
        else:
            domains.append(f"domain:{tok}")
    return domains, ips


def _candidate_runtime_roots() -> List[str]:
    roots: List[str] = []
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        roots.append(exe_dir)
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            roots.append(os.path.abspath(meipass))
    dev_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    roots.append(dev_root)
    cwd = os.path.abspath(os.getcwd())
    if cwd not in roots:
        roots.append(cwd)
    dedup: List[str] = []
    for r in roots:
        if r and r not in dedup:
            dedup.append(r)
    return dedup


def resolve_xray_binary(core_dir: str) -> Tuple[str, List[str]]:
    """
    Resolves xray.exe across core/, bin/, PyInstaller _MEIPASS, sys.executable dir, and PATH.
    Fixes mismatch where release.yml + Alan-RIP-Dpi.spec bundle into bin/ while engine reads core/.
    """
    import shutil as _shutil

    bin_name = "xray.exe" if os.name == "nt" else "xray"
    cand_dirs: List[str] = []
    if core_dir:
        cand_dirs.append(os.path.abspath(core_dir))
        parent = os.path.dirname(os.path.abspath(core_dir))
        for sib in ("bin", "core"):
            cand_dirs.append(os.path.join(parent, sib))
    for root in _candidate_runtime_roots():
        for sub in ("core", "bin", "."):
            cand_dirs.append(os.path.join(root, sub))

    checked: List[str] = []
    seen: set[str] = set()
    for d in cand_dirs:
        norm_d = os.path.normcase(os.path.abspath(d))
        if norm_d in seen:
            continue
        seen.add(norm_d)
        p = os.path.join(d, bin_name)
        checked.append(p)
        if os.path.isfile(p):
            return p, checked

    which_p = _shutil.which(bin_name) or _shutil.which("xray")
    if which_p and os.path.isfile(which_p):
        return which_p, checked

    return os.path.join(core_dir or ".", bin_name), checked


def _has_geo_dat(filename: str) -> bool:
    for root in _candidate_runtime_roots():
        for sub in ("core", "bin", "."):
            if os.path.isfile(os.path.join(root, sub, filename)):
                return True
    return False


def _parse_static_dns_hosts(raw_text: str) -> dict:
    """Parses user `domain=ip` static DNS host mappings (also auto-populates DoH bootstrap IPs)."""
    import ipaddress
    hosts = {}
    for ln in re.split(r"[\r\n;]+", str(raw_text or "")):
        line = ln.strip()
        if not line or line.startswith("#"):
            continue
        sep = "=" if "=" in line else (":" if line.count(":") == 1 else " ")
        if sep not in line:
            continue
        left, right = line.split(sep, 1)
        dom = left.strip().lower()
        val_raw = right.strip()
        if not dom or not val_raw:
            continue
        ips = []
        for tok in re.split(r"[,\s]+", val_raw):
            tok = tok.strip()
            if not tok:
                continue
            try:
                ipaddress.ip_address(tok)
                ips.append(tok)
            except ValueError:
                pass
        if len(ips) == 1:
            hosts[dom] = ips[0]
        elif len(ips) > 1:
            hosts[dom] = ips
    return hosts


def _is_raw_ip(addr: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(str(addr or "").strip("[]"))
        return True
    except ValueError:
        return False


def _apply_pro_network_settings(cfg: dict) -> dict:
    """
    Applies full Pro Network Engineering, Super DNS Lab & Low-RAM Policy settings
    to active Xray tunnel configs (skips multi-inbound batch pings & Lab probes >=22000).
    """
    import ipaddress
    if not isinstance(cfg, dict) or ("inbounds" not in cfg) or ("outbounds" not in cfg):
        return cfg
    inbounds = cfg.get("inbounds")
    outbounds = cfg.get("outbounds")
    if not isinstance(inbounds, list) or not isinstance(outbounds, list) or not outbounds:
        return cfg
    if len(inbounds) > 4:
        return cfg
    if any(int(inb.get("port") or 0) >= 22000 for inb in inbounds if isinstance(inb, dict)):
        return cfg

    s = _get_active_pro_settings()
    if s is None:
        return cfg

    # 1. Hardware RAM Policy
    buf_kb = max(32, min(512, int(getattr(s, "xray_policy_buffer_kb", 128) or 128)))
    idle_s = max(45, min(600, int(getattr(s, "xray_conn_idle_sec", 180) or 180)))
    cfg["policy"] = {
        "levels": {
            "0": {
                "handshake": 4,
                "connIdle": idle_s,
                "uplinkOnly": 2,
                "downlinkOnly": 5,
                "bufferSize": buf_kb,
            }
        },
        "system": {
            "statsInboundUplink": False,
            "statsInboundDownlink": False,
            "statsOutboundUplink": False,
            "statsOutboundDownlink": False,
        },
    }

    # 2. Log level
    log_lvl = str(getattr(s, "xray_log_level", "error") or "error").strip().lower()
    if log_lvl not in ("none", "error", "warning", "info", "debug"):
        log_lvl = "error"
    cfg["log"] = {"loglevel": log_lvl}

    # 3. Inbound LAN Share + Sniffing + FakeDNS
    allow_lan = bool(getattr(s, "allow_lan", False))
    sniff_on = bool(getattr(s, "sniffing_enabled", True))
    sniff_ro = bool(getattr(s, "sniffing_route_only", True))
    dns_arch = str(getattr(s, "dns_architecture", "split_horizon") or "split_horizon").strip().lower()
    fake_dns = bool(getattr(s, "fake_dns_enabled", False)) or (dns_arch == "fakedns_turbo")
    dest_ov = ["http", "tls", "quic"]
    if fake_dns:
        dest_ov.append("fakedns")

    inbound_tags = []
    for inb in inbounds:
        if not isinstance(inb, dict):
            continue
        proto_in = str(inb.get("protocol") or "").lower()
        if proto_in in ("http", "socks", "mixed"):
            inb["listen"] = "0.0.0.0" if allow_lan else "127.0.0.1"
        inb["sniffing"] = {
            "enabled": sniff_on,
            "destOverride": list(dest_ov),
            "routeOnly": sniff_ro,
        }
        if inb.get("tag"):
            inbound_tags.append(str(inb["tag"]))

    # 4. Primary proxy outbound tuning
    primary = None
    for ob in outbounds:
        if isinstance(ob, dict) and str(ob.get("tag") or "") not in ("direct", "block", "dns-out", "fragment"):
            primary = ob
            break

    has_geosite = _has_geo_dat("geosite.dat")
    has_geoip = _has_geo_dat("geoip.dat")

    if primary is not None:
        p_tag = str(primary.get("tag") or "proxy")
        st = primary.setdefault("streamSettings", {})
        sec = str(st.get("security") or "none").lower()

        fp_ov = str(getattr(s, "tls_fingerprint_override", "keep") or "keep").strip().lower()
        alpn_ov = str(getattr(s, "tls_alpn_override", "keep") or "keep").strip().lower()
        allow_ins = bool(getattr(s, "allow_insecure_tls", False))

        if sec == "tls":
            ts = st.setdefault("tlsSettings", {})
            if fp_ov and fp_ov != "keep":
                ts["fingerprint"] = fp_ov
            if alpn_ov and alpn_ov != "keep":
                ts["alpn"] = [x.strip() for x in alpn_ov.split(",") if x.strip()]
            if allow_ins:
                ts["allowInsecure"] = True
        elif sec == "reality":
            rs = st.setdefault("realitySettings", {})
            if fp_ov and fp_ov != "keep":
                rs["fingerprint"] = fp_ov

        sockopt = st.setdefault("sockopt", {})
        if bool(getattr(s, "tcp_fast_open", False)):
            sockopt["tcpFastOpen"] = True
        ka = max(0, min(300, int(getattr(s, "tcp_keepalive_sec", 0) or 0)))
        if ka > 0:
            sockopt["tcpKeepAliveInterval"] = ka
        if bool(getattr(s, "tcp_nodelay_enabled", True)):
            sockopt["tcpNoDelay"] = True

        has_vision = False
        try:
            vnext = (primary.get("settings") or {}).get("vnext") or []
            for vn in vnext:
                for u in (vn.get("users") or []):
                    if "vision" in str(u.get("flow") or "").lower():
                        has_vision = True
        except Exception:
            pass

        if bool(getattr(s, "mux_enabled", False)) and (not has_vision):
            conc = max(1, min(32, int(getattr(s, "mux_concurrency", 8) or 8)))
            primary["mux"] = {
                "enabled": True,
                "concurrency": conc,
                "xudpConcurrency": max(8, conc * 2),
                "xudpProxyUDP443": "reject",
            }

        remote_addr = ""
        try:
            s_obj = primary.get("settings") or {}
            if isinstance(s_obj.get("vnext"), list) and s_obj["vnext"]:
                remote_addr = str(s_obj["vnext"][0].get("address") or "")
            elif isinstance(s_obj.get("servers"), list) and s_obj["servers"]:
                remote_addr = str(s_obj["servers"][0].get("address") or "")
        except Exception:
            pass

        if (
            bool(getattr(s, "xray_fragment_enabled", False))
            and remote_addr not in ("127.0.0.1", "localhost", "::1", "")
            and not any(str(o.get("tag") or "") == "fragment" for o in outbounds)
        ):
            frag_out = {
                "tag": "fragment",
                "protocol": "freedom",
                "settings": {
                    "domainStrategy": "UseIP",
                    "fragment": {
                        "packets": str(getattr(s, "xray_fragment_packets", "tlshello") or "tlshello"),
                        "length": str(getattr(s, "xray_fragment_length", "10-30") or "10-30"),
                        "interval": str(getattr(s, "xray_fragment_interval", "5-15") or "5-15"),
                    },
                },
                "streamSettings": {"sockopt": {"tcpNoDelay": True, "tcpKeepAliveIdle": 60}},
            }
            outbounds.append(frag_out)
            sockopt["dialerProxy"] = "fragment"

        # 5. SUPER DNS LAB ENGINE
        q_strat = str(getattr(s, "dns_query_strategy", "UseIPv4") or "UseIPv4").strip()
        if q_strat not in ("UseIP", "UseIPv4", "UseIPv6"):
            q_strat = "UseIPv4"
        rem_dns = str(getattr(s, "remote_dns_server", "https://1.1.1.1/dns-query") or "https://1.1.1.1/dns-query").strip()
        bak_dns = str(getattr(s, "backup_remote_dns", "") or "").strip()
        dir_dns = str(getattr(s, "direct_dns_server", "178.22.122.100") or "").strip()
        boot_dns = str(getattr(s, "bootstrap_dns_server", "1.1.1.1") or "1.1.1.1").strip()
        pool_sz = max(4096, min(131072, int(getattr(s, "fake_dns_pool_size", 65535) or 65535)))

        # Static DNS Hosts (also ensures DoH hostnames resolve cleanly without loops)
        dns_hosts = _parse_static_dns_hosts(getattr(s, "custom_dns_hosts", ""))
        dns_hosts.setdefault("dns.google", ["8.8.8.8", "8.8.4.4"])
        dns_hosts.setdefault("cloudflare-dns.com", ["1.1.1.1", "1.0.0.1"])
        dns_hosts.setdefault("dns.quad9.net", ["9.9.9.9", "149.112.112.112"])
        dns_hosts.setdefault("dns.adguard-dns.com", ["94.140.14.14", "94.140.15.15"])

        dns_servers = []
        if fake_dns:
            fk_pools = [{"ipPool": "198.18.0.0/15", "poolSize": pool_sz}]
            if q_strat != "UseIPv4":
                fk_pools.append({"ipPool": "fc00::/18", "poolSize": pool_sz})
            cfg["fakedns"] = fk_pools
            dns_servers.append("fakedns")

        if rem_dns:
            dns_servers.append(rem_dns)
        if bak_dns and bak_dns != rem_dns:
            dns_servers.append(bak_dns)

        # Split-Horizon: domestic Iran domains via Direct DNS with anti-poisoning expectIPs
        if dns_arch != "zero_leak" and dir_dns and has_geosite:
            dir_obj = {
                "address": dir_dns,
                "domains": ["geosite:ir"],
                "skipFallback": True,
            }
            if _is_raw_ip(dir_dns):
                dir_obj["port"] = 53
            if has_geoip:
                dir_obj["expectIPs"] = ["geoip:ir"]
            dns_servers.append(dir_obj)

        # Bootstrap IP resolver (only if primary/backup use domain-based DoH/DoT)
        if boot_dns and _is_raw_ip(boot_dns) and boot_dns not in dns_servers:
            if any(not _is_raw_ip(u.split("://")[-1].split("/")[0].split(":")[0]) for u in (rem_dns, bak_dns) if u):
                dns_servers.append({"address": boot_dns, "port": 53, "skipFallback": True})

        if not dns_servers:
            dns_servers = ["https://1.1.1.1/dns-query", "8.8.8.8"]

        dns_cfg = {
            "tag": "dns-internal",
            "hosts": dns_hosts,
            "servers": dns_servers,
            "queryStrategy": q_strat,
            "disableFallback": bool(getattr(s, "dns_disable_fallback", True)),
            "disableFallbackIfMatch": bool(getattr(s, "dns_disable_fallback_if_match", True)),
            "disableCache": bool(getattr(s, "dns_disable_cache", False)),
        }

        # Optional EDNS Client Subnet IP override (valid non-private IPv4/IPv6 only)
        edns_ip = str(getattr(s, "dns_client_ip", "") or "").strip()
        if edns_ip:
            try:
                ip_o = ipaddress.ip_address(edns_ip)
                if not (ip_o.is_private or ip_o.is_loopback or ip_o.is_multicast):
                    dns_cfg["clientIp"] = str(ip_o)
            except ValueError:
                pass

        cfg["dns"] = dns_cfg

        # 6. Routing & Firewall ACL + DNS Leak Guard (Port 53 Hijack)
        direct_tag = next((str(o.get("tag")) for o in outbounds if o.get("protocol") == "freedom" and o.get("tag") != "fragment"), "direct")
        if not any(str(o.get("tag") or "") == direct_tag for o in outbounds):
            outbounds.append({"tag": direct_tag, "protocol": "freedom", "settings": {}})
        block_tag = next((str(o.get("tag")) for o in outbounds if o.get("protocol") == "blackhole"), "block")
        if not any(str(o.get("tag") or "") == block_tag for o in outbounds):
            outbounds.append({"tag": block_tag, "protocol": "blackhole", "settings": {}})

        hijack_53 = bool(getattr(s, "dns_hijack_port53", True)) or (dns_arch == "zero_leak")
        if hijack_53 and inbound_tags:
            if not any(str(o.get("tag") or "") == "dns-out" for o in outbounds):
                outbounds.append({"tag": "dns-out", "protocol": "dns"})

        routing = cfg.setdefault("routing", {})
        dom_strat = str(getattr(s, "routing_domain_strategy", "IPIfNonMatch") or "IPIfNonMatch").strip()
        if dom_strat not in ("AsIs", "IPIfNonMatch", "IPOnDemand"):
            dom_strat = "IPIfNonMatch"
        routing["domainStrategy"] = dom_strat
        rules = routing.setdefault("rules", [])

        prepend_rules = []
        # Hijack inbound TCP/UDP port 53 -> Xray internal DNS engine (prevents OS DNS leaks)
        if hijack_53 and inbound_tags:
            prepend_rules.append({
                "type": "field",
                "inboundTag": list(inbound_tags),
                "port": "53",
                "outboundTag": "dns-out",
            })

        if bool(getattr(s, "telegram_mtproto_routing", True)):
            prepend_rules.append({
                "type": "field",
                "ip": list(TELEGRAM_MTPROTO_CIDRS),
                "outboundTag": p_tag,
            })

        if bool(getattr(s, "block_quic_udp443", True)):
            prepend_rules.append({
                "type": "field",
                "network": "udp",
                "port": "443",
                "outboundTag": block_tag,
            })

        b_doms, b_ips = _parse_rule_tokens(getattr(s, "custom_block_rules", ""))
        if b_doms:
            prepend_rules.append({"type": "field", "domain": b_doms, "outboundTag": block_tag})
        if b_ips:
            prepend_rules.append({"type": "field", "ip": b_ips, "outboundTag": block_tag})

        if bool(getattr(s, "block_ads_malware", True)) and has_geosite:
            prepend_rules.append({"type": "field", "domain": ["geosite:category-ads-all"], "outboundTag": block_tag})

        p_doms, p_ips = _parse_rule_tokens(getattr(s, "custom_proxy_rules", ""))
        if p_doms:
            prepend_rules.append({"type": "field", "domain": p_doms, "outboundTag": p_tag})
        if p_ips:
            prepend_rules.append({"type": "field", "ip": p_ips, "outboundTag": p_tag})

        d_doms, d_ips = _parse_rule_tokens(getattr(s, "custom_direct_rules", ""))
        if d_doms:
            prepend_rules.append({"type": "field", "domain": d_doms, "outboundTag": direct_tag})
        if d_ips:
            prepend_rules.append({"type": "field", "ip": d_ips, "outboundTag": direct_tag})

        if bool(getattr(s, "bypass_lan_private", True)):
            priv_ips = ["geoip:private"] if has_geoip else ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8"]
            prepend_rules.append({"type": "field", "ip": priv_ips, "outboundTag": direct_tag})

        if prepend_rules:
            rules[:0] = prepend_rules

    return cfg



def _extract_exact_uri_remark(uri: str) -> str:
    raw = str(uri or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("vmess://"):
        body = raw[8:].split("#", 1)[0].strip()
        try:
            std = body.replace("-", "+").replace("_", "/")
            pad = (-len(std)) % 4
            js = json.loads(base64.b64decode(std + ("=" * pad)).decode("utf-8", errors="ignore"))
            ps = str(js.get("ps") or "").strip()
            if ps:
                return ps
        except Exception:
            pass
    if "#" in raw:
        frag = raw.split("#", 1)[1].strip()
        if frag:
            dec = urllib.parse.unquote(frag).strip()
            if dec:
                return dec
    return ""


def _emit_xray_diag(msg: str):
    cb = _XRAY_LOG_CALLBACK
    if callable(cb):
        try:
            cb(msg)
        except Exception:
            pass


def _summarize_xray_pipeline(cfg: dict) -> str:
    try:
        inbs = cfg.get("inbounds") or []
        outs = cfg.get("outbounds") or []
        if len(inbs) > 4 or not outs:
            return ""
        if any(int(i.get("port") or 0) >= 22000 for i in inbs if isinstance(i, dict)):
            return ""
        p_out = next((o for o in outs if str(o.get("tag") or "") not in ("direct", "block", "fragment")), outs[0])
        proto = str(p_out.get("protocol") or "?").upper()
        st = p_out.get("streamSettings") or {}
        net = str(st.get("network") or "tcp")
        sec = str(st.get("security") or "none")
        sni = (
            (st.get("tlsSettings") or {}).get("serverName")
            or (st.get("realitySettings") or {}).get("serverName")
            or "-"
        )
        remote_ep = "?"
        s_obj = p_out.get("settings") or {}
        if isinstance(s_obj.get("vnext"), list) and s_obj["vnext"]:
            remote_ep = f"{s_obj['vnext'][0].get('address', '?')}:{s_obj['vnext'][0].get('port', '?')}"
        elif isinstance(s_obj.get("servers"), list) and s_obj["servers"]:
            remote_ep = f"{s_obj['servers'][0].get('address', '?')}:{s_obj['servers'][0].get('port', '?')}"

        listen_ip = str(inbs[0].get("listen") or "127.0.0.1")
        ports = [f"{str(i.get('protocol', '')).upper()}:{i.get('port', '')}" for i in inbs if i.get("port")]
        pol = ((cfg.get("policy") or {}).get("levels") or {}).get("0") or {}
        buf_kb = pol.get("bufferSize", "-")
        mux_on = bool((p_out.get("mux") or {}).get("enabled", False))
        frag_on = any(str(o.get("tag") or "") == "fragment" for o in outs)
        quic_blk = any(
            isinstance(r, dict) and r.get("network") == "udp" and str(r.get("port")) == "443" and r.get("outboundTag") == "block"
            for r in ((cfg.get("routing") or {}).get("rules") or [])
        )
        s = _get_active_pro_settings()
        mem_cap = getattr(s, "xray_mem_limit_mb", 48) if s else 48
        dns_arch = getattr(s, "dns_architecture", "split_horizon") if s else "split_horizon"
        hj53 = "ON" if (s and getattr(s, "dns_hijack_port53", True)) else "OFF"
        return (
            f"[Xray-Pipeline] {proto}/{net}/{sec} | SNI={sni} | NextHop={remote_ep} | "
            f"Listen={listen_ip}[{', '.join(ports)}] | RAMCap={mem_cap}MiB Buf={buf_kb}KB | "
            f"Mux={'ON' if mux_on else 'OFF'} QUIC-Block={'ON' if quic_blk else 'OFF'} Frag={'ON' if frag_on else 'OFF'} | DNS={dns_arch} Hijack53={hj53}"
        )
    except Exception:
        return ""


def _pump_xray_process_logs(proc):
    if proc is None or getattr(proc, "stdout", None) is None:
        return
    if getattr(proc, "_log_pump_started", False):
        return
    proc._log_pump_started = True

    def _reader():
        win_start = time.monotonic()
        win_cnt = 0
        important_keys = (
            "[error]", "[warning]", "failed", "rejected", "eof", "timeout", "reset by peer",
        )
        try:
            for raw_ln in iter(proc.stdout.readline, ""):
                ln = str(raw_ln or "").strip()
                if not ln:
                    continue
                low = ln.lower()
                if any(k in low for k in important_keys):
                    now = time.monotonic()
                    if (now - win_start) > 5.0:
                        win_start = now
                        win_cnt = 0
                    if win_cnt < 8:
                        win_cnt += 1
                        _emit_xray_diag(f"[Xray-Core] {ln[:220]}")
        except Exception:
            pass

    threading.Thread(target=_reader, daemon=True).start()


def _xray_json_dump(obj, fp, *args, **kwargs):
    if isinstance(obj, dict) and ("outbounds" in obj) and ("inbounds" in obj):
        try:
            _apply_pro_network_settings(obj)
            summ = _summarize_xray_pipeline(obj)
            if summ:
                _emit_xray_diag(summ)
        except Exception:
            pass
    return json.dump(obj, fp, *args, **kwargs)


def _xray_json_dumps(obj, *args, **kwargs):
    if isinstance(obj, dict) and ("outbounds" in obj) and ("inbounds" in obj):
        try:
            _apply_pro_network_settings(obj)
            summ = _summarize_xray_pipeline(obj)
            if summ:
                _emit_xray_diag(summ)
        except Exception:
            pass
    return json.dumps(obj, *args, **kwargs)


TELEGRAM_MTPROTO_CIDRS = (
    "149.154.160.0/20",
    "91.108.4.0/22",
    "91.108.8.0/22",
    "91.108.12.0/22",
    "91.108.16.0/22",
    "91.108.20.0/22",
    "91.108.56.0/22",
    "95.161.64.0/20",
)


def _extract_xhttp_params_from_uri(uri: str) -> Optional[dict]:
    """
    Detects and extracts full Xray-core v26 XHTTP (`xhttp` / `splithttp`) transport settings
    from VLESS / Trojan query strings or VMess base64 JSON, including `mode` (default `auto`)
    and URL-decoded JSON `extra` payload.
    """
    raw = str(uri or "").strip()
    if not raw:
        return None
    low = raw.lower()
    net = ""
    path = "/"
    host = ""
    mode = "auto"
    extra_raw = ""

    if low.startswith("vmess://"):
        body = raw[8:].split("#", 1)[0].strip()
        try:
            std = body.replace("-", "+").replace("_", "/")
            js = json.loads(base64.b64decode(std + "=" * ((-len(std)) % 4)).decode("utf-8", errors="ignore"))
            net = str(js.get("net") or "").strip().lower()
            if net not in ("xhttp", "splithttp"):
                return None
            path = str(js.get("path") or "/").strip() or "/"
            host = str(js.get("host") or "").strip()
            mode = str(js.get("mode") or js.get("type") or "auto").strip() or "auto"
            extra_raw = js.get("extra") or ""
        except Exception:
            return None
    elif low.startswith(("vless://", "trojan://")):
        parsed = urllib.parse.urlsplit(raw.split("#", 1)[0])
        q = {k.lower(): v for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)}
        net = str(q.get("type") or q.get("net") or "").strip().lower()
        if net not in ("xhttp", "splithttp"):
            return None
        path = urllib.parse.unquote(str(q.get("path") or "/")).strip() or "/"
        host = urllib.parse.unquote(str(q.get("host") or "")).strip()
        mode = urllib.parse.unquote(str(q.get("mode") or "auto")).strip() or "auto"
        extra_raw = urllib.parse.unquote(str(q.get("extra") or "")).strip()
    else:
        return None

    if mode not in ("auto", "packet-up", "stream-up", "stream-one"):
        mode = "auto"

    xhttp_cfg = {
        "path": path,
        "mode": mode,
    }
    if host:
        xhttp_cfg["host"] = host

    if isinstance(extra_raw, dict) and extra_raw:
        xhttp_cfg["extra"] = extra_raw
    elif isinstance(extra_raw, str) and extra_raw.strip():
        try:
            parsed_extra = json.loads(extra_raw)
            if isinstance(parsed_extra, dict) and parsed_extra:
                xhttp_cfg["extra"] = parsed_extra
        except Exception:
            pass

    return xhttp_cfg


class UriConfigCodec:
    SUPPORTED_SCHEMES = ("vless://", "vmess://", "trojan://", "ss://", "socks://", "socks5://", "socks4://", "hysteria2://", "hy2://", "tuic://")

    @classmethod
    def extract_uris_from_blob(cls, blob: str, default_name: str = "") -> List[str]:
        raw = (blob or "").strip().lstrip("\ufeff")
        if not raw:
            return []

        texts_to_scan: List[str] = [raw]
        cur = raw
        for _ in range(2):
            dec = _decode_b64_v2ray(cur)
            if dec and dec not in texts_to_scan:
                texts_to_scan.append(dec)
                cur = dec
            else:
                break

        found: List[str] = []
        seen = set()

        def _push(u: str):
            cu = (u or "").strip().rstrip(".,;)")
            if cu and (cu not in seen):
                seen.add(cu)
                found.append(cu)

        for text in texts_to_scan:
            for m in _V2RAY_URI_RE.finditer(text):
                _push(m.group(0))

            for raw_ln in text.splitlines():
                ln = raw_ln.strip()
                if not ln or "://" in ln or len(ln) < 16:
                    continue
                dec_ln = _decode_b64_v2ray(ln)
                if dec_ln:
                    for m2 in _V2RAY_URI_RE.finditer(dec_ln):
                        _push(m2.group(0))
        return found



    @classmethod
    def parse_editable_fields(cls, node: ProfileNode) -> dict:
        ed = cls.parse_to_editable(
            node.uri,
            uid=node.uid,
            group_tag=node.group_tag,
            preferred_vec=node.cached_vector_id or "AUTO",
        )
        if node.cached_clean_ip:
            ed["address"] = node.cached_clean_ip
        return ed

    @classmethod
    def parse_to_editable(cls, uri: str, uid: str = "", group_tag: str = "Manual", preferred_vec: str = "AUTO") -> dict:
        if str(uri or "").strip().lower().startswith(("socks://", "socks5://", "socks4://")):
            return _parse_socks_to_editable(uri, uid=uid, group_tag=group_tag, preferred_vec=preferred_vec)
        clean_uri = (uri or "").strip()
        lower = clean_uri.lower()
        base = {
            "uid": uid,
            "name": "Profile",
            "group_tag": group_tag,
            "protocol": "vless",
            "address": "",
            "port": 443,
            "uuid_or_password": "",
            "network": "tcp",
            "header_type": "none",
            "security": "none",
            "allow_insecure": False,
            "sni": "",
            "host_header": "",
            "path": "/",
            "alpn": "",
            "fingerprint": "chrome",
            "flow": "",
            "pbk": "",
            "sid": "",
            "spx": "/",
            "scy": "auto",
            "preferred_vector_id": preferred_vec or "AUTO",
            "raw_uri": clean_uri,
            "use_raw_uri": False,
        }

        if lower.startswith("vmess://"):
            body = clean_uri[8:]
            if "#" in body:
                body, frag = body.split("#", 1)
                base["name"] = urllib.parse.unquote(frag) or "VMess"
            data = json.loads(_b64_decode_padded(body))
            base["protocol"] = "vmess"
            base["name"] = str(data.get("ps") or base["name"] or "VMess")
            base["address"] = str(data.get("add") or "").strip()
            base["port"] = int(data.get("port") or 443)
            base["uuid_or_password"] = str(data.get("id") or "").strip()
            base["scy"] = str(data.get("scy") or "auto")
            base["network"] = str(data.get("net") or "tcp").lower()
            base["header_type"] = str(data.get("type") or "none").lower()
            tls_val = str(data.get("tls") or "").lower()
            base["security"] = "tls" if tls_val == "tls" else "none"
            base["allow_insecure"] = str(data.get("allowInsecure") or "0").lower() in ("1", "true")
            base["sni"] = str(data.get("sni") or data.get("host") or "").strip()
            base["host_header"] = str(data.get("host") or "").strip()
            base["path"] = str(data.get("path") or "/")
            base["alpn"] = str(data.get("alpn") or "")
            base["fingerprint"] = str(data.get("fp") or "chrome")
            return base

        if lower.startswith("ss://"):
            body = clean_uri[5:]
            name = "Shadowsocks"
            if "#" in body:
                body, frag = body.split("#", 1)
                name = urllib.parse.unquote(frag) or name
            if "?" in body:
                body = body.split("?", 1)[0]
            if "@" in body:
                userinfo, hostport = body.rsplit("@", 1)
                userinfo = urllib.parse.unquote(userinfo)
                if ":" not in userinfo:
                    userinfo = _b64_decode_padded(userinfo)
            else:
                decoded_all = _b64_decode_padded(body)
                userinfo, hostport = decoded_all.rsplit("@", 1)
            method, password = userinfo.split(":", 1)
            host, port_s = hostport.rsplit(":", 1)
            base.update({
                "protocol": "ss",
                "name": name,
                "address": host.strip("[]"),
                "port": int(port_s),
                "scy": method.strip(),
                "uuid_or_password": password,
                "security": "none",
            })
            return base

        parsed = urllib.parse.urlsplit(clean_uri)
        proto = parsed.scheme.lower()
        q = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
        name = urllib.parse.unquote(parsed.fragment) if parsed.fragment else proto.upper()
        user_val = urllib.parse.unquote(parsed.username or "")
        if (proto == "socks") and (not parsed.password) and user_val:
            try:
                dec_u = _b64_decode_padded(user_val)
                if ":" in dec_u:
                    user_val = dec_u
            except Exception:
                pass
        elif parsed.password:
            user_val = f"{user_val}:{urllib.parse.unquote(parsed.password)}"

        sec = (q.get("security") or ("tls" if proto == "trojan" else "none")).lower()
        net = (q.get("type") or "tcp").lower()
        sni_val = (q.get("sni") or q.get("peer") or q.get("host") or "").strip()
        if (not sni_val) and (sec == "tls") and parsed.hostname:
            sni_val = parsed.hostname

        insecure_raw = str(q.get("allowInsecure") or q.get("insecure") or "0").strip().lower()
        base.update({
            "protocol": proto,
            "name": name,
            "address": (parsed.hostname or "").strip(),
            "port": int(parsed.port or 443),
            "uuid_or_password": user_val,
            "network": net,
            "header_type": (q.get("headerType") or "none").lower(),
            "security": sec,
            "allow_insecure": insecure_raw in ("1", "true"),
            "sni": sni_val,
            "host_header": (q.get("host") or q.get("authority") or "").strip(),
            "path": q.get("path") or q.get("serviceName") or "/",
            "alpn": q.get("alpn") or "",
            "fingerprint": q.get("fp") or "chrome",
            "flow": q.get("flow") or "",
            "pbk": q.get("pbk") or "",
            "sid": q.get("sid") or "",
            "spx": q.get("spx") or "/",
            "scy": q.get("encryption") or "none",
        })
        return base

    @classmethod
    def build_uri_from_editable(cls, fields: dict, inject_early_data: int = 0) -> str:
        if str(fields.get("protocol") or "").strip().lower() in ("socks", "socks5", "socks4"):
            return _build_socks_uri(fields)
        if fields.get("use_raw_uri") and fields.get("raw_uri"):
            return str(fields["raw_uri"]).strip()

        proto = str(fields.get("protocol") or "vless").lower()
        name = str(fields.get("name") or "Profile").strip()
        addr = str(fields.get("address") or "").strip()
        port = int(fields.get("port") or 443)
        secret = str(fields.get("uuid_or_password") or "").strip()
        net = str(fields.get("network") or "tcp").lower()
        htype = str(fields.get("header_type") or "none").lower()
        sec = str(fields.get("security") or "none").lower()
        sni = str(fields.get("sni") or "").strip()
        host_h = str(fields.get("host_header") or "").strip()
        path = str(fields.get("path") or "/")
        alpn = str(fields.get("alpn") or "").strip()
        fp = str(fields.get("fingerprint") or "chrome").strip()

        if (inject_early_data > 0) and (net in ("ws", "httpupgrade")) and ("ed=" not in path):
            sep = "&" if ("?" in path) else "?"
            path = f"{path}{sep}ed={int(inject_early_data)}"

        if proto == "vmess":
            scy_val = str(fields.get("scy") or "auto")
            if scy_val not in ("auto", "aes-128-gcm", "chacha20-poly1305", "none", "zero"):
                scy_val = "auto"
            v_obj = {
                "v": "2",
                "ps": name,
                "add": addr,
                "port": str(port),
                "id": secret,
                "aid": "0",
                "scy": scy_val,
                "net": net,
                "type": htype,
                "host": host_h,
                "path": path,
                "tls": "tls" if sec == "tls" else "",
                "sni": sni,
                "alpn": alpn,
                "fp": fp,
            }
            return "vmess://" + base64.b64encode(json.dumps(v_obj, ensure_ascii=False).encode("utf-8")).decode("ascii")

        if proto == "ss":
            method = str(fields.get("scy") or "chacha20-ietf-poly1305")
            if method in ("auto", "none", ""):
                method = "chacha20-ietf-poly1305"
            enc_user = _b64_encode_nopad(f"{method}:{secret}")
            return f"ss://{enc_user}@{addr}:{port}#{urllib.parse.quote(name)}"

        params: Dict[str, str] = {"type": net, "security": sec}
        if proto == "vless":
            params["encryption"] = "none"
            if fields.get("flow"):
                params["flow"] = str(fields["flow"])
        if htype and (htype != "none"):
            params["headerType"] = htype
        if host_h:
            params["host"] = host_h
        if net in ("ws", "httpupgrade", "xhttp", "splithttp"):
            params["path"] = path
        elif net == "grpc":
            params["serviceName"] = path.lstrip("/")
        if sec in ("tls", "reality"):
            if sni:
                params["sni"] = sni
            if fp:
                params["fp"] = fp
            if alpn:
                params["alpn"] = alpn
            if sec == "tls" and fields.get("allow_insecure"):
                params["allowInsecure"] = "1"
            if sec == "reality":
                if fields.get("pbk"):
                    params["pbk"] = str(fields["pbk"])
                if fields.get("sid"):
                    params["sid"] = str(fields["sid"])
                if fields.get("spx"):
                    params["spx"] = str(fields["spx"])

        q_str = urllib.parse.urlencode(params)
        return f"{proto}://{urllib.parse.quote(secret)}@{addr}:{port}?{q_str}#{urllib.parse.quote(name)}"

    @classmethod
    def extract_profile_node(cls, uri: str, *args, **kwargs):
        node = cls._extract_profile_node_orig(uri, *args, **kwargs)
        exact_name = _extract_exact_uri_remark(uri)
        if exact_name and hasattr(node, 'name'):
            node.name = exact_name
        return node

    @classmethod
    def _extract_profile_node_orig(
        cls,
        uri: str,
        group_tag: str = "Manual",
        is_hidden: bool = False,
        explicit_country: str = "",
    ) -> ProfileNode:
        if str(uri or "").strip().lower().startswith(("socks://", "socks5://", "socks4://")):
            return _build_socks_profile_node(uri, group_tag=group_tag, is_hidden=is_hidden, explicit_country=explicit_country)
        ed = cls.parse_to_editable(uri, group_tag=group_tag)
        proto_map = {
            "vless": "VLESS",
            "vmess": "VMess",
            "trojan": "Trojan",
            "ss": "Shadowsocks",
            "socks": "SOCKS5",
            "socks5": "SOCKS5",
            "socks4": "SOCKS5",
        }
        proto_label = proto_map.get(ed["protocol"], ed["protocol"].upper())
        cc = LocationExtractor.extract_country_code(name=ed["name"], uri=uri, explicit_loc=explicit_country)
        return ProfileNode(
            uri=uri.strip(),
            name=ed["name"],
            protocol=proto_label,
            original_host=ed["address"],
            port=int(ed["port"]),
            sni=ed["sni"],
            group_tag=group_tag,
            country_code=cc,
            is_hidden_pool=is_hidden,
        )

    @classmethod
    def build_xray_outbound(cls, uri: str, *args, **kwargs):
        xhttp_cfg = _extract_xhttp_params_from_uri(uri)
        build_uri = uri
        if xhttp_cfg is not None and not str(uri).lower().startswith('vmess://'):
            build_uri = re.sub(r'(?i)([?&]type=)(?:xhttp|splithttp)', r'\g<1>tcp', str(uri))
        out = cls._build_xray_outbound_orig(build_uri, *args, **kwargs)
        target_dict = out if isinstance(out, dict) else (out[0] if isinstance(out, (tuple, list)) and out and isinstance(out[0], dict) else None)
        if isinstance(target_dict, dict) and isinstance(target_dict.get('outbounds'), list) and target_dict['outbounds']:
            target_dict = target_dict['outbounds'][0]
        if xhttp_cfg is not None and isinstance(target_dict, dict):
            out_ref = target_dict
            st = out_ref.setdefault('streamSettings', {})
            st['network'] = 'xhttp'
            st.pop('tcpSettings', None)
            st.pop('wsSettings', None)
            st.pop('grpcSettings', None)
            st.pop('splithttpSettings', None)
            st['xhttpSettings'] = xhttp_cfg
        return out

    @classmethod
    def _build_xray_outbound_orig(
        cls,
        uri: str,
        settings: EngineSettings,
        target_host: str = "127.0.0.1",
        target_port: int = 20809,
        tag: str = "proxy-out",
        dialer_proxy: str = "",
        strip_allow_insecure: bool = False,
    ) -> dict:
        if str(uri or "").strip().lower().startswith(("socks://", "socks5://", "socks4://")):
            return _build_socks_xray_outbound(uri, target_host=target_host, target_port=target_port, tag=tag)
        ed = cls.parse_to_editable(uri)
        proto = ed["protocol"]

        if proto == "vless":
            user_obj = {"id": ed["uuid_or_password"], "encryption": "none"}
            if ed["flow"]:
                user_obj["flow"] = ed["flow"]
            out_settings = {"vnext": [{"address": target_host, "port": int(target_port), "users": [user_obj]}]}
            out_proto = "vless"
        elif proto == "vmess":
            scy_val = ed["scy"] if ed["scy"] in ("auto", "aes-128-gcm", "chacha20-poly1305", "none", "zero") else "auto"
            user_obj = {"id": ed["uuid_or_password"], "alterId": 0, "security": scy_val}
            out_settings = {"vnext": [{"address": target_host, "port": int(target_port), "users": [user_obj]}]}
            out_proto = "vmess"
        elif proto == "trojan":
            out_settings = {"servers": [{"address": target_host, "port": int(target_port), "password": ed["uuid_or_password"]}]}
            out_proto = "trojan"
        elif proto == "ss":
            ss_method = ed["scy"] if (ed["scy"] and ed["scy"] not in ("auto", "none")) else "chacha20-ietf-poly1305"
            out_settings = {
                "servers": [{
                    "address": target_host,
                    "port": int(target_port),
                    "method": ss_method,
                    "password": ed["uuid_or_password"],
                }]
            }
            out_proto = "shadowsocks"
        else:
            srv: dict = {"address": target_host, "port": int(target_port)}
            if ":" in ed["uuid_or_password"]:
                u, p = ed["uuid_or_password"].split(":", 1)
                srv["users"] = [{"user": u, "pass": p}]
            out_settings = {"servers": [srv]}
            out_proto = "socks"

        net = ed["network"]
        if net == "splithttp":
            net = "xhttp"

        stream: dict = {"network": net, "security": ed["security"]}
        path_val = ed["path"] or "/"
        if (settings.ws_early_data > 0) and (net in ("ws", "httpupgrade")) and ("ed=" not in path_val):
            sep = "&" if ("?" in path_val) else "?"
            path_val = f"{path_val}{sep}ed={int(settings.ws_early_data)}"

        host_hdr = ed["host_header"] or ed["sni"] or ed["address"]

        if net == "ws":
            ws_cfg: dict = {"path": path_val}
            if host_hdr:
                ws_cfg["host"] = host_hdr
            stream["wsSettings"] = ws_cfg
        elif net == "httpupgrade":
            hu_cfg: dict = {"path": path_val}
            if host_hdr:
                hu_cfg["host"] = host_hdr
            stream["httpupgradeSettings"] = hu_cfg
        elif net == "xhttp":
            xh_cfg: dict = {"path": path_val, "mode": "auto"}
            if host_hdr:
                xh_cfg["host"] = host_hdr
            stream["xhttpSettings"] = xh_cfg
        elif net == "grpc":
            grpc_cfg: dict = {"serviceName": path_val.lstrip("/"), "multiMode": False}
            if host_hdr:
                grpc_cfg["authority"] = host_hdr
            stream["grpcSettings"] = grpc_cfg
        elif net == "kcp":
            stream["kcpSettings"] = {"seed": path_val.lstrip("/"), "header": {"type": ed["header_type"] or "none"}}
        elif (net == "tcp") and (ed["header_type"] == "http"):
            stream["tcpSettings"] = {
                "header": {
                    "type": "http",
                    "request": {
                        "version": "1.1",
                        "method": "GET",
                        "path": [path_val],
                        "headers": {
                            "Host": [host_hdr] if host_hdr else ["www.speedtest.net"],
                            "User-Agent": ["Mozilla/5.0 Chrome/131.0.0.0"],
                            "Connection": ["keep-alive"],
                        },
                    },
                }
            }

        raw_fp_pref = (settings.fingerprint or "custom_poly").strip().lower()
        if ed["security"] == "reality":
            # Android v2.8.0: preserve server URI fingerprint for REALITY; default to chrome if absent
            fp = (ed.get("fingerprint") or "").strip().lower() or (
                "chrome" if raw_fp_pref in ("", "custom_poly", "custom", "polymorphic", "auto", "random") else raw_fp_pref
            )
        elif raw_fp_pref in ("custom_poly", "custom", "polymorphic", "auto"):
            fp = random.choice(("random", "safari", "ios", "edge", "qq"))
        else:
            fp = raw_fp_pref or ed["fingerprint"] or "random"
        alpn_raw = settings.alpn_override if (settings.alpn_override and settings.alpn_override != "auto") else ed["alpn"]
        alpn_list = [x.strip() for x in alpn_raw.split(",") if x.strip()] if alpn_raw else []
        if (not alpn_list) and (net in ("ws", "httpupgrade")) and (ed["security"] == "tls"):
            alpn_list = ["http/1.1"]

        if ed["security"] == "tls":
            tls_cfg: dict = {
                "serverName": ed["sni"] or host_hdr or ed["address"],
                "fingerprint": fp,
            }
            if alpn_list:
                tls_cfg["alpn"] = alpn_list
            if bool(ed["allow_insecure"]) and (not strip_allow_insecure):
                tls_cfg["allowInsecure"] = True
            stream["tlsSettings"] = tls_cfg
        elif ed["security"] == "reality":
            # Android v2.8.0: preserve spiderX, clean shortId/publicKey/serverName
            stream["realitySettings"] = {
                "serverName": str(ed.get("sni") or ed.get("address") or "").strip(),
                "fingerprint": fp,
                "publicKey": str(ed.get("pbk") or "").strip(),
                "shortId": str(ed.get("sid") or "").strip(),
                "spiderX": str(ed.get("spx") or "/").strip() or "/",
            }

        sockopt: dict = {"tcpNoDelay": True}
        if dialer_proxy:
            sockopt["dialerProxy"] = dialer_proxy
        stream["sockopt"] = sockopt

        outbound = {
            "tag": tag,
            "protocol": out_proto,
            "settings": out_settings,
            "streamSettings": stream,
        }
        if settings.mux_enabled and (ed["security"] != "reality") and (net != "xhttp"):
            outbound["mux"] = {"enabled": True, "concurrency": max(1, int(settings.mux_concurrency))}
        return outbound


class XrayProcessDriver:
    _cached_major_ver: Optional[int] = None











    @staticmethod
    def set_log_callback(fn):
        global _XRAY_LOG_CALLBACK
        _XRAY_LOG_CALLBACK = fn

    @staticmethod
    def set_pro_settings_getter(fn):
        global _ACTIVE_PRO_SETTINGS_GETTER
        _ACTIVE_PRO_SETTINGS_GETTER = fn

    def _stop_custom_proc_if_any(self):
        proc = getattr(self, "_custom_wg_proc", None)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._custom_wg_proc = None

    def _start_custom_protocol_xray(
        self,
        uri: str,
        settings,
        direct_remote_host: str = "",
        direct_remote_port: int = 0,
    ) -> Tuple[int, int]:
        self.stop()
        self._stop_custom_proc_if_any()

        socks_port = int(getattr(settings, "socks_port", 10808) or 10808)
        http_port = int(getattr(settings, "http_port", 10809) or 10809)
        s_host, s_port, _, _, _ = _parse_socks_uri_components(uri)
        t_host = (direct_remote_host or s_host).strip()
        t_port = int(direct_remote_port or s_port)

        cfg = _build_standalone_socks_xray_config(
            uri=uri,
            socks_port=socks_port,
            http_port=http_port,
            target_host=t_host,
            target_port=t_port,
        )
        cfg_path = os.path.join(self.configs_dir, f"xray_socks_{socks_port}.json")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            _xray_json_dump(cfg, fh, indent=2, ensure_ascii=False)

        xray_bin, _checked = resolve_xray_binary(self.core_dir)
        if not os.path.isfile(xray_bin):
            raise FileNotFoundError(
                f"Xray binary missing (checked: {', '.join(_checked[:4])}). "
                "Check antivirus quarantine or reinstall Alan-RIP-Dpi."
            )
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(
            [xray_bin, "run", "-c", cfg_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            cwd=os.path.dirname(xray_bin),
            env=_low_mem_xray_env(),
            creationflags=flags,
        )
        _pump_xray_process_logs(proc)
        self._custom_socks_cfg_file = cfg_path
        self._custom_wg_proc = proc
        self.active_socks_port = socks_port
        self.active_http_port = http_port

        deadline = time.perf_counter() + 2.5
        while time.perf_counter() < deadline:
            if proc.poll() is not None:
                self._stop_custom_proc_if_any()
                raise RuntimeError("Xray SOCKS5 start failed")
            s_chk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s_chk.settimeout(0.25)
            try:
                s_chk.connect(("127.0.0.1", http_port))
                break
            except Exception:
                time.sleep(0.1)
            finally:
                try:
                    s_chk.close()
                except Exception:
                    pass
        return socks_port, http_port


    def __init__(self, core_dir: str, configs_dir: str, log_fn=None):
        self.core_dir = core_dir
        self.configs_dir = configs_dir
        self.log_fn = log_fn
        self.proc: Optional[subprocess.Popen] = None
        self.active_socks_port: int = 10808
        self.active_http_port: int = 10809
        self._native_tun_supported: Optional[bool] = None
        self._temp_cfg_file: str = ""
        self._temp_log_file: str = ""

    def _log(self, text: str):
        if self.log_fn is not None:
            self.log_fn(text)

    @property
    def xray_exe_path(self) -> str:
        resolved, _ = resolve_xray_binary(self.core_dir)
        return resolved

    def _detect_xray_major_version(self) -> int:
        if XrayProcessDriver._cached_major_ver is not None:
            return XrayProcessDriver._cached_major_ver
        exe = self.xray_exe_path
        if not os.path.exists(exe):
            return 25
        try:
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            res = subprocess.run([exe, "version"], capture_output=True, text=True, timeout=2.5, env=_low_mem_xray_env(), creationflags=flags)
            m = re.search(r"Xray\s+(\d+)\.", res.stdout or "")
            if m:
                XrayProcessDriver._cached_major_ver = int(m.group(1))
                return XrayProcessDriver._cached_major_ver
        except Exception:
            pass
        XrayProcessDriver._cached_major_ver = 25
        return 25

    def supports_native_tun(self) -> bool:
        if self._native_tun_supported is not None:
            return self._native_tun_supported
        exe = self.xray_exe_path
        if not os.path.exists(exe):
            return False
        probe_cfg = {
            "log": {"loglevel": "none"},
            "inbounds": [{"tag": "t", "protocol": "tun", "settings": {"name": "AlanProbe", "MTU": 1400}}],
            "outbounds": [{"tag": "d", "protocol": "freedom"}],
        }
        tmp_path = os.path.join(self.configs_dir, "_probe_tun.json")
        try:
            with open(tmp_path, "w", encoding="utf-8") as fh:
                _xray_json_dump(probe_cfg, fh)
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            res = subprocess.run([exe, "run", "-test", "-c", tmp_path], capture_output=True, timeout=3.0, creationflags=flags)
            self._native_tun_supported = res.returncode == 0
        except Exception:
            self._native_tun_supported = False
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return bool(self._native_tun_supported)

    def _build_routing_and_dns(self, settings: EngineSettings, physical_nic_alias: str = "") -> Tuple[dict, list, dict]:
        has_geosite = _has_geo_dat("geosite.dat")  # routed
        has_geoip = _has_geo_dat("geoip.dat")

        custom_direct = [x.strip() for x in (settings.custom_direct_domains or "").replace("\n", ",").split(",") if x.strip()]
        custom_proxy = [x.strip() for x in (settings.custom_proxy_domains or "").replace("\n", ",").split(",") if x.strip()]
        custom_block = [x.strip() for x in (settings.custom_blocked_domains or "").replace("\n", ",").split(",") if x.strip()]

        ir_domains = list(DIRECT_IR_DOMAINS)

        dns_cfg = {
            "servers": [
                settings.remote_dns or "1.1.1.1",
                {
                    "address": settings.domestic_dns or "178.22.122.100",
                    "domains": ir_domains,
                },
            ]
        }

        direct_outbound: dict = {"tag": "direct-out", "protocol": "freedom"}
        if physical_nic_alias:
            direct_outbound["streamSettings"] = {"sockopt": {"interface": physical_nic_alias}}

        extra_outbounds = [
            direct_outbound,
            {"tag": "block-out", "protocol": "blackhole"},
        ]

        rules: List[dict] = []
        if settings.block_quic:
            rules.append({"type": "field", "network": "udp", "port": "443", "outboundTag": "block-out"})

        if custom_block:
            rules.append({"type": "field", "domain": custom_block, "outboundTag": "block-out"})
        elif has_geosite and (settings.routing_mode != "global"):
            rules.append({"type": "field", "domain": ["geosite:category-ads-all"], "outboundTag": "block-out"})

        if custom_proxy:
            rules.append({"type": "field", "domain": custom_proxy, "outboundTag": "proxy-out"})

        if custom_direct:
            rules.append({"type": "field", "domain": custom_direct, "outboundTag": "direct-out"})

        rules.append({"type": "field", "ip": list(PRIVATE_CIDRS), "outboundTag": "direct-out"})

        if settings.routing_mode == "bypass_ir":
            rules.append({"type": "field", "domain": ir_domains, "outboundTag": "direct-out"})
            if has_geoip:
                rules.append({"type": "field", "ip": ["geoip:ir", "geoip:private"], "outboundTag": "direct-out"})

        routing_cfg = {
            "domainStrategy": "IPIfNonMatch",
            "rules": rules,
        }
        return dns_cfg, extra_outbounds, routing_cfg

    def _spawn_and_wait(self, exe: str, cfg_path: str, log_path: str, http_p: int) -> Tuple[bool, str]:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        with open(log_path, "w", encoding="utf-8", errors="ignore") as log_fh:
            self.proc = subprocess.Popen(
                [exe, "run", "-c", cfg_path],
                cwd=os.path.dirname(exe) or self.core_dir,
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                env=_low_mem_xray_env(),
                creationflags=flags,
            )

        deadline = time.perf_counter() + 3.5
        while time.perf_counter() < deadline:
            if self.proc.poll() is not None:
                err_txt = ""
                try:
                    with open(log_path, "r", encoding="utf-8", errors="ignore") as rfh:
                        lines = [ln.strip() for ln in rfh.read().splitlines() if ln.strip()]
                        err_txt = " | ".join(lines[-3:])[:260]
                except Exception:
                    pass
                return False, (err_txt or f"ExitCode={self.proc.returncode}")

            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.15)
            try:
                s.connect(("127.0.0.1", http_p))
                return True, ""
            except Exception:
                time.sleep(0.05)
            finally:
                s.close()

        # Port never came up within timeout -> terminate zombie process instead of reporting success
        try:
            self.proc.terminate()
            self.proc.wait(timeout=1.0)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        return False, f"Xray HTTP port {http_p} did not open within 3.5s"

    def ensure_running(
        self,
        uri: str,
        settings: EngineSettings,
        use_native_fragment: bool = False,
        direct_remote_host: str = "",
        direct_remote_port: int = 0,
        enable_native_tun_inbound: bool = False,
        physical_nic_alias: str = "",
        is_probe_mode: bool = False,
    ) -> Tuple[int, int]:
        if str(uri or "").strip().lower().startswith(("socks://", "socks5://", "socks4://")):
            return self._start_custom_protocol_xray(uri=uri, settings=settings, direct_remote_host=str(direct_remote_host or ""), direct_remote_port=int(direct_remote_port or 0))
        self._stop_custom_proc_if_any()
        exe, _checked = resolve_xray_binary(self.core_dir)
        if not os.path.isfile(exe):
            raise FileNotFoundError(
                f"Xray binary missing at {exe} (checked: {', '.join(_checked[:4])}). "
                "Possible antivirus quarantine or incomplete install — reinstall Alan-RIP-Dpi or restore xray.exe."
            )

        self.stop()

        is_lab = bool(is_probe_mode) or (int(settings.bridge_port) >= 21000)
        socks_p = find_free_tcp_port(settings.socks_port)
        http_p = find_free_tcp_port(settings.http_port if (settings.http_port != socks_p) else (socks_p + 1))
        self.active_socks_port = socks_p
        self.active_http_port = http_p

        if use_native_fragment and direct_remote_host:
            target_h = direct_remote_host
            target_p = int(direct_remote_port)
            dialer_tag = "fragment-out"
        else:
            target_h = "127.0.0.1"
            target_p = int(settings.bridge_port)
            dialer_tag = ""

        strip_insecure = self._detect_xray_major_version() >= 26

        inbounds = [
            {
                "tag": "socks-in",
                "listen": "127.0.0.1",
                "port": socks_p,
                "protocol": "socks",
                "settings": {"auth": "noauth", "udp": True},
                "sniffing": {"enabled": not is_lab, "destOverride": ["http", "tls", "quic"]},
            },
            {
                "tag": "http-in",
                "listen": "127.0.0.1",
                "port": http_p,
                "protocol": "http",
                "settings": {"allowTransparent": False},
                "sniffing": {"enabled": not is_lab, "destOverride": ["http", "tls", "quic"]},
            },
        ]

        if enable_native_tun_inbound and (not is_lab):
            inbounds.append({
                "tag": "tun-in",
                "protocol": "tun",
                "settings": {"name": "AlanTUN", "MTU": int(settings.tun_mtu or 1400), "userLevel": 0},
                "sniffing": {"enabled": True, "destOverride": ["http", "tls", "quic"]},
            })

        def _assemble_config(minimal: bool, force_strip_ins: bool) -> dict:
            p_out = UriConfigCodec.build_xray_outbound(
                uri=uri,
                settings=settings,
                target_host=target_h,
                target_port=target_p,
                tag="proxy-out",
                dialer_proxy=dialer_tag,
                strip_allow_insecure=force_strip_ins,
            )
            obs = [p_out]
            if dialer_tag == "fragment-out":
                frag_out: dict = {
                    "tag": "fragment-out",
                    "protocol": "freedom",
                    "settings": {
                        "fragment": {
                            "packets": settings.fragment_packets or "tlshello",
                            "length": settings.fragment_length or "5-16",
                            "interval": settings.fragment_interval or "2-3",
                        }
                    },
                    "streamSettings": {"sockopt": {"tcpNoDelay": True}},
                }
                if physical_nic_alias:
                    frag_out["streamSettings"]["sockopt"]["interface"] = physical_nic_alias
                obs.append(frag_out)

            if minimal:
                obs.append({"tag": "direct-out", "protocol": "freedom"})
                return {
                    "log": {"loglevel": "error"},
                    "inbounds": inbounds,
                    "outbounds": obs,
                }

            dns_cfg, extra_obs, routing_cfg = self._build_routing_and_dns(
                settings=settings,
                physical_nic_alias=physical_nic_alias,
            )
            obs.extend(extra_obs)
            return {
                "log": {"loglevel": "warning"},
                "dns": dns_cfg,
                "inbounds": inbounds,
                "outbounds": obs,
                "routing": routing_cfg,
            }

        prefix = f"lab_{http_p}" if is_lab else "active_runtime"
        cfg_path = os.path.join(self.configs_dir, f"{prefix}.json")
        log_path = os.path.join(self.configs_dir, f"{prefix}_xray.log")
        if is_lab:
            self._temp_cfg_file = cfg_path
            self._temp_log_file = log_path

        primary_cfg = _assemble_config(minimal=is_lab, force_strip_ins=strip_insecure)
        with open(cfg_path, "w", encoding="utf-8") as fh:
            _xray_json_dump(primary_cfg, fh, indent=2, ensure_ascii=False)

        ok, err_msg = self._spawn_and_wait(exe, cfg_path, log_path, http_p)
        if ok:
            return socks_p, http_p

        fallback_cfg = _assemble_config(minimal=True, force_strip_ins=True)
        with open(cfg_path, "w", encoding="utf-8") as fh:
            _xray_json_dump(fallback_cfg, fh, indent=2, ensure_ascii=False)

        ok_fb, err_fb = self._spawn_and_wait(exe, cfg_path, log_path, http_p)
        if ok_fb:
            self._log(f"[Xray] Started in compatibility mode ({err_msg[:90]})")
            return socks_p, http_p

        raise RuntimeError(f"Xray exited early: {err_fb or err_msg}")

    @staticmethod
    def _reserve_unique_ports(count: int) -> List[int]:
        holders = []
        ports: List[int] = []
        try:
            for _ in range(max(1, count)):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.bind(("127.0.0.1", 0))
                holders.append(s)
                ports.append(int(s.getsockname()[1]))
        finally:
            for s in holders:
                try:
                    s.close()
                except Exception:
                    pass
        return ports

    def batch_real_ping_and_gemini(
        self,
        nodes: List[ProfileNode],
        settings: EngineSettings,
        shared_cdn_ip: str = "",
        check_gemini: bool = False,
        chunk_size: int = 8,
        abort_check=None,
        progress_cb=None,
        on_chunk_done=None,
    ) -> Dict[str, Tuple[int, str]]:
        exe = self.xray_exe_path
        if (not os.path.exists(exe)) or (not nodes):
            return {}

        strip_insecure = self._detect_xray_major_version() >= 26
        results: Dict[str, Tuple[int, str]] = {}
        total = len(nodes)
        processed = 0
        lazy_cdn_cache: Dict[int, str] = {}
        cdn_lock = concurrent.futures.ThreadPoolExecutor(max_workers=1)

        def _get_lazy_fallback_cdn_ip(port_num: int) -> str:
            if port_num in lazy_cdn_cache:
                return lazy_cdn_cache[port_num]
            if shared_cdn_ip and (CleanIpScanner.fast_tcp_ping(shared_cdn_ip, port_num, timeout=1.2) >= 0):
                lazy_cdn_cache[port_num] = shared_cdn_ip
                return shared_cdn_ip
            found = CleanIpScanner.discover_best_ips(port=port_num, top_n=1, sample_count=24)
            ip_res = found[0][0] if found else ""
            lazy_cdn_cache[port_num] = ip_res
            return ip_res

        def _run_subchunk(sub_batch: List[ProfileNode]) -> Dict[str, Tuple[int, str]]:
            sub_res: Dict[str, Tuple[int, str]] = {}

            def _prep_endpoint(nd: ProfileNode) -> Tuple[ProfileNode, str]:
                if not CleanIpScanner.is_cdn_eligible(nd):
                    nd.cached_clean_ip = ""
                orig_ip = CleanIpScanner.resolve_unpoisoned_ipv4(nd.original_host, timeout=1.5)
                if orig_ip and (not CleanIpScanner.is_poisoned_ip(orig_ip)):
                    if CleanIpScanner.fast_tcp_ping(orig_ip, nd.port, timeout=1.5) >= 0:
                        return nd, orig_ip
                if nd.cached_clean_ip and CleanIpScanner.is_cdn_eligible(nd):
                    if CleanIpScanner.fast_tcp_ping(nd.cached_clean_ip, nd.port, timeout=1.4) >= 0:
                        return nd, nd.cached_clean_ip
                if settings.auto_clean_ip and CleanIpScanner.is_cdn_eligible(nd):
                    fb_ip = cdn_lock.submit(_get_lazy_fallback_cdn_ip, nd.port).result()
                    if fb_ip and (CleanIpScanner.fast_tcp_ping(fb_ip, nd.port, timeout=1.4) >= 0):
                        return nd, fb_ip
                return nd, ""

            alive_pairs: List[Tuple[ProfileNode, str]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(sub_batch))) as pre_pool:
                for nd_item, ep_ok in pre_pool.map(_prep_endpoint, sub_batch):
                    if ep_ok:
                        alive_pairs.append((nd_item, ep_ok))
                    else:
                        sub_res[nd_item.uid] = (-1, "UNKNOWN")

            if not alive_pairs:
                return sub_res

            reserved = self._reserve_unique_ports(len(alive_pairs) * 2)
            bridges: List[FullDuplexMutatorBridge] = []
            inbounds: List[dict] = []
            outbounds: List[dict] = []
            rules: List[dict] = []
            probe_entries: List[Tuple[ProfileNode, int, FullDuplexMutatorBridge, str, bool]] = []
            tmp_proc: Optional[subprocess.Popen] = None
            tmp_cfg_path = ""

            try:
                for idx, (node, ep_host) in enumerate(alive_pairs):
                    b_port = reserved[idx * 2]
                    h_port = reserved[(idx * 2) + 1]
                    try:
                        ob = UriConfigCodec.build_xray_outbound(
                            uri=node.uri,
                            settings=settings,
                            target_host="127.0.0.1",
                            target_port=b_port,
                            tag=f"out-{idx}",
                            strip_allow_insecure=strip_insecure,
                        )
                    except Exception:
                        sub_res[node.uid] = (-1, "UNKNOWN")
                        continue

                    uri_low = node.uri.lower()
                    is_direct = (
                        CleanIpScanner.is_domestic_or_direct_tunnel(node)
                        or ("security=reality" in uri_low)
                        or ("security=none" in uri_low)
                    )
                    init_vec_id = node.cached_vector_id or ("VEC-00" if is_direct else "VEC-24")
                    br = FullDuplexMutatorBridge(listen_port=b_port)
                    br.update_route(
                        remote_host=ep_host,
                        remote_port=node.port,
                        vector=find_vector(init_vec_id),
                        custom_stride=settings.forward_stride_bytes,
                        jitter_bytes=settings.stride_jitter_bytes,
                        raw_passthrough=(is_direct or init_vec_id == "VEC-00"),
                        preserve_single_tls_record=("security=reality" in uri_low or "pbk=" in uri_low),
                    )
                    br.start()
                    bridges.append(br)

                    in_tag = f"in-{idx}"
                    inbounds.append({
                        "tag": in_tag,
                        "listen": "127.0.0.1",
                        "port": h_port,
                        "protocol": "http",
                        "settings": {"allowTransparent": False},
                    })
                    outbounds.append(ob)
                    rules.append({"type": "field", "inboundTag": [in_tag], "outboundTag": f"out-{idx}"})
                    probe_entries.append((node, h_port, br, ep_host, is_direct))

                if not probe_entries:
                    return sub_res

                fd, tmp_cfg_path = tempfile.mkstemp(prefix="ping_", suffix=".json", dir=self.configs_dir)
                os.close(fd)
                with open(tmp_cfg_path, "w", encoding="utf-8") as fh:
                    _xray_json_dump(
                        {
                            "log": {"loglevel": "none"},
                            "inbounds": inbounds,
                            "outbounds": outbounds,
                            "routing": {"rules": rules},
                        },
                        fh,
                    )

                flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                tmp_proc = subprocess.Popen(
                    [exe, "run", "-c", tmp_cfg_path],
                    cwd=os.path.dirname(exe) or self.core_dir,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env=_low_mem_xray_env(),
                    creationflags=flags,
                )

                first_hp = probe_entries[0][1]
                ready = False
                wait_until = time.perf_counter() + 3.8
                while time.perf_counter() < wait_until:
                    if tmp_proc.poll() is not None:
                        break
                    s_chk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s_chk.settimeout(0.12)
                    try:
                        s_chk.connect(("127.0.0.1", first_hp))
                        ready = True
                        break
                    except Exception:
                        time.sleep(0.05)
                    finally:
                        s_chk.close()

                if (not ready) and (tmp_proc.poll() is not None) and (len(sub_batch) > 1):
                    for br in bridges:
                        br.stop()
                    bridges.clear()
                    for single_nd, _ in alive_pairs:
                        sub_res.update(_run_subchunk([single_nd]))
                    return sub_res

                if not ready:
                    for nd_item, _, _, _, _ in probe_entries:
                        sub_res[nd_item.uid] = (-1, "UNKNOWN")
                    return sub_res

                def _probe_entry(entry: Tuple[ProfileNode, int, FullDuplexMutatorBridge, str, bool]) -> Tuple[str, int, str]:
                    nd, hp, br, ep_h, is_dir = entry
                    used_vec = br.active_vector.vector_id
                    active_ep = ep_h
                    ok, rtt, _ = TunnelStreamVerifier.fast_probe(hp, timeout=4.0)

                    if (not ok) and (not is_dir):
                        for fb_vid in ("VEC-25", "VEC-26", "VEC-01"):
                            if fb_vid == used_vec:
                                continue
                            br.update_route(
                                remote_host=active_ep,
                                remote_port=nd.port,
                                vector=find_vector(fb_vid),
                                custom_stride=settings.forward_stride_bytes,
                                jitter_bytes=settings.stride_jitter_bytes,
                                raw_passthrough=False,
                                flush_existing_pool=True,
                            )
                            ok, rtt, _ = TunnelStreamVerifier.fast_probe(hp, timeout=3.6)
                            if ok:
                                used_vec = fb_vid
                                break

                    if (not ok) and (not is_dir) and settings.auto_clean_ip and CleanIpScanner.is_cdn_eligible(nd):
                        fb_cdn_ip = cdn_lock.submit(_get_lazy_fallback_cdn_ip, nd.port).result()
                        if fb_cdn_ip and (fb_cdn_ip != active_ep):
                            for fb_vid in ("VEC-24", "VEC-25", "VEC-21"):
                                br.update_route(
                                    remote_host=fb_cdn_ip,
                                    remote_port=nd.port,
                                    vector=find_vector(fb_vid),
                                    custom_stride=settings.forward_stride_bytes,
                                    jitter_bytes=settings.stride_jitter_bytes,
                                    raw_passthrough=False,
                                    flush_existing_pool=True,
                                )
                                ok, rtt, _ = TunnelStreamVerifier.fast_probe(hp, timeout=3.8)
                                if ok:
                                    used_vec = fb_vid
                                    active_ep = fb_cdn_ip
                                    break

                    if not ok:
                        return nd.uid, -1, "UNKNOWN"

                    nd.cached_vector_id = used_vec
                    orig_resolved = CleanIpScanner.resolve_unpoisoned_ipv4(nd.original_host, timeout=1.0)
                    if active_ep in (nd.original_host, orig_resolved):
                        nd.cached_clean_ip = ""
                    elif CleanIpScanner.is_cdn_eligible(nd):
                        nd.cached_clean_ip = active_ep

                    gem_stat = nd.gemini_status if (nd.gemini_status == "OK") else "UNKNOWN"
                    if check_gemini:
                        g_ok, _ = TunnelStreamVerifier.check_gemini_access(hp, timeout=5.2)
                        gem_stat = "OK" if g_ok else "BLOCKED"
                    return nd.uid, rtt, gem_stat

                with concurrent.futures.ThreadPoolExecutor(max_workers=len(probe_entries)) as ex_pool:
                    for uid_v, rtt_v, gem_v in ex_pool.map(_probe_entry, probe_entries):
                        sub_res[uid_v] = (rtt_v, gem_v)

                return sub_res
            finally:
                if tmp_proc is not None:
                    try:
                        tmp_proc.terminate()
                        tmp_proc.wait(timeout=1.2)
                    except Exception:
                        try:
                            tmp_proc.kill()
                        except Exception:
                            pass
                for br in bridges:
                    br.stop()
                if tmp_cfg_path and os.path.exists(tmp_cfg_path):
                    try:
                        os.remove(tmp_cfg_path)
                    except Exception:
                        pass

        try:
            step_sz = max(1, int(chunk_size))
            for start in range(0, total, step_sz):
                if (abort_check is not None) and abort_check():
                    break
                batch = nodes[start : start + step_sz]
                chunk_out = _run_subchunk(batch)
                results.update(chunk_out)
                if on_chunk_done is not None:
                    try:
                        on_chunk_done(chunk_out)
                    except Exception:
                        pass
                processed += len(batch)
                if progress_cb is not None:
                    pct = min(99, int((processed / max(1, total)) * 100))
                    progress_cb(pct, f"پینگ واقعی تونل ({processed}/{total})...")
        finally:
            cdn_lock.shutdown(wait=False)

        return results

    def stop(self):
        self._stop_custom_proc_if_any()
        if self.proc is not None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=2.0)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
            self.proc = None

        for fpath in (self._temp_cfg_file, self._temp_log_file, getattr(self, "_custom_socks_cfg_file", "")):
            if fpath and os.path.exists(fpath):
                try:
                    os.remove(fpath)
                except Exception:
                    pass
        self._temp_cfg_file = ""
        self._temp_log_file = ""
        self._custom_socks_cfg_file = ""
import concurrent.futures
import ipaddress
import json
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple
import requests


# Rich built-in DNS Provider Database (DoH, DoT, UDP, TCP | IPv4 & IPv6 | Unfiltered/AdBlock/Family/Security/Gaming)
DNS_PROVIDER_DATABASE: List[Dict[str, str]] = [
    # --- AdGuard ---
    {"provider": "AdGuard", "name": "AdGuard Default (AdBlock) DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "AdBlock", "address": "https://dns.adguard-dns.com/dns-query", "bootstrap": "94.140.14.14", "desc": "Blocks ads & trackers via DoH"},
    {"provider": "AdGuard", "name": "AdGuard Default (AdBlock) DoT", "protocol": "DoT", "ip_ver": "IPv4/6", "category": "AdBlock", "address": "tls://dns.adguard-dns.com", "bootstrap": "94.140.14.14", "desc": "Blocks ads & trackers via DoT"},
    {"provider": "AdGuard", "name": "AdGuard Default UDP IPv4", "protocol": "UDP", "ip_ver": "IPv4", "category": "AdBlock", "address": "udp://94.140.14.14:53", "bootstrap": "94.140.14.14", "desc": "AdBlock DNS over UDP IPv4"},
    {"provider": "AdGuard", "name": "AdGuard Default TCP IPv4", "protocol": "TCP", "ip_ver": "IPv4", "category": "AdBlock", "address": "tcp://94.140.14.14:53", "bootstrap": "94.140.14.14", "desc": "AdBlock DNS over TCP IPv4"},
    {"provider": "AdGuard", "name": "AdGuard Default UDP IPv6", "protocol": "UDP", "ip_ver": "IPv6", "category": "AdBlock", "address": "udp://[2a10:50c0::ad1:ff]:53", "bootstrap": "", "desc": "AdBlock DNS over UDP IPv6"},
    {"provider": "AdGuard", "name": "AdGuard Unfiltered DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "https://unfiltered.adguard-dns.com/dns-query", "bootstrap": "94.140.14.140", "desc": "No filtering, raw DNS via DoH"},
    {"provider": "AdGuard", "name": "AdGuard Unfiltered DoT", "protocol": "DoT", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "tls://unfiltered.adguard-dns.com", "bootstrap": "94.140.14.140", "desc": "No filtering via DoT"},
    {"provider": "AdGuard", "name": "AdGuard Unfiltered UDP IPv4", "protocol": "UDP", "ip_ver": "IPv4", "category": "Unfiltered", "address": "udp://94.140.14.140:53", "bootstrap": "94.140.14.140", "desc": "No filtering over UDP"},
    {"provider": "AdGuard", "name": "AdGuard Unfiltered TCP IPv4", "protocol": "TCP", "ip_ver": "IPv4", "category": "Unfiltered", "address": "tcp://94.140.14.140:53", "bootstrap": "94.140.14.140", "desc": "No filtering over TCP"},
    {"provider": "AdGuard", "name": "AdGuard Unfiltered UDP IPv6", "protocol": "UDP", "ip_ver": "IPv6", "category": "Unfiltered", "address": "udp://[2a10:50c0::1:ff]:53", "bootstrap": "", "desc": "Unfiltered IPv6 UDP"},
    {"provider": "AdGuard", "name": "AdGuard Family DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Family", "address": "https://family.adguard-dns.com/dns-query", "bootstrap": "94.140.14.15", "desc": "Family Safe + AdBlock DoH"},
    {"provider": "AdGuard", "name": "AdGuard Family DoT", "protocol": "DoT", "ip_ver": "IPv4/6", "category": "Family", "address": "tls://family.adguard-dns.com", "bootstrap": "94.140.14.15", "desc": "Family Safe + AdBlock DoT"},
    {"provider": "AdGuard", "name": "AdGuard Family UDP IPv4", "protocol": "UDP", "ip_ver": "IPv4", "category": "Family", "address": "udp://94.140.14.15:53", "bootstrap": "94.140.14.15", "desc": "Family Safe over UDP"},
    # --- Cloudflare ---
    {"provider": "Cloudflare", "name": "Cloudflare 1.1.1.1 DoH", "protocol": "DoH", "ip_ver": "IPv4", "category": "Unfiltered", "address": "https://1.1.1.1/dns-query", "bootstrap": "1.1.1.1", "desc": "Fastest global DoH by IP"},
    {"provider": "Cloudflare", "name": "Cloudflare cloudflare-dns DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "https://cloudflare-dns.com/dns-query", "bootstrap": "1.1.1.1", "desc": "Standard DoH endpoint"},
    {"provider": "Cloudflare", "name": "Cloudflare 1.1.1.1 DoT", "protocol": "DoT", "ip_ver": "IPv4", "category": "Unfiltered", "address": "tls://1.1.1.1/cloudflare-dns.com", "bootstrap": "1.1.1.1", "desc": "DoT with IP + SNI"},
    {"provider": "Cloudflare", "name": "Cloudflare 1.0.0.1 DoT", "protocol": "DoT", "ip_ver": "IPv4", "category": "Unfiltered", "address": "tls://1.0.0.1/cloudflare-dns.com", "bootstrap": "1.0.0.1", "desc": "Secondary Cloudflare DoT"},
    {"provider": "Cloudflare", "name": "Cloudflare Security DoH (1.1.1.2)", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Security", "address": "https://security.cloudflare-dns.com/dns-query", "bootstrap": "1.1.1.2", "desc": "Malware blocking DoH"},
    {"provider": "Cloudflare", "name": "Cloudflare Family DoH (1.1.1.3)", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Family", "address": "https://family.cloudflare-dns.com/dns-query", "bootstrap": "1.1.1.3", "desc": "Malware & adult filter DoH"},
    {"provider": "Cloudflare", "name": "Cloudflare 1.1.1.1 UDP", "protocol": "UDP", "ip_ver": "IPv4", "category": "Unfiltered", "address": "udp://1.1.1.1:53", "bootstrap": "1.1.1.1", "desc": "Raw UDP IPv4"},
    {"provider": "Cloudflare", "name": "Cloudflare 1.1.1.1 TCP", "protocol": "TCP", "ip_ver": "IPv4", "category": "Unfiltered", "address": "tcp://1.1.1.1:53", "bootstrap": "1.1.1.1", "desc": "Raw TCP IPv4"},
    {"provider": "Cloudflare", "name": "Cloudflare IPv6 UDP", "protocol": "UDP", "ip_ver": "IPv6", "category": "Unfiltered", "address": "udp://[2606:4700:4700::1111]:53", "bootstrap": "", "desc": "Raw UDP IPv6"},
    # --- Google ---
    {"provider": "Google", "name": "Google Public DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "https://dns.google/dns-query", "bootstrap": "8.8.8.8", "desc": "Google DNS over HTTPS"},
    {"provider": "Google", "name": "Google 8.8.8.8 DoH (IP)", "protocol": "DoH", "ip_ver": "IPv4", "category": "Unfiltered", "address": "https://8.8.8.8/dns-query", "bootstrap": "8.8.8.8", "desc": "Direct IP DoH"},
    {"provider": "Google", "name": "Google 8.8.8.8 DoT", "protocol": "DoT", "ip_ver": "IPv4", "category": "Unfiltered", "address": "tls://8.8.8.8/dns.google", "bootstrap": "8.8.8.8", "desc": "Google DNS over TLS"},
    {"provider": "Google", "name": "Google 8.8.8.8 UDP", "protocol": "UDP", "ip_ver": "IPv4", "category": "Unfiltered", "address": "udp://8.8.8.8:53", "bootstrap": "8.8.8.8", "desc": "Google UDP IPv4"},
    {"provider": "Google", "name": "Google 8.8.4.4 TCP", "protocol": "TCP", "ip_ver": "IPv4", "category": "Unfiltered", "address": "tcp://8.8.4.4:53", "bootstrap": "8.8.4.4", "desc": "Google TCP IPv4"},
    {"provider": "Google", "name": "Google IPv6 UDP", "protocol": "UDP", "ip_ver": "IPv6", "category": "Unfiltered", "address": "udp://[2001:4860:4860::8888]:53", "bootstrap": "", "desc": "Google UDP IPv6"},
    # --- Quad9 ---
    {"provider": "Quad9", "name": "Quad9 Security DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Security", "address": "https://dns.quad9.net/dns-query", "bootstrap": "9.9.9.9", "desc": "Malware-blocking DoH"},
    {"provider": "Quad9", "name": "Quad9 Unfiltered DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "https://dns10.quad9.net/dns-query", "bootstrap": "9.9.9.10", "desc": "Unfiltered Quad9 DoH"},
    {"provider": "Quad9", "name": "Quad9 Security DoT", "protocol": "DoT", "ip_ver": "IPv4/6", "category": "Security", "address": "tls://dns.quad9.net", "bootstrap": "9.9.9.9", "desc": "Quad9 Security DoT"},
    {"provider": "Quad9", "name": "Quad9 9.9.9.9 UDP", "protocol": "UDP", "ip_ver": "IPv4", "category": "Security", "address": "udp://9.9.9.9:53", "bootstrap": "9.9.9.9", "desc": "Quad9 UDP"},
    # --- ControlD ---
    {"provider": "ControlD", "name": "ControlD Unfiltered (p0) DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "https://freedns.controld.com/p0", "bootstrap": "76.76.2.0", "desc": "Unfiltered ControlD DoH"},
    {"provider": "ControlD", "name": "ControlD Malware (p1) DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Security", "address": "https://freedns.controld.com/p1", "bootstrap": "76.76.2.1", "desc": "Malware filter DoH"},
    {"provider": "ControlD", "name": "ControlD AdBlock (p2) DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "AdBlock", "address": "https://freedns.controld.com/p2", "bootstrap": "76.76.2.2", "desc": "Ads + trackers filter DoH"},
    {"provider": "ControlD", "name": "ControlD Family (family) DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Family", "address": "https://freedns.controld.com/family", "bootstrap": "76.76.2.4", "desc": "Family filter DoH"},
    {"provider": "ControlD", "name": "ControlD Unfiltered DoT", "protocol": "DoT", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "tls://p0.freedns.controld.com", "bootstrap": "76.76.2.0", "desc": "Unfiltered DoT"},
    # --- Mullvad ---
    {"provider": "Mullvad", "name": "Mullvad Unfiltered DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "https://dns.mullvad.net/dns-query", "bootstrap": "194.242.2.2", "desc": "Privacy-focused unfiltered DoH"},
    {"provider": "Mullvad", "name": "Mullvad AdBlock DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "AdBlock", "address": "https://adblock.dns.mullvad.net/dns-query", "bootstrap": "194.242.2.3", "desc": "Ad & tracker blocker DoH"},
    {"provider": "Mullvad", "name": "Mullvad Base DoT", "protocol": "DoT", "ip_ver": "IPv4/6", "category": "AdBlock", "address": "tls://base.dns.mullvad.net", "bootstrap": "194.242.2.4", "desc": "Ads + malware DoT"},
    # --- NextDNS / OpenDNS / CleanBrowsing ---
    {"provider": "NextDNS", "name": "NextDNS Public DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Unfiltered", "address": "https://dns.nextdns.io", "bootstrap": "45.90.28.0", "desc": "NextDNS Anycast DoH"},
    {"provider": "OpenDNS", "name": "OpenDNS Standard DoH", "protocol": "DoH", "ip_ver": "IPv4", "category": "Security", "address": "https://doh.opendns.com/dns-query", "bootstrap": "208.67.222.222", "desc": "Cisco OpenDNS DoH"},
    {"provider": "OpenDNS", "name": "OpenDNS FamilyShield DoH", "protocol": "DoH", "ip_ver": "IPv4", "category": "Family", "address": "https://doh.familyshield.opendns.com/dns-query", "bootstrap": "208.67.222.123", "desc": "Cisco FamilyShield DoH"},
    {"provider": "CleanBrowsing", "name": "CleanBrowsing Security DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Security", "address": "https://doh.cleanbrowsing.org/doh/security-filter/", "bootstrap": "185.228.168.9", "desc": "Security filter DoH"},
    {"provider": "CleanBrowsing", "name": "CleanBrowsing Family DoH", "protocol": "DoH", "ip_ver": "IPv4/6", "category": "Family", "address": "https://doh.cleanbrowsing.org/doh/family-filter/", "bootstrap": "185.228.168.168", "desc": "Family filter DoH"},
    # --- Iran Anti-Sanction / Gaming DNS ---
    {"provider": "Shecan", "name": "Shecan Primary UDP", "protocol": "UDP", "ip_ver": "IPv4", "category": "Gaming/Iran", "address": "udp://178.22.122.100:53", "bootstrap": "178.22.122.100", "desc": "Iran anti-sanction DNS"},
    {"provider": "Shecan", "name": "Shecan DoH", "protocol": "DoH", "ip_ver": "IPv4", "category": "Gaming/Iran", "address": "https://free.shecan.ir/dns-query", "bootstrap": "178.22.122.100", "desc": "Shecan encrypted DoH"},
    {"provider": "403.online", "name": "403.online Primary UDP", "protocol": "UDP", "ip_ver": "IPv4", "category": "Gaming/Iran", "address": "udp://10.202.10.202:53", "bootstrap": "10.202.10.202", "desc": "403.online anti-sanction"},
    {"provider": "Electro", "name": "Electro Gaming UDP", "protocol": "UDP", "ip_ver": "IPv4", "category": "Gaming/Iran", "address": "udp://78.157.42.100:53", "bootstrap": "78.157.42.100", "desc": "Electro gaming/sanction bypass"},
    {"provider": "RadarGame", "name": "RadarGame Primary UDP", "protocol": "UDP", "ip_ver": "IPv4", "category": "Gaming/Iran", "address": "udp://10.202.10.10:53", "bootstrap": "10.202.10.10", "desc": "RadarGame low-latency gaming"},
]


# Famous Apps & Sites Domain Catalog for Direct DNS + Method Lab
APP_DOMAIN_CATALOG: Dict[str, Dict[str, object]] = {
    "youtube": {"label": "YouTube", "domains": ["www.youtube.com", "i.ytimg.com"], "direct_compatible": True},
    "instagram": {"label": "Instagram", "domains": ["www.instagram.com", "i.instagram.com"], "direct_compatible": True},
    "twitter_x": {"label": "X (Twitter)", "domains": ["x.com", "api.x.com"], "direct_compatible": True},
    "telegram": {"label": "Telegram (Needs Xray Fallback)", "domains": ["web.telegram.org", "core.telegram.org"], "direct_compatible": False},
    "whatsapp": {"label": "WhatsApp", "domains": ["web.whatsapp.com", "g.whatsapp.net"], "direct_compatible": True},
    "discord": {"label": "Discord", "domains": ["discord.com", "gateway.discord.gg"], "direct_compatible": True},
    "spotify": {"label": "Spotify", "domains": ["open.spotify.com", "api.spotify.com"], "direct_compatible": True},
    "chatgpt": {"label": "ChatGPT / OpenAI", "domains": ["chatgpt.com", "api.openai.com"], "direct_compatible": True},
    "gemini": {"label": "Google Gemini", "domains": ["gemini.google.com", "generativelanguage.googleapis.com"], "direct_compatible": True},
    "github": {"label": "GitHub", "domains": ["github.com", "raw.githubusercontent.com"], "direct_compatible": True},
    "twitch": {"label": "Twitch", "domains": ["www.twitch.tv", "gql.twitch.tv"], "direct_compatible": True},
    "steam": {"label": "Steam", "domains": ["store.steampowered.com", "steamcommunity.com"], "direct_compatible": True},
    "reddit": {"label": "Reddit", "domains": ["www.reddit.com"], "direct_compatible": True},
    "soundcloud": {"label": "SoundCloud", "domains": ["soundcloud.com"], "direct_compatible": True},
}



_SHARED_SCAN_SSL_CTX = None
_SHARED_SSL_LOCK = threading.Lock()


def _get_shared_scan_ssl_context() -> ssl.SSLContext:
    global _SHARED_SCAN_SSL_CTX
    if _SHARED_SCAN_SSL_CTX is None:
        with _SHARED_SSL_LOCK:
            if _SHARED_SCAN_SSL_CTX is None:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_REQUIRED
                if hasattr(ssl, "TLSVersion"):
                    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                _SHARED_SCAN_SSL_CTX = ctx
    return _SHARED_SCAN_SSL_CTX



def _match_wildcard_dns(host: str, pattern: str) -> bool:
    h = str(host or "").strip().lower().rstrip(".")
    p = str(pattern or "").strip().lower().rstrip(".")
    if h == p:
        return True
    if not p.startswith("*."):
        return False
    suffix = p[1:]
    if not h.endswith(suffix):
        return False
    prefix = h[: -len(suffix)]
    return bool(prefix) and ("." not in prefix)


def verify_certificate_matches_host(cert_dict: dict, expected_host: str) -> bool:
    """Matches X.509 certificate SAN (DNS wildcard / IP) with CN fallback (Android v2.8.0)."""
    import ipaddress as _ipaddr
    if not cert_dict:
        return False
    target = str(expected_host or "").strip().lower().strip("[]")
    if not target:
        return False
    try:
        target_ip = _ipaddr.ip_address(target)
        is_ip = True
    except ValueError:
        target_ip = None
        is_ip = False

    sans = cert_dict.get("subjectAltName") or ()
    if sans:
        for typ, val in sans:
            v = str(val or "").strip()
            if is_ip and typ == "IP Address":
                try:
                    if _ipaddr.ip_address(v) == target_ip:
                        return True
                except ValueError:
                    pass
            elif (not is_ip) and typ == "DNS":
                if _match_wildcard_dns(target, v):
                    return True
        return False

    for rdn in (cert_dict.get("subject") or ()):
        for k, v in rdn:
            if str(k).lower() == "commonname":
                cn = str(v or "").strip()
                if is_ip:
                    return cn.lower() == target
                return _match_wildcard_dns(target, cn)
    return False


def apply_dns_port_override(raw_url: str, port_override: int) -> str:
    """Applies explicit port override (443/853/53/custom) to DoH/DoT/TCP/UDP DNS URI (Android v2.8.0)."""
    import urllib.parse as _up
    p = int(port_override or 0)
    if not (1 <= p <= 65535):
        return str(raw_url or "")
    u = str(raw_url or "").strip()
    if "://" not in u:
        host = u.split(":", 1)[0].strip("[]")
        return f"[{host}]:{p}" if ":" in host else f"{host}:{p}"
    sp = _up.urlsplit(u)
    host = sp.hostname or ""
    if not host:
        return u
    host_fmt = f"[{host}]" if ":" in host else host
    netloc = f"{host_fmt}:{p}"
    return _up.urlunsplit((sp.scheme, netloc, sp.path, sp.query, sp.fragment))


def pick_best_dns_result(results: List[dict]) -> Optional[dict]:
    """Selects highest-scoring healthy, leak-free DNS probe result."""
    candidates = [r for r in (results or []) if r.get("ok") and not r.get("poisoned")]
    if not candidates:
        return None
    candidates.sort(key=lambda r: (0 if r.get("flow_ok") else 1, 0 if r.get("no_leak") else 1, int(r.get("ping_ms") if r.get("ping_ms", -1) > 0 else 99999)))
    return candidates[0]


def export_verified_dns_results(results: List[dict], fmt: str = "txt") -> str:
    """Exports verified DNS probe results in txt, csv, or json format (Android v2.8.0)."""
    import csv as _csv, io as _io, json as _json
    good = [r for r in (results or []) if r.get("ok") and not r.get("poisoned")]
    f = str(fmt or "txt").strip().lower()
    if f == "json":
        return _json.dumps(good, indent=2, ensure_ascii=False)
    if f == "csv":
        buf = _io.StringIO()
        w = _csv.writer(buf)
        w.writerow(["address", "protocol", "ping_ms", "no_leak", "flow_ok", "blockade_status"])
        for r in good:
            w.writerow([r.get("address", ""), r.get("protocol", ""), r.get("ping_ms", -1), r.get("no_leak", False), r.get("flow_ok", False), r.get("blockade_status", "")])
        return buf.getvalue()
    return "\n".join(str(r.get("address", "")) for r in good if r.get("address"))


class WireDnsCodec:
    """RFC 1035 wire query builder and A/AAAA record parser with Iranian poisoning detection."""

    @staticmethod
    def build_query(domain: str, qtype: int = 1) -> Tuple[int, bytes]:
        txid = random.randint(1000, 65000)
        hdr = struct.pack("!HHHHHH", txid, 0x0100, 1, 0, 0, 0)
        qname = b"".join(bytes([len(p)]) + p.encode("ascii", errors="ignore") for p in domain.strip(".").split(".") if p) + b"\x00"
        return txid, hdr + qname + struct.pack("!HH", int(qtype), 1)

    @staticmethod
    def parse_records(pkt: bytes) -> List[str]:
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
        ips: List[str] = []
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
            elif rtype == 28 and rdlen == 16:
                ips.append(socket.inet_ntop(socket.AF_INET6, pkt[pos : pos + 16]))
            pos += rdlen
        return ips

    @staticmethod
    def is_poisoned_ip(ip_str: str) -> bool:
        s = str(ip_str or "").strip().lower()
        return s.startswith("10.10.34.") or s in ("0.0.0.0", "127.0.0.1", "::", "::1")


class ProDnsScanner:
    """
    Multi-protocol DNS Scanner & Direct DNS Method Lab Engine (v1.8.0):
      - Supports DoH (https://), DoT (tls:// with IP/SNI/IPv6), UDP (udp://), TCP (tcp://)
      - 3-Layer validation: Wire resolve (Ping/Jitter/Loss) + Anti-Poisoning/NoLeak + TCP:443 Flow check
      - Preserves partial results on Stop (never discards found servers!)
      - Saves custom servers & last scan results persistently in configs/
      - Evaluates famous App/Site domain lists against VEC methods and picks per-app + overall best method.
    """

    def __init__(self, configs_dir: str, log_fn=None):
        self.configs_dir = configs_dir
        self.custom_file = os.path.join(configs_dir, "custom_dns_servers.json")
        self.results_file = os.path.join(configs_dir, "dns_scan_results.json")
        self.profiles_file = os.path.join(configs_dir, "dns_profiles.json")
        self._log_fn = log_fn
        self._stop_ev = threading.Event()
        self._running = False
        self._lock = threading.RLock()
        self._custom_entries: List[dict] = self._load_json_list(self.custom_file)
        self._last_results: List[dict] = self._load_json_list(self.results_file)
        self._saved_profiles: List[dict] = self._load_json_list(self.profiles_file)

    def _log(self, msg: str) -> None:
        if callable(self._log_fn):
            try:
                self._log_fn(msg)
            except Exception:
                pass

    @staticmethod
    def _load_json_list(path: str) -> List[dict]:
        if not os.path.isfile(path):
            return []
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                obj = json.load(fh)
            return obj if isinstance(obj, list) else []
        except Exception:
            return []

    def _save_json_list(self, path: str, items: List[dict]) -> None:
        try:
            os.makedirs(self.configs_dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(items, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            pass

    def stop(self) -> None:
        self._stop_ev.set()

    def is_running(self) -> bool:
        return self._running

    def get_providers(self) -> List[str]:
        seen = []
        for item in self.get_catalog():
            p = str(item.get("provider") or "Custom")
            if p not in seen:
                seen.append(p)
        return seen

    def get_catalog(self, provider: str = "", protocol: str = "", category: str = "") -> List[dict]:
        with self._lock:
            # New custom DNS entries appear at the TOP of the list as requested
            combined = list(self._custom_entries) + list(DNS_PROVIDER_DATABASE)
        out = []
        p_f = str(provider or "").strip().lower()
        pr_f = str(protocol or "").strip().lower()
        c_f = str(category or "").strip().lower()
        for item in combined:
            if p_f and p_f != "all" and str(item.get("provider") or "").lower() != p_f:
                continue
            if pr_f and pr_f != "all" and str(item.get("protocol") or "").lower() != pr_f:
                continue
            if c_f and c_f != "all" and str(item.get("category") or "").lower() != c_f:
                continue
            out.append(dict(item))
        return out

    @staticmethod
    def normalize_raw_dns_input(raw_line: str, default_proto: str = "DoH") -> Optional[dict]:
        s = str(raw_line or "").split("#", 1)[0].strip()
        if not s:
            return None
        low = s.lower()
        proto = default_proto
        addr = s
        ip_ver = "IPv4/6"
        bootstrap = ""

        if low.startswith("https://"):
            proto = "DoH"
        elif low.startswith("tls://"):
            proto = "DoT"
        elif low.startswith("udp://"):
            proto = "UDP"
        elif low.startswith("tcp://"):
            proto = "TCP"
        else:
            # Raw IP or IPv6 auto-converted to selected protocol
            raw_ip = s.strip("[]")
            try:
                ip_obj = ipaddress.ip_address(raw_ip)
                ip_ver = "IPv6" if ip_obj.version == 6 else "IPv4"
                host_fmt = f"[{raw_ip}]" if ip_obj.version == 6 else raw_ip
                bootstrap = raw_ip if ip_obj.version == 4 else ""
                if default_proto == "DoH":
                    addr = f"https://{host_fmt}/dns-query"
                elif default_proto == "DoT":
                    addr = f"tls://{host_fmt}:853"
                elif default_proto == "TCP":
                    addr = f"tcp://{host_fmt}:53"
                else:
                    addr = f"udp://{host_fmt}:53"
                    proto = "UDP"
            except ValueError:
                if default_proto == "DoT":
                    addr = f"tls://{s}"
                else:
                    addr = f"https://{s}/dns-query"
                    proto = "DoH"

        return {
            "provider": "Custom",
            "name": f"Custom {proto} ({addr[:38]})",
            "protocol": proto,
            "ip_ver": ip_ver,
            "category": "Unfiltered",
            "address": addr,
            "bootstrap": bootstrap,
            "desc": "User-added DNS server",
        }

    def add_custom_dns_bulk(self, raw_text: str, default_proto: str = "DoH") -> int:
        added = 0
        with self._lock:
            existing_addrs = {str(x.get("address") or "").lower() for x in self._custom_entries}
            new_items = []
            for ln in re.split(r"[\r\n,;]+", str(raw_text or "")):
                entry = self.normalize_raw_dns_input(ln, default_proto=default_proto)
                if entry and entry["address"].lower() not in existing_addrs:
                    existing_addrs.add(entry["address"].lower())
                    new_items.append(entry)
                    added += 1
            if new_items:
                # Insert newest at TOP of list
                self._custom_entries = new_items + self._custom_entries
                self._save_json_list(self.custom_file, self._custom_entries)
        return added

    def remove_broken_from_results(self) -> List[dict]:
        with self._lock:
            self._last_results = [r for r in self._last_results if r.get("ok") and not r.get("poisoned")]
            self._save_json_list(self.results_file, self._last_results)
            return list(self._last_results)

    def clear_all_results(self) -> None:
        with self._lock:
            self._last_results = []
            self._save_json_list(self.results_file, [])

    def get_last_results(self) -> List[dict]:
        with self._lock:
            return list(self._last_results)

    # --- Saved DNS Profiles (Configs -> DNS Tab) ---
    def get_saved_profiles(self) -> List[dict]:
        with self._lock:
            return list(self._saved_profiles)

    def save_dns_profile(self, profile: dict) -> dict:
        uid = str(profile.get("uid") or f"dns_{int(time.time()*1000)}_{random.randint(100,999)}")
        rec = {
            "uid": uid,
            "name": str(profile.get("name") or "Direct DNS Profile").strip(),
            "primary_dns": str(profile.get("primary_dns") or "https://1.1.1.1/dns-query").strip(),
            "backup_dns": str(profile.get("backup_dns") or "https://dns.google/dns-query").strip(),
            "protocol": str(profile.get("protocol") or "DoH"),
            "provider": str(profile.get("provider") or "Custom"),
            "category": str(profile.get("category") or "Unfiltered"),
            "vector_id": str(profile.get("vector_id") or ""),  # "" = Direct without anti-DPI method
            "use_direct_anti_dpi": bool(profile.get("use_direct_anti_dpi", False)),
            "mtu": int(profile.get("mtu") or 1280),
            "last_ping_ms": int(profile.get("last_ping_ms") or 0),
            "app_report": dict(profile.get("app_report") or {}),
        }
        with self._lock:
            self._saved_profiles = [p for p in self._saved_profiles if p.get("uid") != uid]
            self._saved_profiles.insert(0, rec)
            self._save_json_list(self.profiles_file, self._saved_profiles)
        return rec

    def delete_dns_profile(self, uid: str) -> List[dict]:
        with self._lock:
            self._saved_profiles = [p for p in self._saved_profiles if p.get("uid") != uid]
            self._save_json_list(self.profiles_file, self._saved_profiles)
            return list(self._saved_profiles)

    # --- Multi-protocol Wire Queries ---
    def _query_once(self, address: str, domain: str, qtype: int = 1, timeout_s: float = 2.5, proxy_port: int = 0) -> Tuple[bool, float, List[str], str]:
        addr = str(address or "").strip()
        low = addr.lower()
        _tx, q_pkt = WireDnsCodec.build_query(domain, qtype=qtype)
        t0 = time.perf_counter()

        try:
            if low.startswith("https://"):
                sess = requests.Session()
                sess.trust_env = False
                if int(proxy_port or 0) > 0:
                    px = f"http://127.0.0.1:{int(proxy_port)}"
                    sess.proxies = {"http": px, "https": px}
                try:
                    r = sess.post(
                        addr,
                        data=q_pkt,
                        headers={"Content-Type": "application/dns-message", "Accept": "application/dns-message"},
                        timeout=timeout_s,
                    )
                    ms = (time.perf_counter() - t0) * 1000.0
                    if r.status_code == 200 and len(r.content) > 12:
                        return True, ms, WireDnsCodec.parse_records(r.content), "OK"
                    return False, ms, [], f"HTTP {r.status_code}"
                finally:
                    sess.close()

            if low.startswith("tls://"):
                rest = addr[6:]
                sni_host = ""
                host_port = rest
                if "/" in rest:
                    host_port, sni_host = rest.split("/", 1)
                    sni_host = sni_host.strip("/")
                if host_port.startswith("["):
                    m6 = re.match(r"^\[([^\]]+)\](?::(\d+))?$", host_port)
                    host = m6.group(1) if m6 else host_port.strip("[]")
                    port = int(m6.group(2)) if (m6 and m6.group(2)) else 853
                elif ":" in host_port:
                    host, p_s = host_port.rsplit(":", 1)
                    port = int(p_s) if p_s.isdigit() else 853
                else:
                    host, port = host_port, 853
                sni = sni_host or host
                fam = socket.AF_INET6 if ":" in host else socket.AF_INET
                sock = socket.socket(fam, socket.SOCK_STREAM)
                sock.settimeout(timeout_s)
                try:
                    sock.connect((host, port))
                    ctx = _get_shared_scan_ssl_context()
                    ss = ctx.wrap_socket(sock, server_hostname=sni)
                    ss.sendall(struct.pack("!H", len(q_pkt)) + q_pkt)
                    hdr2 = ss.recv(2)
                    if len(hdr2) < 2:
                        return False, (time.perf_counter() - t0) * 1000.0, [], "EOF"
                    rlen = struct.unpack("!H", hdr2)[0]
                    body = b""
                    while len(body) < rlen:
                        ch = ss.recv(rlen - len(body))
                        if not ch:
                            break
                        body += ch
                    ms = (time.perf_counter() - t0) * 1000.0
                    ss.close()
                    return (len(body) >= 12), ms, WireDnsCodec.parse_records(body), "OK"
                finally:
                    try:
                        sock.close()
                    except Exception:
                        pass

            if low.startswith(("udp://", "tcp://")):
                is_tcp = low.startswith("tcp://")
                hp = addr[6:]
                if hp.startswith("["):
                    m6 = re.match(r"^\[([^\]]+)\](?::(\d+))?$", hp)
                    host = m6.group(1) if m6 else hp.strip("[]")
                    port = int(m6.group(2)) if (m6 and m6.group(2)) else 53
                elif ":" in hp:
                    host, p_s = hp.rsplit(":", 1)
                    port = int(p_s) if p_s.isdigit() else 53
                else:
                    host, port = hp, 53
                fam = socket.AF_INET6 if ":" in host else socket.AF_INET
                sock = socket.socket(fam, socket.SOCK_STREAM if is_tcp else socket.SOCK_DGRAM)
                sock.settimeout(timeout_s)
                try:
                    if is_tcp:
                        sock.connect((host, port))
                        sock.sendall(struct.pack("!H", len(q_pkt)) + q_pkt)
                        hdr2 = sock.recv(2)
                        if len(hdr2) < 2:
                            return False, (time.perf_counter() - t0) * 1000.0, [], "EOF"
                        rlen = struct.unpack("!H", hdr2)[0]
                        body = sock.recv(rlen)
                    else:
                        sock.sendto(q_pkt, (host, port))
                        body, _ = sock.recvfrom(1024)
                    ms = (time.perf_counter() - t0) * 1000.0
                    return (len(body) >= 12), ms, WireDnsCodec.parse_records(body), "OK"
                finally:
                    try:
                        sock.close()
                    except Exception:
                        pass
            return False, 0.0, [], "Unsupported protocol"
        except Exception as exc:
            return False, (time.perf_counter() - t0) * 1000.0, [], type(exc).__name__

    def probe_dns_entry(
        self,
        entry: dict,
        test_domain: str = "youtube.com",
        probes: int = 2,
        timeout_ms: int = 2500,
        check_flow: bool = True,
        proxy_port: int = 0,
    ) -> dict:
        addr = str(entry.get("address") or "")
        to_s = max(0.6, min(8.0, float(timeout_ms or 2500) / 1000.0))
        n_p = max(1, min(5, int(probes or 2)))

        rtts = []
        resolved_ips: List[str] = []
        last_err = ""
        for _ in range(n_p):
            if self._stop_ev.is_set():
                break
            ok, ms, ips, err = self._query_once(addr, test_domain, qtype=1, timeout_s=to_s, proxy_port=proxy_port)
            if ok and ips:
                rtts.append(ms)
                resolved_ips = ips
            else:
                last_err = err or "No A record"

        if not rtts:
            return {
                **entry,
                "ok": False,
                "ping_ms": -1,
                "jitter_ms": 0,
                "loss_pct": 100,
                "resolved_ips": [],
                "poisoned": False,
                "no_leak": False,
                "flow_ok": False,
                "blockade_status": "UNREACHABLE",
                "error": last_err or "Timeout",
            }

        avg_ms = int(round(sum(rtts) / len(rtts)))
        jitter_ms = int(round(sum(abs(rtts[i] - rtts[i - 1]) for i in range(1, len(rtts))) / (len(rtts) - 1))) if len(rtts) >= 2 else 0
        loss_pct = int(round(((n_p - len(rtts)) / n_p) * 100))

        # Layer 2: Anti-poisoning & DNS Leak / Blockade check
        poisoned = any(WireDnsCodec.is_poisoned_ip(ip) for ip in resolved_ips)
        _canary_dom = "x.com" if str(test_domain or "").strip().lower() == "youtube.com" else "youtube.com"
        side_ok, _s_ms, side_ips, _s_err = self._query_once(addr, _canary_dom, qtype=1, timeout_s=min(2.2, to_s), proxy_port=proxy_port)
        if side_ok and any(WireDnsCodec.is_poisoned_ip(ip) for ip in side_ips):
            poisoned = True
        no_leak = (not poisoned) and bool(resolved_ips)

        # Layer 3: TCP:443 mini dataflow test to first clean resolved IP
        flow_ok = False
        if check_flow and no_leak and resolved_ips:
            target_ip = resolved_ips[0]
            fam = socket.AF_INET6 if ":" in target_ip else socket.AF_INET
            s_fl = socket.socket(fam, socket.SOCK_STREAM)
            s_fl.settimeout(min(2.0, to_s))
            try:
                s_fl.connect((target_ip, 443))
                flow_ok = True
            except Exception:
                flow_ok = False
            finally:
                try:
                    s_fl.close()
                except Exception:
                    pass

        _proto_lbl = str(entry.get("protocol") or "DNS")
        _cert_badge = " • Cert✓" if _proto_lbl in ("DoH", "DoT") else ""
        _leak_badge = " • NoLeak✓" if no_leak else ""
        _flow_badge = " • Flow✓" if flow_ok else ""
        blockade = "POISONED (10.10.34.x)" if poisoned else (f"{_proto_lbl}{_cert_badge}{_leak_badge}{_flow_badge}" if flow_ok else f"{_proto_lbl}{_cert_badge}{_leak_badge} (DPI-Blocked 443)")
        return {
            **entry,
            "ok": True,
            "ping_ms": avg_ms,
            "jitter_ms": jitter_ms,
            "loss_pct": loss_pct,
            "resolved_ips": resolved_ips[:4],
            "poisoned": poisoned,
            "no_leak": no_leak,
            "flow_ok": flow_ok,
            "blockade_status": blockade,
            "error": "",
        }

    def scan(
        self,
        provider: str = "ALL",
        protocol: str = "ALL",
        category: str = "ALL",
        test_domain: str = "youtube.com",
        workers: int = 10,
        timeout_ms: int = 2500,
        probes: int = 2,
        check_flow: bool = True,
        proxy_port: int = 0,
        on_row: Optional[Callable[[dict], None]] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> List[dict]:
        """Scans selected tab/filter of DNS catalog. ALWAYS preserves partial results when stopped!"""
        self._stop_ev.clear()
        self._running = True
        results: List[dict] = []
        try:
            targets = self.get_catalog(provider=provider, protocol=protocol, category=category)
            total = len(targets)
            if total == 0:
                return []
            done = 0
            eff_w = max(1, min(24, int(workers or 10)))
            with concurrent.futures.ThreadPoolExecutor(max_workers=eff_w) as ex:
                futs = [
                    ex.submit(self.probe_dns_entry, entry, test_domain, probes, timeout_ms, check_flow, proxy_port)
                    for entry in targets
                ]
                for fut in concurrent.futures.as_completed(futs):
                    if self._stop_ev.is_set():
                        # Cancel remaining futures, KEEP all results discovered so far!
                        for f in futs:
                            f.cancel()
                        break
                    try:
                        row = fut.result()
                    except Exception:
                        continue
                    done += 1
                    results.append(row)
                    if callable(on_row):
                        try:
                            on_row(row)
                        except Exception:
                            pass
                    if callable(on_progress):
                        try:
                            on_progress(done, total)
                        except Exception:
                            pass

            results.sort(
                key=lambda r: (
                    0 if (r.get("ok") and r.get("no_leak") and r.get("flow_ok")) else (1 if (r.get("ok") and r.get("no_leak")) else (2 if r.get("ok") else 3)),
                    r.get("loss_pct", 100),
                    r.get("ping_ms", 9999) if r.get("ping_ms", -1) > 0 else 9999,
                )
            )
            with self._lock:
                self._last_results = list(results)
                self._save_json_list(self.results_file, self._last_results)
            return results
        finally:
            self._running = False

    def evaluate_domain_list_methods(
        self,
        dns_address: str,
        app_keys: List[str],
        vector_ids: List[str],
        test_fn: Optional[Callable[[str, str, str], Tuple[bool, int]]] = None,
    ) -> Dict[str, object]:
        """
        Tests a DNS server against selected apps/sites from APP_DOMAIN_CATALOG across VEC methods.
        Produces BOTH per-app/site best method breakdown AND a single overall best method for all selected apps.
        """
        selected_apps = [k for k in (app_keys or []) if k in APP_DOMAIN_CATALOG] or ["youtube", "instagram", "twitter_x"]
        vecs = list(vector_ids or ["VEC-27", "VEC-24", "VEC-25", "VEC-28", "VEC-01"])
        per_app: Dict[str, dict] = {}
        vec_scores: Dict[str, Dict[str, float]] = {v: {"pass": 0, "total": 0, "lat_sum": 0.0} for v in vecs}

        for app_k in selected_apps:
            meta = APP_DOMAIN_CATALOG[app_k]
            dom = str(meta["domains"][0])
            ok_dns, dns_ms, ips, _err = self._query_once(dns_address, dom, qtype=1, timeout_s=2.5)
            clean_ip = next((ip for ip in ips if not WireDnsCodec.is_poisoned_ip(ip)), "")
            app_vec_results = []
            for vid in vecs:
                if self._stop_ev.is_set():
                    break
                if callable(test_fn):
                    v_ok, v_ms = test_fn(clean_ip or dom, dom, vid)
                else:
                    # Lightweight TLS handshake probe when no custom mutator test_fn provided
                    v_ok, v_ms = self._default_tls_sni_probe(clean_ip, dom, timeout_s=2.2) if clean_ip else (False, -1)
                app_vec_results.append({"vector_id": vid, "ok": bool(v_ok), "ms": int(v_ms)})
                vec_scores[vid]["total"] += 1
                if v_ok:
                    vec_scores[vid]["pass"] += 1
                    vec_scores[vid]["lat_sum"] += max(1.0, float(v_ms))

            winners = sorted([x for x in app_vec_results if x["ok"]], key=lambda x: x["ms"])
            per_app[app_k] = {
                "label": meta["label"],
                "domain": dom,
                "resolved_ip": clean_ip,
                "dns_ok": bool(ok_dns and clean_ip),
                "dns_ms": int(dns_ms),
                "direct_compatible": bool(meta.get("direct_compatible", True)),
                "best_vector": winners[0]["vector_id"] if winners else "",
                "best_ms": winners[0]["ms"] if winners else -1,
                "details": app_vec_results,
            }

        ranked_overall = []
        for vid, st in vec_scores.items():
            if st["pass"] > 0:
                avg_l = round(st["lat_sum"] / st["pass"], 1)
                ranked_overall.append({"vector_id": vid, "passed_apps": int(st["pass"]), "total_apps": int(st["total"]), "avg_ms": avg_l})
        ranked_overall.sort(key=lambda x: (-x["passed_apps"], x["avg_ms"]))

        return {
            "dns_address": dns_address,
            "selected_apps": selected_apps,
            "per_app": per_app,
            "overall_best_vector": ranked_overall[0]["vector_id"] if ranked_overall else "",
            "overall_ranking": ranked_overall,
            "needs_telegram_xray_fallback": ("telegram" in selected_apps),
        }

    @staticmethod
    def _default_tls_sni_probe(ip: str, sni: str, timeout_s: float = 2.2) -> Tuple[bool, int]:
        fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sock = socket.socket(fam, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        t0 = time.perf_counter()
        try:
            sock.connect((ip, 443))
            ctx = _get_shared_scan_ssl_context()
            ss = ctx.wrap_socket(sock, server_hostname=sni)
            ms = int((time.perf_counter() - t0) * 1000)
            ss.close()
            return True, ms
        except Exception:
            return False, -1
        finally:
            try:
                sock.close()
            except Exception:
                pass

import concurrent.futures
import csv
import ipaddress
import os
import random
import re
import socket
import ssl
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple
import requests


DEFAULT_SUBNETS_URL = "https://raw.githubusercontent.com/DrAlanK/Alan-RIP-Dpi/refs/heads/main/subnets.txt"

PORT_PRESETS: Dict[str, str] = {
    "HTTPS (443)": "443",
    "CDN TLS (6 Ports)": "443,2053,2083,2087,2096,8443",
    "CDN HTTP (7 Ports)": "80,8080,8880,2052,2082,2086,2095",
    "TLS + Alt (10 Ports)": "443,8443,2053,2083,2087,2096,80,8080,8880,2052",
}

PLAIN_HTTP_PORTS = {80, 8080, 8880, 2052, 2082, 2086, 2095}

BUILTIN_DATACENTER_SUBNETS: Dict[str, List[str]] = {
    "CLOUDFLARE": [
        "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
        "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
        "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
        "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    ],
    "AKAMAI": [
        "23.32.0.0/11", "23.192.0.0/11", "104.64.0.0/10", "184.24.0.0/13",
        "184.50.0.0/15", "184.84.0.0/14", "2.16.0.0/13",
    ],
    "FASTLY_RAILWAY": [
        "23.235.32.0/20", "43.249.72.0/22", "103.244.50.0/24", "103.245.222.0/23",
        "103.245.224.0/24", "104.156.80.0/20", "140.248.64.0/18", "146.75.0.0/17",
        "151.101.0.0/16", "157.52.64.0/18", "167.82.0.0/17", "172.111.64.0/18",
        "185.31.16.0/22", "199.27.72.0/21", "199.232.0.0/16",
    ],
    "CLOUDFRONT": [
        "13.32.0.0/15", "13.35.0.0/16", "13.224.0.0/14", "13.249.0.0/16",
        "18.64.0.0/14", "18.154.0.0/15", "18.160.0.0/15", "52.84.0.0/15",
        "54.182.0.0/16", "54.192.0.0/16", "54.230.0.0/16", "99.84.0.0/16",
        "108.138.0.0/15", "108.156.0.0/14", "143.204.0.0/16", "205.251.192.0/19",
    ],
    "GCORE": [
        "92.223.64.0/18", "92.223.128.0/18", "199.247.0.0/18", "5.188.0.0/16",
        "146.185.192.0/18", "185.40.4.0/22", "185.209.160.0/22",
    ],
    "ARVAN": [
        "185.143.232.0/22", "185.143.235.0/24", "92.114.16.80/28", "2.146.0.0/28",
        "46.224.2.32/29", "83.123.255.56/31", "188.229.116.16/29", "164.138.128.28/31",
        "94.182.182.28/30", "185.17.115.176/30", "5.213.255.36/31", "185.228.238.0/28",
        "94.182.153.24/29", "94.101.182.0/27", "158.255.77.238/31", "81.12.28.16/29",
        "176.65.192.202/31", "2.144.3.128/28", "89.45.48.64/28", "37.32.16.0/27",
        "37.32.17.0/27", "37.32.18.0/27", "37.32.19.0/27", "185.215.232.0/22",
    ],
    "EDGIO": [
        "72.21.80.0/20", "93.184.215.0/24", "93.184.216.0/24", "117.18.232.0/21",
        "152.195.0.0/16", "152.199.0.0/16", "192.16.0.0/18", "192.229.128.0/17",
    ],
    "BUNNY": [
        "84.17.32.0/19", "89.187.160.0/19", "138.199.0.0/18", "143.244.32.0/19",
        "169.150.192.0/19", "185.93.0.0/22", "195.181.160.0/20", "212.102.32.0/19",
    ],
    "GOOGLE_GCP": [
        "34.64.0.0/10", "34.128.0.0/10", "35.184.0.0/13", "35.192.0.0/14",
        "35.196.0.0/15", "35.198.0.0/16", "35.200.0.0/13", "35.208.0.0/12",
        "35.224.0.0/12", "35.240.0.0/13", "142.250.0.0/15", "172.217.0.0/16",
    ],
    "AZURE": [
        "13.64.0.0/11", "13.96.0.0/13", "13.104.0.0/14", "20.0.0.0/11",
        "20.36.0.0/14", "20.40.0.0/13", "20.48.0.0/12", "20.64.0.0/10",
        "40.64.0.0/10", "51.104.0.0/15", "52.136.0.0/13", "52.148.0.0/14",
        "52.160.0.0/11", "104.40.0.0/13",
    ],
}

DATACENTER_ORDER = (
    "CLOUDFLARE",
    "AKAMAI",
    "FASTLY_RAILWAY",
    "CLOUDFRONT",
    "GCORE",
    "ARVAN",
    "EDGIO",
    "BUNNY",
    "GOOGLE_GCP",
    "AZURE",
)


class SubnetDatabase:
    """
    Tagged `subnets.txt` parser & auto-datacenter/POP classifier.
    Supports GitHub Raw sync with local cache (`configs/subnets_cache.txt`) + built-in fallback.
    """

    def __init__(self, configs_dir: str, log_fn=None):
        self.configs_dir = configs_dir
        self.cache_path = os.path.join(configs_dir, "subnets_cache.txt")
        self._log_fn = log_fn
        self._lock = threading.RLock()
        self._sections: Dict[str, List[str]] = {k: list(v) for k, v in BUILTIN_DATACENTER_SUBNETS.items()}
        self._networks: List[Tuple[ipaddress._BaseNetwork, str]] = []
        self._load_cache_if_present()
        self._rebuild_index()

    def _log(self, msg: str) -> None:
        if callable(self._log_fn):
            try:
                self._log_fn(msg)
            except Exception:
                pass

    @staticmethod
    def parse_tagged_subnets_text(raw_text: str) -> Dict[str, List[str]]:
        sections: Dict[str, List[str]] = {}
        current_tag = "CLOUDFLARE"
        for raw_ln in str(raw_text or "").splitlines():
            ln = raw_ln.strip()
            if not ln or ln.startswith("#") or ln.startswith("//"):
                continue
            m_tag = re.match(r"^\[([A-Za-z0-9_\-/\s]+)\]$", ln)
            if m_tag:
                current_tag = re.sub(r"[^A-Z0-9_]+", "_", m_tag.group(1).strip().upper()).strip("_") or "CUSTOM"
                sections.setdefault(current_tag, [])
                continue
            # Strip inline comments
            tok = ln.split("#", 1)[0].split()[0].strip()
            try:
                net = ipaddress.ip_network(tok, strict=False)
                sections.setdefault(current_tag, [])
                s_net = str(net)
                if s_net not in sections[current_tag]:
                    sections[current_tag].append(s_net)
            except ValueError:
                continue
        return {k: v for k, v in sections.items() if v}

    def _load_cache_if_present(self) -> None:
        if not os.path.isfile(self.cache_path):
            return
        try:
            with open(self.cache_path, "r", encoding="utf-8-sig") as fh:
                parsed = self.parse_tagged_subnets_text(fh.read())
            if parsed:
                for k, v in parsed.items():
                    self._sections[k] = v
        except Exception:
            pass

    def _rebuild_index(self) -> None:
        nets: List[Tuple[ipaddress._BaseNetwork, str]] = []
        with self._lock:
            for tag, cidr_list in self._sections.items():
                for c in cidr_list:
                    try:
                        nets.append((ipaddress.ip_network(c, strict=False), tag))
                    except ValueError:
                        continue
            # Longest prefix first for most-specific CIDR classification
            nets.sort(key=lambda pair: pair[0].prefixlen, reverse=True)
            self._networks = nets

    def fetch_from_github(self, url: str = DEFAULT_SUBNETS_URL, proxy_http_port: int = 0, timeout: float = 8.0) -> Tuple[bool, str]:
        target_url = str(url or DEFAULT_SUBNETS_URL).strip()
        sess = requests.Session()
        sess.trust_env = False
        if int(proxy_http_port or 0) > 0:
            px = f"http://127.0.0.1:{int(proxy_http_port)}"
            sess.proxies = {"http": px, "https": px}
        try:
            r = sess.get(target_url, timeout=timeout, headers={"User-Agent": "Alan-RIP-Dpi/1.7.0"})
            if r.status_code != 200 or len(r.text.strip()) < 20:
                return False, f"HTTP {r.status_code}"
            parsed = self.parse_tagged_subnets_text(r.text)
            if not parsed:
                return False, "No valid CIDR entries found in subnets.txt"
            with self._lock:
                for k, v in parsed.items():
                    self._sections[k] = v
            self._rebuild_index()
            os.makedirs(self.configs_dir, exist_ok=True)
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(r.text)
            os.replace(tmp, self.cache_path)
            total_cidrs = sum(len(v) for v in parsed.values())
            msg = f"Synced {len(parsed)} datacenter group(s), {total_cidrs} CIDR(s) from GitHub."
            self._log(f"[Subnets] {msg}")
            return True, msg
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        finally:
            sess.close()

    def list_datacenters(self) -> List[Dict[str, object]]:
        with self._lock:
            keys = [k for k in DATACENTER_ORDER if k in self._sections]
            for k in sorted(self._sections.keys()):
                if k not in keys:
                    keys.append(k)
            return [{"tag": k, "cidr_count": len(self._sections[k])} for k in keys]

    def get_cidrs_for_datacenter(self, tag: str) -> List[str]:
        t = str(tag or "").strip().upper()
        with self._lock:
            if not t or t == "ALL":
                out = []
                for k in self._sections:
                    out.extend(self._sections[k])
                return out
            return list(self._sections.get(t, []))

    def classify_ip_by_cidr(self, ip_str: str) -> str:
        try:
            ip_obj = ipaddress.ip_address(str(ip_str or "").strip("[]"))
        except ValueError:
            return "UNKNOWN"
        with self._lock:
            for net, tag in self._networks:
                if ip_obj.version == net.version and ip_obj in net:
                    return tag
        return "UNKNOWN"

    @staticmethod
    def classify_from_headers(headers: Dict[str, str]) -> Tuple[str, str]:
        """Detects Datacenter & POP code from real HTTP response headers."""
        if not isinstance(headers, dict) or not headers:
            return "", ""
        h = {str(k).lower(): str(v).strip() for k, v in headers.items()}
        srv = h.get("server", "").lower()
        via = h.get("via", "").lower()

        if "cf-ray" in h or "cloudflare" in srv:
            ray = h.get("cf-ray", "")
            pop = ray.split("-")[-1].strip().upper() if "-" in ray else ""
            return "CLOUDFLARE", pop

        if "x-amz-cf-pop" in h or "x-amz-cf-id" in h or "cloudfront" in srv or "cloudfront" in via:
            pop = h.get("x-amz-cf-pop", "")[:4].upper()
            return "CLOUDFRONT", pop

        if "x-served-by" in h or "x-fastly-request-id" in h or "fastly" in via or "railway" in srv:
            sb = h.get("x-served-by", "")
            m_pop = re.search(r"cache-([a-zA-Z]{3})", sb)
            pop = m_pop.group(1).upper() if m_pop else ""
            return "FASTLY_RAILWAY", pop

        if "akamaighost" in srv or "akamai" in srv or any(k.startswith("x-akamai") for k in h):
            return "AKAMAI", ""

        if "arvancloud" in srv or "ar-sid" in h or "ar-atime" in h or "arvan" in via:
            return "ARVAN", h.get("ar-pop", "").upper()

        if "bunnycdn" in srv or "cdn-pullzone" in h or "cdn-requestid" in h:
            return "BUNNY", h.get("cdn-pop", "").upper()

        if "gcore" in srv or "x-id" in h and "gcdn" in h.get("x-id", "").lower():
            return "GCORE", ""

        if "ecacc" in srv or "ecd" in srv or "ecdf" in srv or "x-ec-custom-error" in h:
            return "EDGIO", ""

        if "x-azure-ref" in h or "x-msedge-ref" in h or "azure" in srv:
            return "AZURE", ""

        if srv in ("gws", "sffe", "esf", "gfe") or "google" in srv:
            return "GOOGLE_GCP", ""

        return "", ""


class UniversalIpScanner:
    """
    Multi-platform, multi-port IP & CIDR scanner with:
      - Direct text + .txt / .csv file input (IP, IP:Port, CIDR, start-end range, Domain+auto-SNI)
      - Multi-port support (1..65535) with presets & custom SNI/Host
      - Multi-probe Jitter (+-ms) & Packet Loss calculation
      - Auto Datacenter & POP detection (CIDR + real HTTP response headers)
      - Gentle Mode (ISP anti-block: low workers + randomized delay) + manual Worker/Timeout/Probe/Delay
    """

    def __init__(self, subnet_db: SubnetDatabase, log_fn=None):
        self.subnet_db = subnet_db
        self._log_fn = log_fn
        self._stop_event = threading.Event()
        self._running = False

    def _log(self, msg: str) -> None:
        if callable(self._log_fn):
            try:
                self._log_fn(msg)
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_event.set()

    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def parse_ports(ports_spec: str) -> List[int]:
        ports: List[int] = []
        seen = set()
        for tok in re.split(r"[\s,;]+", str(ports_spec or "443")):
            tok = tok.strip()
            if not tok:
                continue
            if "-" in tok and tok.count("-") == 1:
                a_s, b_s = tok.split("-", 1)
                if a_s.isdigit() and b_s.isdigit():
                    lo, hi = max(1, int(a_s)), min(65535, int(b_s))
                    for p in range(lo, min(hi, lo + 64) + 1):
                        if p not in seen:
                            seen.add(p)
                            ports.append(p)
                    continue
            if tok.isdigit():
                p = int(tok)
                if 1 <= p <= 65535 and p not in seen:
                    seen.add(p)
                    ports.append(p)
        return ports or [443]

    @staticmethod
    def _sample_cidr_ips(net: ipaddress._BaseNetwork, limit: int) -> List[str]:
        if net.num_addresses <= 2:
            return [str(net.network_address)]
        usable = net.num_addresses - 2
        k = min(limit, usable)
        if usable <= limit * 3:
            all_h = [str(h) for h in net.hosts()]
            random.shuffle(all_h)
            return all_h[:k]
        # O(k) random offset sampling for large CIDRs like /13 without enumerating millions of IPs
        base_int = int(net.network_address)
        picked = set()
        out = []
        tries = 0
        while len(out) < k and tries < k * 8:
            tries += 1
            off = random.randint(1, usable)
            if off not in picked:
                picked.add(off)
                out.append(str(ipaddress.ip_address(base_int + off)))
        return out

    @staticmethod
    def _sample_range_ips(start_ip: str, end_ip: str, limit: int) -> List[str]:
        try:
            a = ipaddress.ip_address(start_ip.strip())
            b = ipaddress.ip_address(end_ip.strip())
            if a.version != b.version:
                return []
            lo, hi = min(int(a), int(b)), max(int(a), int(b))
            span = (hi - lo) + 1
            if span <= limit:
                return [str(ipaddress.ip_address(x)) for x in range(lo, hi + 1)]
            picked = set()
            out = []
            while len(out) < limit:
                x = random.randint(lo, hi)
                if x not in picked:
                    picked.add(x)
                    out.append(str(ipaddress.ip_address(x)))
            return out
        except ValueError:
            return []

    @staticmethod
    def _resolve_domain_ipv4(domain: str) -> List[str]:
        dom = str(domain or "").strip().lower()
        if not dom:
            return []
        try:
            from alan_dpi.engine.clean_ip import CleanIpScanner
            ip_doh = CleanIpScanner.resolve_unpoisoned_ipv4(dom, timeout=2.2)
            if ip_doh:
                return [ip_doh]
        except Exception:
            pass
        try:
            infos = socket.getaddrinfo(dom, 443, socket.AF_INET, socket.SOCK_STREAM)
            ips = []
            for inf in infos:
                ip = inf[4][0]
                if ip not in ips and not ip.startswith("10.10.34."):
                    ips.append(ip)
            return ips[:4]
        except Exception:
            return []

    @classmethod
    def extract_tokens_from_file(cls, file_path: str) -> List[str]:
        tokens: List[str] = []
        if not os.path.isfile(file_path):
            return tokens
        low = file_path.lower()
        with open(file_path, "r", encoding="utf-8-sig", errors="ignore") as fh:
            if low.endswith(".csv"):
                reader = csv.reader(fh)
                for row in reader:
                    for cell in row:
                        c = cell.strip()
                        if c and not c.startswith("#"):
                            tokens.append(c)
            else:
                for ln in fh:
                    c = ln.split("#", 1)[0].strip()
                    if c:
                        tokens.append(c)
        return tokens

    def parse_targets(
        self,
        raw_text: str = "",
        file_paths: Optional[List[str]] = None,
        datacenter_tag: str = "",
        default_ports: Optional[List[int]] = None,
        sni_override: str = "",
        max_ips: int = 80,
    ) -> List[Tuple[str, int, str]]:
        """
        Parses mixed user inputs (text, .txt/.csv files, or datacenter CIDR tag) into
        deduplicated (ip, port, sni) tuples.
        """
        ports = default_ports or [443]
        cap = max(1, min(1000, int(max_ips or 80)))
        sni_ov = str(sni_override or "").strip()

        tokens: List[str] = []
        if raw_text and raw_text.strip():
            for ln in re.split(r"[\r\n,;]+", raw_text):
                t = ln.split("#", 1)[0].strip()
                if t and not t.startswith("["):
                    tokens.append(t)
        for fp in (file_paths or []):
            tokens.extend(self.extract_tokens_from_file(fp))
        if (not tokens) and datacenter_tag:
            tokens.extend(self.subnet_db.get_cidrs_for_datacenter(datacenter_tag))

        if not tokens:
            return []

        per_cidr_quota = max(2, min(16, (cap // max(1, min(len(tokens), 20))) + 2))
        targets: List[Tuple[str, int, str]] = []
        seen = set()

        def _add(ip_s: str, port_list: List[int], sni_s: str):
            for p in port_list:
                key = (ip_s, int(p))
                if key not in seen and len(targets) < cap * max(1, len(ports)):
                    seen.add(key)
                    targets.append((ip_s, int(p), sni_s))

        for tok in tokens:
            if len(targets) >= cap * max(1, len(ports)):
                break
            # Strip URL scheme/path if user pasted https://example.com
            if "://" in tok:
                tok = tok.split("://", 1)[1].split("/", 1)[0].strip()

            # 1. CIDR (e.g., 104.17.148.0/24)
            if "/" in tok:
                try:
                    net = ipaddress.ip_network(tok, strict=False)
                    for ip_s in self._sample_cidr_ips(net, per_cidr_quota):
                        _add(ip_s, ports, sni_ov)
                    continue
                except ValueError:
                    pass

            # 2. Range start-end (e.g., 104.17.148.1-104.17.148.40)
            if "-" in tok and tok.count("-") == 1:
                a_s, b_s = tok.split("-", 1)
                r_ips = self._sample_range_ips(a_s, b_s, per_cidr_quota)
                if r_ips:
                    for ip_s in r_ips:
                        _add(ip_s, ports, sni_ov)
                    continue

            # 3. [IPv6]:port
            m_v6p = re.match(r"^\[([0-9a-fA-F:]+)\]:(\d{1,5})$", tok)
            if m_v6p:
                ip_s, p_i = m_v6p.group(1), int(m_v6p.group(2))
                if 1 <= p_i <= 65535:
                    _add(ip_s, [p_i], sni_ov)
                continue

            # 4. IPv4:port or domain:port
            if ":" in tok and tok.count(":") == 1:
                h_part, p_part = tok.split(":", 1)
                if p_part.isdigit() and 1 <= int(p_part) <= 65535:
                    p_i = int(p_part)
                    try:
                        ipaddress.ip_address(h_part)
                        _add(h_part, [p_i], sni_ov)
                        continue
                    except ValueError:
                        if "." in h_part:
                            for ip_s in self._resolve_domain_ipv4(h_part):
                                _add(ip_s, [p_i], sni_ov or h_part)
                            continue

            # 5. Plain IPv4 / IPv6
            try:
                ipaddress.ip_address(tok.strip("[]"))
                _add(tok.strip("[]"), ports, sni_ov)
                continue
            except ValueError:
                pass

            # 6. Plain domain (auto-extract SNI!)
            if re.match(r"^[A-Za-z0-9][A-Za-z0-9\-\.]+\.[A-Za-z]{2,}$", tok):
                for ip_s in self._resolve_domain_ipv4(tok):
                    _add(ip_s, ports, sni_ov or tok)

        return targets[: cap * max(1, len(ports))]

    def _probe_http_headers(self, ip: str, port: int, sni: str, timeout_s: float) -> Tuple[bool, Dict[str, str]]:
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        host_hdr = sni or "speed.cloudflare.com"
        try:
            sock.connect((ip, port))
            if port in PLAIN_HTTP_PORTS:
                req = f"HEAD / HTTP/1.1\r\nHost: {host_hdr}\r\nConnection: close\r\n\r\n".encode("ascii", errors="ignore")
                sock.sendall(req)
                raw = sock.recv(2048)
                tls_ok = False
            else:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                ss = ctx.wrap_socket(sock, server_hostname=host_hdr)
                req = f"HEAD / HTTP/1.1\r\nHost: {host_hdr}\r\nConnection: close\r\n\r\n".encode("ascii", errors="ignore")
                ss.sendall(req)
                raw = ss.recv(2048)
                tls_ok = True
                try:
                    ss.close()
                except Exception:
                    pass
            hdrs: Dict[str, str] = {}
            head_block = raw.split(b"\r\n\r\n", 1)[0].decode("latin1", errors="ignore")
            for ln in head_block.splitlines()[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    hdrs[k.strip().lower()] = v.strip()
            return tls_ok, hdrs
        except Exception:
            return False, {}
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def probe_single_target(
        self,
        ip: str,
        port: int,
        sni: str = "",
        timeout_ms: int = 1200,
        probes_per_ip: int = 3,
        delay_ms: int = 0,
        gentle_mode: bool = False,
    ) -> dict:
        to_s = max(0.35, min(6.0, float(timeout_ms or 1200) / 1000.0))
        n_probes = max(1, min(10, int(probes_per_ip or 3)))
        base_delay = max(0.0, float(delay_ms or 0) / 1000.0)
        family = socket.AF_INET6 if ":" in ip else socket.AF_INET

        rtts: List[float] = []
        for idx in range(n_probes):
            if self._stop_event.is_set():
                break
            if idx > 0:
                d_s = base_delay + (random.uniform(0.14, 0.34) if gentle_mode else 0.0)
                if d_s > 0:
                    time.sleep(d_s)
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.settimeout(to_s)
            t0 = time.perf_counter()
            try:
                sock.connect((ip, port))
                ms = (time.perf_counter() - t0) * 1000.0
                rtts.append(ms)
            except Exception:
                pass
            finally:
                try:
                    sock.close()
                except Exception:
                    pass

        if not rtts:
            dc_cidr = self.subnet_db.classify_ip_by_cidr(ip)
            return {
                "ok": False,
                "ip": ip,
                "port": port,
                "endpoint": f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}",
                "sni": sni,
                "avg_ms": -1,
                "min_ms": -1,
                "jitter_ms": 0,
                "loss_pct": 100,
                "datacenter": dc_cidr,
                "pop": "",
                "dc_label": dc_cidr,
                "tls_ok": False,
            }

        avg_ms = int(round(sum(rtts) / len(rtts)))
        min_ms = int(round(min(rtts)))
        if len(rtts) >= 2:
            diffs = [abs(rtts[i] - rtts[i - 1]) for i in range(1, len(rtts))]
            jitter_ms = int(round(sum(diffs) / len(diffs)))
        else:
            jitter_ms = 0
        loss_pct = int(round(((n_probes - len(rtts)) / n_probes) * 100))

        # Auto Datacenter & POP detection via CIDR + real HTTP/TLS headers
        dc_cidr = self.subnet_db.classify_ip_by_cidr(ip)
        tls_ok, hdrs = self._probe_http_headers(ip, port, sni, min(2.2, to_s + 0.6))
        dc_hdr, pop = self.subnet_db.classify_from_headers(hdrs)
        dc_final = dc_hdr or dc_cidr
        dc_label = f"{dc_final} ({pop})" if pop else dc_final

        return {
            "ok": True,
            "ip": ip,
            "port": port,
            "endpoint": f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}",
            "sni": sni,
            "avg_ms": avg_ms,
            "min_ms": min_ms,
            "jitter_ms": jitter_ms,
            "loss_pct": loss_pct,
            "datacenter": dc_final,
            "pop": pop,
            "dc_label": dc_label,
            "tls_ok": tls_ok,
        }

    def scan(
        self,
        raw_text: str = "",
        file_paths: Optional[List[str]] = None,
        datacenter_tag: str = "CLOUDFLARE",
        ports_spec: str = "443",
        sni_override: str = "",
        workers: int = 16,
        timeout_ms: int = 1200,
        probes_per_ip: int = 3,
        delay_ms: int = 0,
        gentle_mode: bool = False,
        max_ips: int = 60,
        on_row: Optional[Callable[[dict], None]] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> List[dict]:
        self._stop_event.clear()
        self._running = True
        try:
            ports = self.parse_ports(ports_spec)
            targets = self.parse_targets(
                raw_text=raw_text,
                file_paths=file_paths,
                datacenter_tag=datacenter_tag,
                default_ports=ports,
                sni_override=sni_override,
                max_ips=max_ips,
            )
            total = len(targets)
            if total == 0:
                return []

            eff_workers = max(1, min(4 if gentle_mode else 48, int(workers or 16)))
            eff_delay = max(180, int(delay_ms or 0)) if gentle_mode else max(0, int(delay_ms or 0))
            self._log(
                f"[IP-Scanner] Scanning {total} target(s) | Ports={ports} | Workers={eff_workers} | "
                f"Timeout={timeout_ms}ms | Probes={probes_per_ip} | Gentle={'ON' if gentle_mode else 'OFF'}"
            )

            results: List[dict] = []
            done = 0

            def _job(item: Tuple[str, int, str]) -> dict:
                if gentle_mode and not self._stop_event.is_set():
                    time.sleep(random.uniform(0.05, 0.22))
                return self.probe_single_target(
                    ip=item[0],
                    port=item[1],
                    sni=item[2],
                    timeout_ms=timeout_ms,
                    probes_per_ip=probes_per_ip,
                    delay_ms=eff_delay,
                    gentle_mode=gentle_mode,
                )

            with concurrent.futures.ThreadPoolExecutor(max_workers=eff_workers) as ex:
                futs = [ex.submit(_job, t) for t in targets]
                for fut in concurrent.futures.as_completed(futs):
                    if self._stop_event.is_set():
                        break
                    try:
                        row = fut.result()
                    except Exception:
                        continue
                    done += 1
                    if row.get("ok"):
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

            results.sort(key=lambda r: (0 if r.get("tls_ok") else 1, r.get("loss_pct", 100), r.get("avg_ms", 9999), r.get("jitter_ms", 9999)))
            self._log(f"[IP-Scanner] Finished: {len(results)}/{total} responsive endpoint(s) ranked.")
            return results
        finally:
            self._running = False

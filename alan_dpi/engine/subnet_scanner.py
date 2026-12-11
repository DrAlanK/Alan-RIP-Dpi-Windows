import base64
import concurrent.futures
import csv
import fnmatch
import ipaddress
import json
import os
import random
import re
import socket
import ssl
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple
import requests


DEFAULT_SUBNETS_URL = "https://raw.githubusercontent.com/DrAlanK/Alan-RIP-Dpi-Windows/refs/heads/main/subnets.txt"

_SHARED_SCAN_SSL_CTX = None
_SHARED_SSL_LOCK = threading.Lock()


def _get_shared_scan_ssl_context() -> ssl.SSLContext:
    global _SHARED_SCAN_SSL_CTX
    if _SHARED_SCAN_SSL_CTX is None:
        with _SHARED_SSL_LOCK:
            if _SHARED_SCAN_SSL_CTX is None:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                if hasattr(ssl, "TLSVersion"):
                    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                _SHARED_SCAN_SSL_CTX = ctx
    return _SHARED_SCAN_SSL_CTX


PLAIN_HTTP_PORTS = {80, 8080, 8880, 2052, 2082, 2086, 2095}


class SubnetDatabase:
    """
    Single-Source-of-Truth Datacenter Subnets Database (v1.8.0):
      - Reads strictly from repository-root `subnets.txt` when present.
      - Deleting a [DATACENTER] section from `subnets.txt` removes it immediately from the UI.
      - Supports both `[TAG]` and `[TAG | Custom Display Name]` headers while preserving file order.
    """

    def __init__(self, configs_dir: str, log_fn=None):
        self.configs_dir = configs_dir
        self.repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.repo_subnets_path = os.path.join(self.repo_root, "subnets.txt")
        self.cache_path = os.path.join(configs_dir, "subnets_cache.txt")
        self._log_fn = log_fn
        self._lock = threading.RLock()
        self._sections: Dict[str, List[str]] = {}
        self._labels: Dict[str, str] = {}
        self._section_order: List[str] = []
        self._networks: List[Tuple[ipaddress._BaseNetwork, str]] = []
        self.reload_local_sources()

    def _log(self, msg: str) -> None:
        if callable(self._log_fn):
            try:
                self._log_fn(msg)
            except Exception:
                pass

    @staticmethod
    def parse_tagged_subnets_text(raw_text: str) -> Tuple[Dict[str, List[str]], Dict[str, str], List[str]]:
        sections: Dict[str, List[str]] = {}
        labels: Dict[str, str] = {}
        order: List[str] = []
        current_tag = ""

        for raw_ln in str(raw_text or "").splitlines():
            ln = raw_ln.strip()
            if not ln or ln.startswith("#") or ln.startswith("//"):
                continue
            m_tag = re.match(r"^\[([^\]]+)\]$", ln)
            if m_tag:
                inside = m_tag.group(1).strip()
                if "|" in inside:
                    raw_tag, disp = inside.split("|", 1)
                    disp = disp.strip()
                else:
                    raw_tag, disp = inside, ""
                tag = re.sub(r"[^A-Z0-9_]+", "_", raw_tag.strip().upper()).strip("_") or "CUSTOM"
                current_tag = tag
                if tag not in sections:
                    sections[tag] = []
                    order.append(tag)
                if disp:
                    labels[tag] = disp
                elif tag not in labels:
                    labels[tag] = tag
                continue
            if not current_tag:
                current_tag = "CUSTOM"
                sections.setdefault(current_tag, [])
                labels.setdefault(current_tag, current_tag)
                if current_tag not in order:
                    order.append(current_tag)
            tok = ln.split("#", 1)[0].split()[0].strip()
            try:
                net = ipaddress.ip_network(tok, strict=False)
                s_net = str(net)
                if s_net not in sections[current_tag]:
                    sections[current_tag].append(s_net)
            except ValueError:
                continue

        clean_order = [t for t in order if sections.get(t)]
        clean_sections = {t: sections[t] for t in clean_order}
        clean_labels = {t: labels.get(t, t) for t in clean_order}
        return clean_sections, clean_labels, clean_order

    def _active_source_path(self) -> str:
        if os.path.isfile(self.repo_subnets_path):
            return self.repo_subnets_path
        if os.path.isfile(self.cache_path):
            return self.cache_path
        return ""

    def reload_local_sources(self) -> List[Dict[str, object]]:
        """Reloads STRICTLY from active `subnets.txt` so removed datacenters vanish immediately."""
        src_path = self._active_source_path()
        sections, labels, order = {}, {}, []
        if src_path:
            try:
                with open(src_path, "r", encoding="utf-8-sig") as fh:
                    sections, labels, order = self.parse_tagged_subnets_text(fh.read())
            except Exception as exc:
                self._log(f"[Subnets] Read error: {exc}")
        with self._lock:
            self._sections = sections
            self._labels = labels
            self._section_order = order
        self._rebuild_index()
        return self.list_datacenters()

    def _rebuild_index(self) -> None:
        nets: List[Tuple[ipaddress._BaseNetwork, str]] = []
        with self._lock:
            for tag, cidr_list in self._sections.items():
                for c in cidr_list:
                    try:
                        nets.append((ipaddress.ip_network(c, strict=False), tag))
                    except ValueError:
                        continue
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
            r = sess.get(target_url, timeout=timeout, headers={"User-Agent": "Alan-RIP-Dpi/1.8.0"})
            if r.status_code != 200 or len(r.text.strip()) < 15:
                return False, f"HTTP {r.status_code}"
            sections, _labels, order = self.parse_tagged_subnets_text(r.text)
            if not sections:
                return False, "No valid CIDR entries found in remote subnets.txt"
            # Write directly to repo subnets.txt if writable so it stays the single source of truth
            wrote = False
            try:
                tmp = self.repo_subnets_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(r.text)
                os.replace(tmp, self.repo_subnets_path)
                wrote = True
            except Exception:
                wrote = False
            if not wrote:
                os.makedirs(self.configs_dir, exist_ok=True)
                tmp = self.cache_path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(r.text)
                os.replace(tmp, self.cache_path)
            self.reload_local_sources()
            total_cidrs = sum(len(v) for v in sections.values())
            msg = f"Synced {len(order)} datacenter(s) ({total_cidrs} CIDRs)."
            self._log(f"[Subnets] {msg}")
            return True, msg
        except Exception as exc:
            return False, f"{type(exc).__name__}: {exc}"
        finally:
            sess.close()

    def list_datacenters(self) -> List[Dict[str, object]]:
        """Returns exact datacenters currently present in `subnets.txt` (in file order)."""
        with self._lock:
            out: List[Dict[str, object]] = []
            for tag in self._section_order:
                cidrs = self._sections.get(tag) or []
                if cidrs:
                    out.append({
                        "tag": tag,
                        "label": self._labels.get(tag, tag),
                        "cidr_count": len(cidrs),
                    })
            return out

    def get_cidrs_for_datacenters(self, tags: Optional[List[str]] = None) -> List[str]:
        with self._lock:
            if not tags or any(str(t).strip().upper() == "ALL" for t in tags):
                out = []
                for k in self._section_order:
                    out.extend(self._sections.get(k) or [])
                return out
            out = []
            seen = set()
            for raw_t in tags:
                t = str(raw_t or "").strip().upper()
                for c in (self._sections.get(t) or []):
                    if c not in seen:
                        seen.add(c)
                        out.append(c)
            return out

    def get_cidrs_for_datacenter(self, tag: str) -> List[str]:
        return self.get_cidrs_for_datacenters([tag] if tag else None)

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
        if not isinstance(headers, dict) or not headers:
            return "", ""
        h = {str(k).lower(): str(v).strip() for k, v in headers.items()}
        srv = h.get("server", "").lower()
        via = h.get("via", "").lower()
        if "cf-ray" in h or "cloudflare" in srv:
            ray = h.get("cf-ray", "")
            return "CLOUDFLARE", (ray.split("-")[-1].strip().upper() if "-" in ray else "")
        if "x-amz-cf-pop" in h or "x-amz-cf-id" in h or "cloudfront" in srv or "cloudfront" in via:
            return "CLOUDFRONT", h.get("x-amz-cf-pop", "")[:4].upper()
        if "x-served-by" in h or "x-fastly-request-id" in h or "fastly" in via or "railway" in srv:
            m = re.search(r"cache-([a-zA-Z]{3})", h.get("x-served-by", ""))
            return "FASTLY_RAILWAY", (m.group(1).upper() if m else "")
        if "akamaighost" in srv or "akamai" in srv or any(k.startswith("x-akamai") for k in h):
            return "AKAMAI", ""
        if "arvancloud" in srv or "ar-sid" in h or "arvan" in via:
            return "ARVAN", h.get("ar-pop", "").upper()
        if "bunnycdn" in srv or "cdn-pullzone" in h:
            return "BUNNY", h.get("cdn-pop", "").upper()
        if "gcore" in srv or ("x-id" in h and "gcdn" in h.get("x-id", "").lower()):
            return "GCORE", ""
        if "ecacc" in srv or "ecd" in srv or "x-ec-custom-error" in h:
            return "EDGIO", ""
        if "x-azure-ref" in h or "x-msedge-ref" in h or "azure" in srv:
            return "AZURE", ""
        if srv in ("gws", "sffe", "esf", "gfe") or "google" in srv:
            return "GOOGLE_GCP", ""
        return "", ""


class UniversalIpScanner:
    """
    v1.8.0 Pro 3-Stage Clean IP Scanner:
      - Unlimited custom ports & port ranges (zero forced packs)
      - Multi-Datacenter scanning strictly driven by live `subnets.txt`
      - Full Fragment & FinalMask JSON support during TLS/HTTP probing via FinalMaskLoopbackProxy
      - Granular Stage 1/2/3 settings: separate DL & UL toggles with custom KB sizes, Max Ping/Jitter/Loss,
        Min DL KB/s, IPv4/IPv6 filter, Random Delay Jitter, Gentle Mode, Max Healthy Results target
      - Rich full telemetry dict (incl. raw server headers & cert details) for per-IP Details inspection
    """

    def __init__(self, subnet_db: SubnetDatabase, log_fn=None):
        self.subnet_db = subnet_db
        self.prefs_path = os.path.join(subnet_db.configs_dir, "scanner_prefs.json")
        self._log_fn = log_fn
        self._stop_event = threading.Event()
        self._running = False
        self._logs: List[str] = []
        self._last_results: List[dict] = []

    def _log(self, msg: str) -> None:
        self._logs.append(msg)
        if len(self._logs) > 90:
            self._logs = self._logs[-90:]
        if callable(self._log_fn):
            try:
                self._log_fn(msg)
            except Exception:
                pass

    def get_recent_logs(self) -> List[str]:
        return list(self._logs)

    def get_last_results(self) -> List[dict]:
        return list(self._last_results)

    def load_prefs(self) -> dict:
        if not os.path.isfile(self.prefs_path):
            return {}
        try:
            with open(self.prefs_path, "r", encoding="utf-8-sig") as fh:
                obj = json.load(fh)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def save_prefs(self, prefs: dict) -> None:
        if not isinstance(prefs, dict):
            return
        try:
            os.makedirs(os.path.dirname(self.prefs_path), exist_ok=True)
            tmp = self.prefs_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(prefs, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, self.prefs_path)
        except Exception:
            pass

    def stop(self) -> None:
        self._stop_event.set()

    def is_running(self) -> bool:
        return self._running

    @staticmethod
    def is_poisoned_iran_ip(ip_str: str) -> bool:
        s = str(ip_str or "").strip().lower()
        return s.startswith("10.10.34.") or s in ("0.0.0.0", "127.0.0.1", "::", "::1")

    @staticmethod
    def parse_ports(ports_spec: str) -> List[int]:
        """Unlimited custom port & port-range parser (e.g. `443, 8443, 2053, 8000-8020`)."""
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
                    if lo > hi:
                        lo, hi = hi, lo
                    for p in range(lo, hi + 1):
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
    def resolve_cdn_plan(
        dc_tag: str,
        port: int,
        sni: str,
        require_colo: bool,
        check_cert: bool,
        require_ws: bool,
        finalmask_on: bool,
        enable_upload: bool,
    ) -> Dict[str, object]:
        dc = str(dc_tag or "UNKNOWN").upper()
        is_cf = dc in ("CLOUDFLARE", "CLOUDFLARE_IPV6")
        is_plain_http = int(port) in PLAIN_HTTP_PORTS
        has_sni = bool(str(sni or "").strip())
        ignored: List[str] = []

        eff_colo = bool(require_colo)
        eff_cert = bool(check_cert)
        eff_ws = bool(require_ws)
        eff_fm = bool(finalmask_on)
        eff_ul = bool(enable_upload)
        eff_sni = str(sni or "").strip()

        if is_plain_http:
            if eff_cert:
                eff_cert = False
                ignored.append("check_cert(plain_http)")
            if eff_fm:
                eff_fm = False
                ignored.append("fragment(plain_http)")
        else:
            if (not is_cf) and eff_colo:
                eff_colo = False
                ignored.append(f"require_colo({dc})")
            if dc in ("AKAMAI", "AKAMAI_IPV6") and not has_sni:
                eff_sni = "www.akamai.com"
            if (not is_cf) and dc not in ("AKAMAI", "AKAMAI_IPV6", "GOOGLE_GCP") and (not has_sni) and eff_cert:
                eff_cert = False
                ignored.append(f"check_cert_no_sni({dc})")
            if dc in ("GOOGLE_GCP", "AZURE") and (not has_sni) and eff_ws:
                eff_ws = False
                ignored.append(f"require_ws_no_sni({dc})")
            if (not is_cf) and eff_ul:
                eff_ul = False
                ignored.append(f"direct_upload({dc})")

        return {
            "require_colo": eff_colo,
            "check_cert": eff_cert,
            "require_ws": eff_ws,
            "finalmask_on": eff_fm,
            "enable_upload": eff_ul,
            "sni": eff_sni,
            "is_plain_http": is_plain_http,
            "ignored_guards": ignored,
        }

    @staticmethod
    def _resolve_domain_dual_stack(domain: str) -> List[str]:
        dom = str(domain or "").strip().lower()
        ips: List[str] = []
        if not dom:
            return ips
        try:
            from alan_dpi.engine.dns_lab import ProDnsScanner, WireDnsCodec
            sc = ProDnsScanner(configs_dir=os.path.dirname(os.path.abspath(__file__)))
            for qtype in (1, 28):
                ok, _ms, found, _e = sc._query_once("https://1.1.1.1/dns-query", dom, qtype=qtype, timeout_s=2.2)
                if ok:
                    for ip in found:
                        if ip not in ips and not WireDnsCodec.is_poisoned_ip(ip):
                            ips.append(ip)
        except Exception:
            pass
        if not ips:
            try:
                for fam in (socket.AF_INET, socket.AF_INET6):
                    try:
                        for inf in socket.getaddrinfo(dom, 443, fam, socket.SOCK_STREAM):
                            ip = inf[4][0]
                            if ip not in ips and not UniversalIpScanner.is_poisoned_iran_ip(ip):
                                ips.append(ip)
                    except Exception:
                        pass
            except Exception:
                pass
        return ips[:10]

    @staticmethod
    def _make_cidr_generator(net: ipaddress._BaseNetwork):
        if net.num_addresses <= 2:
            yield str(net.network_address)
            return
        base_int = int(net.network_address)
        usable = int(net.num_addresses) - 2
        seen = set()
        max_yield = min(usable, 256)
        tries = 0
        while len(seen) < max_yield and tries < max_yield * 10:
            tries += 1
            off = random.randint(1, usable)
            if off not in seen:
                seen.add(off)
                yield str(ipaddress.ip_address(base_int + off))

    @staticmethod
    def _make_range_generator(a_ip: str, b_ip: str):
        a = ipaddress.ip_address(a_ip.strip("[]"))
        b = ipaddress.ip_address(b_ip.strip("[]"))
        if a.version != b.version:
            return
        lo, hi = min(int(a), int(b)), max(int(a), int(b))
        span = (hi - lo) + 1
        if span <= 256:
            vals = list(range(lo, hi + 1))
            random.shuffle(vals)
            for x in vals:
                yield str(ipaddress.ip_address(x))
        else:
            seen = set()
            while len(seen) < 256:
                x = random.randint(lo, hi)
                if x not in seen:
                    seen.add(x)
                    yield str(ipaddress.ip_address(x))

    @classmethod
    def extract_tokens_from_file(cls, file_path: str) -> List[str]:
        tokens: List[str] = []
        if not os.path.isfile(file_path):
            return tokens
        low = file_path.lower()
        with open(file_path, "r", encoding="utf-8-sig", errors="ignore") as fh:
            if low.endswith(".csv"):
                for row in csv.reader(fh):
                    for cell in row:
                        c = cell.strip()
                        if c and not c.startswith("#"):
                            tokens.append(c)
            else:
                for ln in fh:
                    c = ln.split("#", 1)[0].split("//", 1)[0].strip()
                    if c:
                        tokens.append(c)
        return tokens

    def parse_targets(
        self,
        raw_text: str = "",
        file_paths: Optional[List[str]] = None,
        datacenter_tag: str = "",
        datacenter_tags: Optional[List[str]] = None,
        default_ports: Optional[List[int]] = None,
        sni_override: str = "",
        max_ips: int = 0,
        resolve_domains: bool = True,
        ip_version_filter: str = "all",
    ) -> List[Tuple[str, int, str, str]]:
        ports = default_ports or [443]
        sni_ov = str(sni_override or "").strip()
        ver_f = str(ip_version_filter or "all").strip().lower()

        tokens: List[str] = []
        if raw_text and raw_text.strip():
            for ln in re.split(r"[\r\n,;\t ]+", raw_text):
                t = ln.split("#", 1)[0].strip()
                if t and not t.startswith("["):
                    tokens.append(t)
        for fp in (file_paths or []):
            tokens.extend(self.extract_tokens_from_file(fp))
        if not tokens:
            sel_tags = list(datacenter_tags or [])
            if not sel_tags and datacenter_tag:
                sel_tags = [datacenter_tag]
            tokens.extend(self.subnet_db.get_cidrs_for_datacenters(sel_tags))

        if not tokens:
            return []

        cap = int(max_ips or 0)
        if cap <= 0:
            cap = max(120, min(6000, len(tokens) * 16))

        direct_items: List[Tuple[str, List[int], str, str]] = []
        cidr_gens: List[Tuple[object, List[int], str, str]] = []

        for tok in tokens:
            if "://" in tok:
                tok = tok.split("://", 1)[1].split("/", 1)[0].strip()
            if "/" in tok:
                try:
                    net = ipaddress.ip_network(tok, strict=False)
                    if (ver_f == "v4" and net.version != 4) or (ver_f == "v6" and net.version != 6):
                        continue
                    cidr_gens.append((self._make_cidr_generator(net), ports, sni_ov, str(net)))
                    continue
                except ValueError:
                    pass
            if "-" in tok and tok.count("-") == 1:
                a_s, b_s = tok.split("-", 1)
                try:
                    a_ip = ipaddress.ip_address(a_s.strip("[]"))
                    ipaddress.ip_address(b_s.strip("[]"))
                    if (ver_f == "v4" and a_ip.version != 4) or (ver_f == "v6" and a_ip.version != 6):
                        continue
                    cidr_gens.append((self._make_range_generator(a_s, b_s), ports, sni_ov, tok))
                    continue
                except ValueError:
                    pass
            m_v6p = re.match(r"^\[([0-9a-fA-F:]+)\]:(\d{1,5})$", tok)
            if m_v6p:
                if ver_f != "v4":
                    direct_items.append((m_v6p.group(1), [int(m_v6p.group(2))], sni_ov, tok))
                continue
            if ":" in tok and tok.count(":") == 1:
                h_part, p_part = tok.split(":", 1)
                if p_part.isdigit() and 1 <= int(p_part) <= 65535:
                    p_i = int(p_part)
                    try:
                        ip_o = ipaddress.ip_address(h_part)
                        if not ((ver_f == "v4" and ip_o.version != 4) or (ver_f == "v6" and ip_o.version != 6)):
                            direct_items.append((h_part, [p_i], sni_ov, tok))
                        continue
                    except ValueError:
                        if resolve_domains and "." in h_part:
                            for ip_s in self._resolve_domain_dual_stack(h_part):
                                direct_items.append((ip_s, [p_i], sni_ov or h_part, h_part))
                            continue
            try:
                ip_c = tok.strip("[]")
                ip_o = ipaddress.ip_address(ip_c)
                if not ((ver_f == "v4" and ip_o.version != 4) or (ver_f == "v6" and ip_o.version != 6)):
                    direct_items.append((ip_c, ports, sni_ov, tok))
                continue
            except ValueError:
                pass
            if resolve_domains and re.match(r"^[A-Za-z0-9][A-Za-z0-9\-\.]+\.[A-Za-z]{2,}$", tok):
                for ip_s in self._resolve_domain_dual_stack(tok):
                    direct_items.append((ip_s, ports, sni_ov or tok, tok))

        targets: List[Tuple[str, int, str, str]] = []
        seen = set()

        def _push(ip_s: str, p_list: List[int], sni_s: str, sub_s: str) -> bool:
            if self.is_poisoned_iran_ip(ip_s):
                return False
            is_v6 = ":" in ip_s
            if (ver_f == "v4" and is_v6) or (ver_f == "v6" and not is_v6):
                return False
            added_any = False
            for p in p_list:
                key = (ip_s, int(p))
                if key not in seen:
                    seen.add(key)
                    targets.append((ip_s, int(p), sni_s, sub_s))
                    added_any = True
            return added_any

        for ip_s, p_list, sni_s, sub_s in direct_items:
            _push(ip_s, p_list, sni_s, sub_s)

        active_gens = list(cidr_gens)
        while active_gens and len(targets) < cap * max(1, len(ports)):
            next_round = []
            for gen, p_list, sni_s, sub_s in active_gens:
                if len(targets) >= cap * max(1, len(ports)):
                    break
                try:
                    ip_s = next(gen)
                    _push(ip_s, p_list, sni_s, sub_s)
                    next_round.append((gen, p_list, sni_s, sub_s))
                except StopIteration:
                    continue
            active_gens = next_round

        return targets

    @staticmethod
    def _match_sni_cert(sni: str, cert_dict: dict) -> bool:
        if not sni or not isinstance(cert_dict, dict):
            return False
        sni_l = sni.lower().strip(".")
        sans = [v.lower() for k, v in (cert_dict.get("subjectAltName") or ()) if k.lower() == "dns"]
        for pat in sans:
            if fnmatch.fnmatch(sni_l, pat) or sni_l == pat:
                return True
        for rdn in (cert_dict.get("subject") or ()):
            for k, v in rdn:
                if k == "commonName" and (fnmatch.fnmatch(sni_l, str(v).lower()) or sni_l == str(v).lower()):
                    return True
        return False

    def _open_tcp_or_fragmented(self, ip: str, port: int, timeout_s: float, finalmask_engine=None):
        """Returns (sock, loopback_proxy_or_None). Routes via FinalMaskLoopbackProxy when fragmenting."""
        if finalmask_engine is not None:
            from alan_dpi.engine.finalmask import FinalMaskLoopbackProxy
            px = FinalMaskLoopbackProxy(ip, port, finalmask_engine)
            lp = px.start()
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout_s)
            try:
                s.connect(("127.0.0.1", lp))
                return s, px
            except Exception:
                try:
                    s.close()
                except Exception:
                    pass
                px.stop()
                raise
        fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
        s = socket.socket(fam, socket.SOCK_STREAM)
        s.settimeout(timeout_s)
        s.connect((ip, port))
        return s, None

    def probe_3stage(
        self,
        ip: str,
        port: int,
        sni: str = "",
        subnet: str = "",
        timeout_ms: int = 1500,
        probes_per_ip: int = 2,
        delay_ms: int = 0,
        random_delay_jitter: bool = False,
        gentle_mode: bool = False,
        require_colo: bool = False,
        check_cert: bool = False,
        require_ws: bool = False,
        enable_download: bool = False,
        enable_upload: bool = False,
        max_dl_kb: int = 256,
        max_ul_kb: int = 64,
        custom_dl_path: str = "",
        max_latency_ms: int = 0,
        max_jitter_ms: int = 0,
        max_loss_pct: int = 100,
        min_dl_kbps: float = 0.0,
        finalmask_engine=None,
    ) -> dict:
        dc_cidr = self.subnet_db.classify_ip_by_cidr(ip)
        plan = self.resolve_cdn_plan(
            dc_tag=dc_cidr,
            port=port,
            sni=sni,
            require_colo=require_colo,
            check_cert=check_cert,
            require_ws=require_ws,
            finalmask_on=(finalmask_engine is not None),
            enable_upload=(enable_upload and max_ul_kb > 0),
        )
        eff_fm = finalmask_engine if plan["finalmask_on"] else None
        eff_sni = plan["sni"] or "speed.cloudflare.com"
        to_s = max(0.3, min(10.0, float(timeout_ms or 1500) / 1000.0))
        if dc_cidr in ("AKAMAI", "AKAMAI_IPV6"):
            to_s = max(2.0, to_s)
        n_p = max(1, min(10, int(probes_per_ip or 2)))
        ep_str = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
        ip_ver = "IPv6" if ":" in ip else "IPv4"

        # --- STAGE 1: TCP + TLS/HTTP Discovery ---
        tcp_rtts, tls_rtts, total_rtts = [], [], []
        tls_ver, cipher_name, cert_subj, cert_issuer, cert_exp = "", "", "", "", ""
        cert_sans: List[str] = []
        cert_matched = False
        http_status = 0
        resp_hdrs: Dict[str, str] = {}

        for idx in range(n_p):
            if self._stop_event.is_set():
                break
            if idx > 0:
                base_d = max(0, int(delay_ms or 0)) / 1000.0
                jit_d = random.uniform(0.05, 0.25) if (random_delay_jitter or gentle_mode) else 0.0
                if base_d + jit_d > 0:
                    time.sleep(base_d + jit_d)
            sock, px = None, None
            t0 = time.perf_counter()
            try:
                sock, px = self._open_tcp_or_fragmented(ip, port, to_s, finalmask_engine=eff_fm)
                t_tcp = (time.perf_counter() - t0) * 1000.0
                if plan["is_plain_http"]:
                    req = f"HEAD / HTTP/1.1\r\nHost: {eff_sni}\r\nConnection: close\r\n\r\n".encode("ascii", errors="ignore")
                    sock.sendall(req)
                    raw = sock.recv(2048)
                    t_tot = (time.perf_counter() - t0) * 1000.0
                    tcp_rtts.append(t_tcp)
                    total_rtts.append(t_tot)
                    if idx == 0 and raw:
                        lines = raw.split(b"\r\n\r\n", 1)[0].decode("latin1", errors="ignore").splitlines()
                        if lines and len(lines[0].split()) >= 2 and lines[0].split()[1].isdigit():
                            http_status = int(lines[0].split()[1])
                        for ln in lines[1:]:
                            if ":" in ln:
                                k, v = ln.split(":", 1)
                                resp_hdrs[k.strip().lower()] = v.strip()
                else:
                    ctx = _get_shared_scan_ssl_context()
                    t1 = time.perf_counter()
                    ss = ctx.wrap_socket(sock, server_hostname=eff_sni)
                    t_tls = (time.perf_counter() - t1) * 1000.0
                    t_tot = (time.perf_counter() - t0) * 1000.0
                    tcp_rtts.append(t_tcp)
                    tls_rtts.append(t_tls)
                    total_rtts.append(t_tot)
                    if idx == 0:
                        tls_ver = str(ss.version() or "")
                        cph = ss.cipher()
                        cipher_name = str(cph[0]) if cph else ""
                        try:
                            cert_d = ss.getpeercert()
                            if cert_d:
                                cert_exp = str(cert_d.get("notAfter") or "")
                                cert_sans = [v for k, v in (cert_d.get("subjectAltName") or ()) if k.lower() == "dns"][:12]
                                for rdn in (cert_d.get("subject") or ()):
                                    for k, v in rdn:
                                        if k == "commonName":
                                            cert_subj = str(v)
                                for rdn in (cert_d.get("issuer") or ()):
                                    for k, v in rdn:
                                        if k in ("organizationName", "commonName"):
                                            cert_issuer = str(v)
                                cert_matched = self._match_sni_cert(eff_sni, cert_d)
                        except Exception:
                            pass
                        try:
                            req = f"HEAD / HTTP/1.1\r\nHost: {eff_sni}\r\nConnection: close\r\n\r\n".encode("ascii", errors="ignore")
                            ss.sendall(req)
                            raw = ss.recv(2048)
                            lines = raw.split(b"\r\n\r\n", 1)[0].decode("latin1", errors="ignore").splitlines()
                            if lines and len(lines[0].split()) >= 2 and lines[0].split()[1].isdigit():
                                http_status = int(lines[0].split()[1])
                            for ln in lines[1:]:
                                if ":" in ln:
                                    k, v = ln.split(":", 1)
                                    resp_hdrs[k.strip().lower()] = v.strip()
                        except Exception:
                            pass
                    try:
                        ss.close()
                    except Exception:
                        pass
            except Exception:
                pass
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
                if px is not None:
                    px.stop()

        if not total_rtts:
            return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_cidr, "stage_passed": 0}

        avg_ms = int(round(sum(total_rtts) / len(total_rtts)))
        tcp_ms = int(round(sum(tcp_rtts) / len(tcp_rtts)))
        tls_ms = int(round(sum(tls_rtts) / len(tls_rtts))) if tls_rtts else 0
        jitter_ms = int(round(sum(abs(total_rtts[i] - total_rtts[i - 1]) for i in range(1, len(total_rtts))) / (len(total_rtts) - 1))) if len(total_rtts) >= 2 else 0
        loss_pct = int(round(((n_p - len(total_rtts)) / n_p) * 100))

        # Apply quality thresholds
        if max_latency_ms > 0 and avg_ms > max_latency_ms:
            return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_cidr, "stage_passed": 1}
        if max_jitter_ms > 0 and jitter_ms > max_jitter_ms:
            return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_cidr, "stage_passed": 1}
        if loss_pct > max(0, min(100, int(max_loss_pct))):
            return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_cidr, "stage_passed": 1}

        dc_hdr, pop = self.subnet_db.classify_from_headers(resp_hdrs)
        dc_final = dc_hdr or dc_cidr
        stage_passed = 1

        # --- STAGE 2: Deep Edge Verification ---
        ws_ok = False
        if plan["require_colo"] and not pop:
            sock2, px2 = None, None
            try:
                sock2, px2 = self._open_tcp_or_fragmented(ip, port, to_s, finalmask_engine=eff_fm)
                ctx2 = _get_shared_scan_ssl_context()
                ss2 = ctx2.wrap_socket(sock2, server_hostname=eff_sni)
                ss2.sendall(f"GET /cdn-cgi/trace HTTP/1.1\r\nHost: {eff_sni}\r\nConnection: close\r\n\r\n".encode("ascii"))
                body = ss2.recv(4096).decode("latin1", errors="ignore")
                ss2.close()
                m_c = re.search(r"colo=([A-Z]{3})", body)
                if m_c:
                    pop = m_c.group(1)
            except Exception:
                pass
            finally:
                if sock2 is not None:
                    try: sock2.close()
                    except Exception: pass
                if px2 is not None:
                    px2.stop()
            if not pop:
                return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_final, "stage_passed": 1}

        if plan["check_cert"] and not cert_matched:
            return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_final, "stage_passed": 1}

        if plan["require_ws"]:
            sock_w, px_w = None, None
            try:
                ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
                sock_w, px_w = self._open_tcp_or_fragmented(ip, port, to_s, finalmask_engine=eff_fm)
                if plan["is_plain_http"]:
                    conn = sock_w
                else:
                    ctx_w = _get_shared_scan_ssl_context()
                    conn = ctx_w.wrap_socket(sock_w, server_hostname=eff_sni)
                ws_req = (
                    f"GET / HTTP/1.1\r\nHost: {eff_sni}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {ws_key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
                ).encode("ascii")
                conn.sendall(ws_req)
                w_raw = conn.recv(1024).decode("latin1", errors="ignore")
                conn.close()
                parts = w_raw.splitlines()[0].split() if w_raw else []
                code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 0
                ws_ok = code in (101, 200, 301, 302, 400, 403, 404, 426)
            except Exception:
                ws_ok = False
            finally:
                if sock_w is not None:
                    try: sock_w.close()
                    except Exception: pass
                if px_w is not None:
                    px_w.stop()
            if not ws_ok:
                return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_final, "stage_passed": 1}
        stage_passed = 2

        # --- STAGE 3: Separate Download & Upload SpeedTest with Custom Sizes ---
        dl_kbps, ul_kbps = 0.0, 0.0
        dl_bytes, ul_bytes = 0, 0
        if enable_download and max_dl_kb > 0:
            dl_target = max(16, min(32768, int(max_dl_kb))) * 1024
            sock_d, px_d = None, None
            try:
                sock_d, px_d = self._open_tcp_or_fragmented(ip, port, 4.0, finalmask_engine=eff_fm)
                if plan["is_plain_http"]:
                    conn_d = sock_d
                else:
                    ctx_d = _get_shared_scan_ssl_context()
                    conn_d = ctx_d.wrap_socket(sock_d, server_hostname=eff_sni)
                if custom_dl_path and custom_dl_path.strip():
                    dl_path = custom_dl_path.strip()
                    if not dl_path.startswith("/"):
                        dl_path = "/" + dl_path
                else:
                    dl_path = f"/__down?bytes={dl_target}" if dc_final in ("CLOUDFLARE", "CLOUDFLARE_IPV6") else "/"
                t_d0 = time.perf_counter()
                conn_d.sendall(f"GET {dl_path} HTTP/1.1\r\nHost: {eff_sni}\r\nConnection: close\r\n\r\n".encode("ascii"))
                got = 0
                while got < dl_target and (time.perf_counter() - t_d0) < 4.5:
                    ch = conn_d.recv(32768)
                    if not ch:
                        break
                    got += len(ch)
                dt = max(0.05, time.perf_counter() - t_d0)
                conn_d.close()
                dl_bytes = got
                dl_kbps = round((got / 1024.0) / dt, 1)
                if got > 1024:
                    stage_passed = 3
            except Exception:
                pass
            finally:
                if sock_d is not None:
                    try: sock_d.close()
                    except Exception: pass
                if px_d is not None:
                    px_d.stop()
            if min_dl_kbps > 0 and dl_kbps < float(min_dl_kbps):
                return {"ok": False, "ip": ip, "port": port, "endpoint": ep_str, "datacenter": dc_final, "stage_passed": 2}

        if plan["enable_upload"] and max_ul_kb > 0:
            ul_target = max(16, min(16384, int(max_ul_kb))) * 1024
            sock_u, px_u = None, None
            try:
                sock_u, px_u = self._open_tcp_or_fragmented(ip, port, 4.5, finalmask_engine=eff_fm)
                ctx_u = _get_shared_scan_ssl_context()
                conn_u = ctx_u.wrap_socket(sock_u, server_hostname=eff_sni)
                hdr_u = f"POST /__up HTTP/1.1\r\nHost: {eff_sni}\r\nContent-Length: {ul_target}\r\nConnection: close\r\n\r\n".encode("ascii")
                t_u0 = time.perf_counter()
                conn_u.sendall(hdr_u)
                rem_b = ul_target
                blk = b"A" * 16384
                while rem_b > 0:
                    part = blk if rem_b >= 16384 else (b"A" * rem_b)
                    conn_u.sendall(part)
                    rem_b -= len(part)
                conn_u.recv(512)
                dt_u = max(0.05, time.perf_counter() - t_u0)
                conn_u.close()
                ul_bytes = ul_target
                ul_kbps = round((ul_target / 1024.0) / dt_u, 1)
                stage_passed = 3
            except Exception:
                pass
            finally:
                if sock_u is not None:
                    try: sock_u.close()
                    except Exception: pass
                if px_u is not None:
                    px_u.stop()

        dc_label = f"{dc_final} ({pop})" if pop else dc_final
        has_spd = bool(enable_download or plan["enable_upload"])
        score = round((dl_kbps * 1.4 + ul_kbps) - (avg_ms / 10.0), 2) if has_spd else round(-avg_ms - (jitter_ms * 0.5), 2)
        return {
            "ok": True,
            "ip": ip,
            "port": port,
            "ip_version": ip_ver,
            "endpoint": ep_str,
            "subnet": subnet,
            "sni": eff_sni,
            "avg_ms": avg_ms,
            "tcp_ms": tcp_ms,
            "tls_ms": tls_ms,
            "jitter_ms": jitter_ms,
            "loss_pct": loss_pct,
            "probes_ok": len(total_rtts),
            "probes_total": n_p,
            "datacenter": dc_final,
            "pop": pop,
            "dc_label": dc_label,
            "tls_ok": not plan["is_plain_http"],
            "tls_version": tls_ver,
            "cipher_suite": cipher_name,
            "cert_matched": cert_matched,
            "cert_subject": cert_subj,
            "cert_issuer": cert_issuer,
            "cert_sans": cert_sans,
            "cert_expiry": cert_exp,
            "http_status": http_status,
            "ws_supported": ws_ok,
            "resp_headers": dict(resp_hdrs),
            "download_kbps": dl_kbps,
            "upload_kbps": ul_kbps,
            "dl_bytes": dl_bytes,
            "ul_bytes": ul_bytes,
            "stage_passed": stage_passed,
            "fragment_used": bool(eff_fm is not None),
            "ignored_guards": plan["ignored_guards"],
            "score": score,
        }

    def scan(
        self,
        raw_text: str = "",
        file_paths: Optional[List[str]] = None,
        datacenter_tag: str = "",
        datacenter_tags: Optional[List[str]] = None,
        ports_spec: str = "443",
        sni_override: str = "",
        workers: int = 16,
        timeout_ms: int = 1500,
        probes_per_ip: int = 2,
        delay_ms: int = 0,
        random_delay_jitter: bool = False,
        gentle_mode: bool = False,
        max_ips: int = 0,
        max_results: int = 0,
        resolve_domains: bool = True,
        ip_version_filter: str = "all",
        require_colo: bool = False,
        check_cert: bool = False,
        require_ws: bool = False,
        stage3_speed: bool = False,
        enable_download: Optional[bool] = None,
        enable_upload: Optional[bool] = None,
        max_dl_kb: int = 256,
        max_ul_kb: int = 64,
        custom_dl_path: str = "",
        max_latency_ms: int = 0,
        max_jitter_ms: int = 0,
        max_loss_pct: int = 100,
        min_dl_kbps: float = 0.0,
        fragment_enabled: bool = False,
        fragment_mode: str = "finalmask",
        finalmask_json: str = "",
        simple_frag_packets: str = "tlshello",
        simple_frag_length: str = "10-30",
        simple_frag_delay: str = "5-15",
        on_row: Optional[Callable[[dict], None]] = None,
        on_progress: Optional[Callable[[int, int], None]] = None,
    ) -> List[dict]:
        self._stop_event.clear()
        self._running = True
        results: List[dict] = []
        try:
            # Build FinalMask / Simple Fragment engine if enabled
            fm_eng = None
            if fragment_enabled or (finalmask_json and finalmask_json.strip() and fragment_mode == "finalmask" and fragment_enabled):
                from alan_dpi.engine.finalmask import FinalMaskFragmentEngine
                raw_fm = str(finalmask_json or "").strip()
                if fragment_mode == "simple" or not raw_fm:
                    raw_fm = json.dumps({
                        "tcp": [{
                            "type": "fragment",
                            "settings": {
                                "packets": str(simple_frag_packets or "tlshello"),
                                "length": str(simple_frag_length or "10-30"),
                                "delay": str(simple_frag_delay or "5-15"),
                                "maxSplit": 64,
                            },
                        }]
                    })
                ok_fm, fm_eng, fm_msg = FinalMaskFragmentEngine.parse_and_validate(raw_fm)
                if ok_fm:
                    self._log(f"[IP-Scanner] Fragment active ({fragment_mode}): {fm_msg}")
                else:
                    self._log(f"[IP-Scanner] Fragment JSON invalid (skipped): {fm_msg}")
                    fm_eng = None

            eff_dl = bool(stage3_speed) if enable_download is None else bool(enable_download)
            eff_ul = bool(stage3_speed and max_ul_kb > 0) if enable_upload is None else bool(enable_upload)

            ports = self.parse_ports(ports_spec)
            targets = self.parse_targets(
                raw_text=raw_text,
                file_paths=file_paths,
                datacenter_tag=datacenter_tag,
                datacenter_tags=datacenter_tags,
                default_ports=ports,
                sni_override=sni_override,
                max_ips=max_ips,
                resolve_domains=resolve_domains,
                ip_version_filter=ip_version_filter,
            )
            total = len(targets)
            if total == 0:
                return []

            eff_workers = max(1, min(5 if gentle_mode else (10 if fm_eng is not None else 48), int(workers or 16)))
            eff_delay = max(240, int(delay_ms or 0)) if gentle_mode else max(0, int(delay_ms or 0))
            res_cap = max(0, int(max_results or 0))
            self._log(
                f"[IP-Scanner] Pro Scan: {total} targets | Ports={ports[:8]} | W={eff_workers} | "
                f"DL={'ON' if eff_dl else 'OFF'}({max_dl_kb}KB) UL={'ON' if eff_ul else 'OFF'}({max_ul_kb}KB) | Frag={'ON' if fm_eng else 'OFF'}"
            )

            done = 0

            def _job(t: Tuple[str, int, str, str]) -> dict:
                if self._stop_event.is_set():
                    return {"ok": False}
                if gentle_mode:
                    time.sleep(random.uniform(0.05, 0.24))
                return self.probe_3stage(
                    ip=t[0], port=t[1], sni=t[2], subnet=t[3],
                    timeout_ms=timeout_ms, probes_per_ip=probes_per_ip,
                    delay_ms=eff_delay, random_delay_jitter=random_delay_jitter, gentle_mode=gentle_mode,
                    require_colo=require_colo, check_cert=check_cert, require_ws=require_ws,
                    enable_download=eff_dl, enable_upload=eff_ul,
                    max_dl_kb=max_dl_kb, max_ul_kb=max_ul_kb, custom_dl_path=custom_dl_path,
                    max_latency_ms=max_latency_ms, max_jitter_ms=max_jitter_ms,
                    max_loss_pct=max_loss_pct, min_dl_kbps=min_dl_kbps,
                    finalmask_engine=fm_eng,
                )

            # Bounded sliding window executor (flat RAM, instant stop, zero thread flood)
            window_lim = max(eff_workers * 3, 24)
            target_iter = iter(targets)
            with concurrent.futures.ThreadPoolExecutor(max_workers=eff_workers) as ex:
                in_flight = set()
                for _ in range(min(window_lim, total)):
                    if self._stop_event.is_set():
                        break
                    try:
                        in_flight.add(ex.submit(_job, next(target_iter)))
                    except StopIteration:
                        break

                while in_flight:
                    done_set, in_flight = concurrent.futures.wait(
                        in_flight, timeout=0.25, return_when=concurrent.futures.FIRST_COMPLETED
                    )
                    if self._stop_event.is_set():
                        for f in in_flight:
                            f.cancel()
                        break
                    for fut in done_set:
                        try:
                            row = fut.result()
                        except Exception:
                            row = None
                        done += 1
                        if isinstance(row, dict) and row.get("ok"):
                            results.append(row)
                            if callable(on_row):
                                try:
                                    on_row(row)
                                except Exception:
                                    pass
                            if res_cap > 0 and len(results) >= res_cap:
                                self._stop_event.set()
                                for f in in_flight:
                                    f.cancel()
                                in_flight.clear()
                                break
                        if callable(on_progress):
                            try:
                                on_progress(done, total)
                            except Exception:
                                pass
                        if not self._stop_event.is_set():
                            try:
                                in_flight.add(ex.submit(_job, next(target_iter)))
                            except StopIteration:
                                pass

            results.sort(key=lambda r: (-r.get("stage_passed", 0), -r.get("score", -9999), r.get("avg_ms", 9999)))
            self._last_results = list(results)
            self._log(f"[IP-Scanner] Finished: {len(results)}/{done} healthy endpoints preserved.")
            return results
        finally:
            self._running = False

    @staticmethod
    def export_results(rows: List[dict], fmt: str = "inline", include_port: bool = True, file_path: str = "") -> str:
        """Exports IP results as inline, comma, or full csv with optional IP:Port formatting."""
        def _fmt_ep(r: dict) -> str:
            ip = str(r.get("ip") or "")
            p = int(r.get("port") or 443)
            if not include_port:
                return ip
            return f"[{ip}]:{p}" if ":" in ip else f"{ip}:{p}"

        if fmt == "comma":
            text = ", ".join(_fmt_ep(r) for r in rows)
        elif fmt == "csv":
            lines = [
                "endpoint,ip,port,ip_version,datacenter,pop,avg_ms,tcp_ms,tls_ms,jitter_ms,loss_pct,"
                "dl_kbps,ul_kbps,stage,tls_version,cipher,cert_subject,http_status,ws_supported,fragment_used"
            ]
            for r in rows:
                subj = str(r.get("cert_subject") or "").replace(",", " ")
                lines.append(
                    f"{_fmt_ep(r)},{r.get('ip','')},{r.get('port','')},{r.get('ip_version','')},"
                    f"{r.get('datacenter','')},{r.get('pop','')},{r.get('avg_ms','')},{r.get('tcp_ms','')},"
                    f"{r.get('tls_ms','')},{r.get('jitter_ms','')},{r.get('loss_pct','')},"
                    f"{r.get('download_kbps',0)},{r.get('upload_kbps',0)},S{r.get('stage_passed',1)},"
                    f"{r.get('tls_version','')},{r.get('cipher_suite','')},{subj},"
                    f"{r.get('http_status',0)},{r.get('ws_supported',False)},{r.get('fragment_used',False)}"
                )
            text = "\n".join(lines) + "\n"
        else:
            text = "\n".join(_fmt_ep(r) for r in rows) + ("\n" if rows else "")

        if file_path:
            os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)
            with open(file_path, "w", encoding="utf-8") as fh:
                fh.write(text)
        return text

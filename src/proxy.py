# -*- coding: utf-8 -*-
"""
Local bypass proxy for YouTube and Discord on ISPs with SNI-based DPI
(Beeline, Russia).

How it works:
  * HTTPS to YouTube/Google-video domains is intercepted with a locally
    trusted CA and re-encrypted upstream using an UPPERCASE SNI, which the
    DPI filter fails to match.
  * HTTPS/WSS to Discord domains is intercepted and re-encrypted upstream
    WITHOUT SNI at all; Cloudflare routes by the Host/:authority header.
  * Extra domains from config.json are probed automatically: plain, uppercase
    SNI, or no-SNI + Host; the working method is remembered.
  * Video servers (*.googlevideo.com) and channel avatars (yt3.ggpht.com) are
    passed end-to-end through a local Cloudflare WARP SOCKS5 proxy (usque
    socks, see warp-socks.ps1). Beeline blocks some GGC cache IPs at the
    network level, so the SNI trick alone cannot deliver video there.
  * Everything else is passed through as an opaque CONNECT tunnel.
  * Default run mode is a small watchdog that restarts the proxy on crash and
    disables the Windows system proxy if it keeps crashing, so browsers do not
    lose the whole internet.
"""
import datetime
import hashlib
import json
import os
import random
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import traceback
import urllib.request

__version__ = "1.4.0"
REPO_URL = "https://github.com/Adamanty1712/yt-discord-sni-bypass"
UPDATE_URL = "https://api.github.com/repos/Adamanty1712/yt-discord-sni-bypass/releases/latest"

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
CA_KEY_PATH = os.path.join(BASE, "ca.key")
CA_CERT_PATH = os.path.join(BASE, "ca.crt")
CERTS_DIR = os.path.join(BASE, "certs")
LOG_PATH = os.path.join(BASE, "proxy.log")
CA_THUMBPRINT_PATH = os.path.join(BASE, "ca.thumbprint")
CONFIG_PATH = os.path.join(BASE, "config.json")
AUTOPROBE_PATH = os.path.join(BASE, "autoprobe.json")
UPDATE_STATE_PATH = os.path.join(BASE, "update_state.json")
REPORT_PATH = os.path.join(BASE, "report.txt")

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

DEFAULT_CONFIG = {
    "port": 8899,
    "custom_domains": [],
    "discord_mode": "auto",
    "youtube_mode": "auto",
    "warp_socks": "127.0.0.1:1081",
    "warp_hosts": ["googlevideo.com", "yt3.ggpht.com"],
}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update(data)
        else:
            try:
                with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
    except Exception:
        pass
    return cfg


CONFIG = load_config()
LISTEN_HOST = os.environ.get("YT_PROXY_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("YT_PROXY_PORT") or CONFIG.get("port", 8899))
CUSTOM_SUFFIXES = tuple(
    str(x).strip().lower().lstrip("*").lstrip(".")
    for x in CONFIG.get("custom_domains", []) if str(x).strip()
)
# Hosts that go through the local WARP SOCKS5 proxy (usque socks) instead of
# the SNI trick. Empty warp_socks disables this route.
WARP_SOCKS = str(CONFIG.get("warp_socks", "127.0.0.1:1081") or "").strip()
WARP_SUFFIXES = tuple(
    str(x).strip().lower().lstrip("*").lstrip(".")
    for x in (CONFIG.get("warp_hosts", ["googlevideo.com", "yt3.ggpht.com"]) or []) if str(x).strip()
)

RELAY_BUF = 1 << 20
SOCK_BUF = 4 << 20

YT_SUFFIXES = (
    "youtube.com",
    "youtu.be",
    "googlevideo.com",
    "ytimg.com",
    "ggpht.com",
    "youtube-nocookie.com",
    "youtubekids.com",
    "youtube.googleapis.com",
    "youtubei.googleapis.com",
    "youtubeembeddedplayer.googleapis.com",
    "youtube-ui.l.google.com",
    "wide-youtube.l.google.com",
    "yt3.googleusercontent.com",
    "yt4.googleusercontent.com",
    "yt-video-upload.l.google.com",
)

DC_SUFFIXES = (
    "discord.com",
    "discord.gg",
    "discordapp.com",
    "discordapp.net",
    "discord.media",
    "discordcdn.com",
    "discord.dev",
    "discord.co",
    "discord.new",
    "discord.gift",
    "discord.gifts",
    "discord.store",
    "discord.status",
    "discord.design",
    "discord.games",
    "discord-activities.com",
    "discordactivities.com",
    "discordmerch.com",
    "discordpartygames.com",
    "discordsays.com",
    "discordsez.com",
    "discordstatus.com",
)

_log_lock = threading.Lock()


def _rotate_log():
    try:
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 5 * 1024 * 1024:
            old = LOG_PATH + ".1"
            try:
                os.remove(old)
            except Exception:
                pass
            os.replace(LOG_PATH, old)
    except Exception:
        pass


def log(msg):
    try:
        with _log_lock:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def _crypto():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    return x509, hashes, serialization, ec, rsa, ExtendedKeyUsageOID, NameOID


def ensure_ca():
    if os.path.exists(CA_KEY_PATH) and os.path.exists(CA_CERT_PATH):
        return
    x509, hashes, serialization, ec, rsa, EKU, NameOID = _crypto()
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, "YT-Discord Local Proxy CA"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Local bypass proxy"),
    ])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False, content_commitment=False,
                key_encipherment=False, data_encipherment=False,
                key_agreement=False, key_cert_sign=True, crl_sign=True,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    with open(CA_KEY_PATH, "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ))
    with open(CA_CERT_PATH, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    try:
        os.chmod(CA_KEY_PATH, 0o600)
    except Exception:
        pass
    fp = hashlib.sha1(cert.public_bytes(serialization.Encoding.DER)).hexdigest().upper()
    with open(CA_THUMBPRINT_PATH, "w") as f:
        f.write(fp)
    log("CA created thumbprint=" + fp)


def _load_ca():
    x509, hashes, serialization, ec, rsa, EKU, NameOID = _crypto()
    with open(CA_KEY_PATH, "rb") as f:
        ca_key = serialization.load_pem_private_key(f.read(), password=None)
    with open(CA_CERT_PATH, "rb") as f:
        ca_cert = x509.load_pem_x509_certificate(f.read())
    return ca_key, ca_cert


def _sanitize_filename(host):
    return "".join(c if (c.isalnum() or c in ".-_") else "_" for c in host.lower())


def _leaf_valid(cert_path):
    try:
        x509, hashes, serialization, ec, rsa, EKU, NameOID = _crypto()
        with open(cert_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        now = datetime.datetime.now(datetime.timezone.utc)
        return cert.not_valid_after_utc - now > datetime.timedelta(days=7)
    except Exception:
        return False


def ensure_leaf(host):
    os.makedirs(CERTS_DIR, exist_ok=True)
    safe = _sanitize_filename(host)
    cert_path = os.path.join(CERTS_DIR, safe + ".crt")
    key_path = os.path.join(CERTS_DIR, safe + ".key")
    if os.path.exists(cert_path) and os.path.exists(key_path) and _leaf_valid(cert_path):
        return cert_path, key_path
    x509, hashes, serialization, ec, rsa, EKU, NameOID = _crypto()
    ca_key, ca_cert = _load_ca()
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=90))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([EKU.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ))
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


_ctx_lock = threading.Lock()
_server_ctx_cache = {}


def get_server_ctx(host, alpn_list):
    key = (host.lower(), tuple(alpn_list))
    with _ctx_lock:
        ctx = _server_ctx_cache.get(key)
        if ctx is not None:
            return ctx
        cert_path, key_path = ensure_leaf(host.lower())
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert_path, key_path)
        try:
            ctx.set_alpn_protocols(list(alpn_list))
        except Exception:
            pass
        _server_ctx_cache[key] = ctx
        return ctx


def matches(host, suffixes):
    h = host.lower().rstrip(".")
    return any(h == s or h.endswith("." + s) for s in suffixes)


def clean_host(host):
    host = host.strip().strip("[]")
    if any(ord(c) > 127 for c in host):
        try:
            host = host.encode("idna").decode("ascii")
        except Exception:
            pass
    return host.lower().rstrip(".")


# Known Google edge IPs whose path allows uppercase SNI for googlevideo.
GOOD_GV_IPS = ["172.217.131.135", "209.85.165.200"]

_dns_cache = {}
_dns_lock = threading.Lock()
_dns_inflight = {}


def _dns_udp_a(host, server, timeout=1.5):
    tid = random.randint(0, 65535)
    q = struct.pack(">HHHHHH", tid, 0x0100, 1, 0, 0, 0)
    for part in host.rstrip(".").split("."):
        b = part.encode("ascii")
        q += bytes([len(b)]) + b
    q += b"\x00" + struct.pack(">HH", 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(q, (server, 53))
        data, _ = s.recvfrom(2048)
    finally:
        s.close()
    if len(data) < 12 or data[:2] != q[:2]:
        return []
    ancount = struct.unpack(">H", data[6:8])[0]
    idx = 12
    while idx < len(data) and data[idx] != 0:
        idx += 1 + data[idx]
    idx += 5
    ips = []
    for _ in range(ancount):
        if idx >= len(data):
            break
        if data[idx] & 0xC0 == 0xC0:
            idx += 2
        else:
            while idx < len(data) and data[idx] != 0:
                idx += 1 + data[idx]
            idx += 1
        if idx + 10 > len(data):
            break
        rtype, rclass, ttl, rdlen = struct.unpack(">HHIH", data[idx:idx + 10])
        idx += 10
        if rtype == 1 and rdlen == 4 and idx + 4 <= len(data):
            ips.append(socket.inet_ntoa(data[idx:idx + 4]))
        idx += rdlen
    return ips


def _do_resolve(host):
    last = None
    for attempt in range(4):
        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
            ips = []
            for fam, stype, proto, canon, sa in infos:
                if sa[0] not in ips:
                    ips.append(sa[0])
            ips = sorted(ips, key=lambda x: ":" in x)
            if ips:
                return ips
        except Exception as e:
            last = e
        time.sleep(0.1 * (attempt + 1))
    for srv in ("192.168.1.1",):
        try:
            ips = _dns_udp_a(host, srv)
            if ips:
                return sorted(set(ips))
        except Exception as e:
            last = e
    raise last if last is not None else OSError("dns failed for " + host)


def resolve_ips(host):
    while True:
        owner = False
        with _dns_lock:
            ent = _dns_cache.get(host)
            if ent and ent[0] > time.time():
                return list(ent[1])
            ev = _dns_inflight.get(host)
            if ev is None:
                ev = threading.Event()
                _dns_inflight[host] = ev
                owner = True
        if owner:
            try:
                ips = _do_resolve(host)
                with _dns_lock:
                    _dns_cache[host] = (time.time() + 300, ips)
                return list(ips)
            finally:
                with _dns_lock:
                    _dns_inflight.pop(host, None)
                    ev.set()
        else:
            ev.wait(8)


def tls_connect(ip, sni, check_hostname, alpn, timeout=6):
    ctx = ssl.create_default_context()
    ctx.check_hostname = check_hostname
    ctx.verify_mode = ssl.CERT_REQUIRED
    if alpn:
        ctx.set_alpn_protocols([alpn])
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw.settimeout(timeout)
    try:
        _tune_socket(raw)
        raw.connect((ip, 443))
        ss = ctx.wrap_socket(raw, server_hostname=sni)
    except Exception:
        try:
            raw.close()
        except Exception:
            pass
        raise
    ss.settimeout(None)
    return ss


# ---------------- custom domains: auto probe ----------------
_custom_lock = threading.Lock()
_custom_inflight = {}
_autoprobe_cache = None
AUTOPROBE_TTL = 6 * 3600


def _load_autoprobe():
    global _autoprobe_cache
    if _autoprobe_cache is None:
        try:
            with open(AUTOPROBE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            _autoprobe_cache = data if isinstance(data, dict) else {}
        except Exception:
            _autoprobe_cache = {}
    return _autoprobe_cache


def _save_autoprobe():
    try:
        with _custom_lock:
            with open(AUTOPROBE_PATH, "w", encoding="utf-8") as f:
                json.dump(_autoprobe_cache or {}, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _probe_one(host, method, timeout=4.0, max_ips=3):
    try:
        ips = resolve_ips(host)[:max_ips]
    except Exception:
        return False
    for ip in ips:
        try:
            if method == "plain":
                ctx = ssl.create_default_context()
                raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                raw.settimeout(timeout)
                raw.connect((ip, 443))
                ss = ctx.wrap_socket(raw, server_hostname=host)
                ss.close()
                return True
            if method == "upper":
                ss = tls_connect(ip, host.upper(), True, "http/1.1", timeout=timeout)
                ss.close()
                return True
            if method == "nosni":
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_REQUIRED
                raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                raw.settimeout(timeout)
                raw.connect((ip, 443))
                ss = ctx.wrap_socket(raw, server_hostname=None)
                ss.sendall((
                    "HEAD / HTTP/1.1\r\nHost: %s\r\nUser-Agent: ytproxy-probe\r\nConnection: close\r\n\r\n" % host
                ).encode())
                data = ss.recv(300)
                ss.close()
                parts = data.split(b"\r\n", 1)[0].decode("latin1", "replace").split()
                if len(parts) >= 2 and parts[0].startswith("HTTP/"):
                    code = int(parts[1])
                    if code not in (400, 421):
                        return True
        except Exception:
            continue
    return False


def _probe_host(host):
    from concurrent.futures import ThreadPoolExecutor
    res = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {m: ex.submit(_probe_one, host, m) for m in ("plain", "upper", "nosni")}
        for m, f in futs.items():
            try:
                res[m] = bool(f.result())
            except Exception:
                res[m] = False
    if res.get("plain"):
        mode = "plain"
    elif res.get("upper"):
        mode = "upper"
    elif res.get("nosni"):
        mode = "nosni"
    else:
        mode = "plain"
    log("autoprobe %s: plain=%s upper=%s nosni=%s -> %s" % (host, res.get("plain"), res.get("upper"), res.get("nosni"), mode))
    cache = _load_autoprobe()
    cache[host] = {"mode": mode, "ts": time.time()}
    _save_autoprobe()
    return mode


def _custom_mode(host):
    if not CUSTOM_SUFFIXES or not matches(host, CUSTOM_SUFFIXES):
        return None
    cache = _load_autoprobe()
    ent = cache.get(host)
    if ent and time.time() - float(ent.get("ts", 0)) < AUTOPROBE_TTL:
        mode = ent.get("mode")
    else:
        owner = False
        with _custom_lock:
            ev = _custom_inflight.get(host)
            if ev is None:
                ev = threading.Event()
                _custom_inflight[host] = ev
                owner = True
        if owner:
            try:
                mode = _probe_host(host)
            except Exception:
                mode = "plain"
            finally:
                with _custom_lock:
                    _custom_inflight.pop(host, None)
                    ev.set()
        else:
            ev.wait(20)
            ent = _load_autoprobe().get(host)
            mode = ent.get("mode") if ent else "plain"
    if mode == "upper":
        return "upper"
    if mode == "nosni":
        return "nosni"
    return None


def _auto_service(key, compute, default):
    cache = _load_autoprobe()
    ent = cache.get(key)
    if isinstance(ent, dict) and ent.get("mode") and time.time() - float(ent.get("ts", 0)) < AUTOPROBE_TTL:
        return ent.get("mode")
    owner = False
    with _custom_lock:
        ev = _custom_inflight.get(key)
        if ev is None:
            ev = threading.Event()
            _custom_inflight[key] = ev
            owner = True
    if owner:
        try:
            mode = compute()
        except Exception as e:
            log("auto %s probe err: %r" % (key, e))
            mode = default
        finally:
            cache = _load_autoprobe()
            cache[key] = {"mode": mode, "ts": time.time()}
            _save_autoprobe()
            with _custom_lock:
                _custom_inflight.pop(key, None)
            ev.set()
        return mode
    ev.wait(20)
    ent = _load_autoprobe().get(key)
    if isinstance(ent, dict) and ent.get("mode"):
        return ent.get("mode")
    return default


def _probe_discord_auto():
    from concurrent.futures import ThreadPoolExecutor
    res = {}
    with ThreadPoolExecutor(max_workers=3) as ex:
        futs = {m: ex.submit(_probe_one, "discord.com", m, 2.0, 1) for m in ("plain", "upper", "nosni")}
        for m, f in futs.items():
            try:
                res[m] = bool(f.result())
            except Exception:
                res[m] = False
    if res.get("plain"):
        mode = "plain"
    elif res.get("upper"):
        mode = "upper"
    elif res.get("nosni"):
        mode = "nosni"
    else:
        mode = "nosni"
    log("auto discord probe: plain=%s upper=%s nosni=%s -> %s" % (res.get("plain"), res.get("upper"), res.get("nosni"), mode))
    return mode


def _probe_youtube_auto():
    ok = False
    try:
        ok = bool(_probe_one("www.youtube.com", "plain", 2.0, 1))
    except Exception:
        ok = False
    mode = "plain" if ok else "upper"
    log("auto youtube plain probe: %s -> %s" % (ok, mode))
    return mode


def _prewarm_auto_modes():
    if youtube_mode() == "auto":
        try:
            youtube_effective_mode()
        except Exception:
            pass
    if discord_mode() == "auto":
        try:
            discord_effective_mode()
        except Exception:
            pass


def youtube_mode():
    v = str(CONFIG.get("youtube_mode", "auto")).strip().lower()
    if v in ("upper", "plain"):
        return v
    return "auto"


def youtube_effective_mode():
    m = youtube_mode()
    if m != "auto":
        return m
    return _auto_service("__auto_youtube__", _probe_youtube_auto, "upper")


def discord_mode():
    v = str(CONFIG.get("discord_mode", "auto")).strip().lower()
    if v in ("plain", "tunnel", "off", "none"):
        return "plain"
    if v == "upper":
        return "upper"
    if v == "nosni":
        return "nosni"
    return "auto"


def discord_effective_mode():
    m = discord_mode()
    if m != "auto":
        return m
    return _auto_service("__auto_discord__", _probe_discord_auto, "nosni")


def mode_for(host):
    if matches(host, YT_SUFFIXES):
        if youtube_effective_mode() == "plain":
            return None
        return "yt"
    if matches(host, DC_SUFFIXES):
        m = discord_effective_mode()
        if m == "plain":
            return None
        if m == "upper":
            return "upper"
        return "dc"
    return _custom_mode(host)


def connect_upstream(host, mode, alpn):
    errors = []
    is_gv = mode == "yt" and (host == "googlevideo.com" or host.endswith(".googlevideo.com"))
    if is_gv:
        try:
            dns_ips = resolve_ips(host)
        except Exception as e:
            dns_ips = []
            errors.append(e)
        for ip in dns_ips:
            try:
                return tls_connect(ip, "www.google.com", False, "http/1.1")
            except Exception as e:
                errors.append(e)
        for ip in GOOD_GV_IPS:
            try:
                return tls_connect(ip, host.upper(), True, "http/1.1")
            except Exception as e:
                errors.append(e)
    else:
        for ip in resolve_ips(host):
            try:
                if mode in ("yt", "upper"):
                    return tls_connect(ip, host.upper(), True, alpn)
                return tls_connect(ip, None, False, alpn)
            except Exception as e:
                errors.append(e)
    last = errors[-1] if errors else OSError("no addresses for " + host)
    raise last


def read_http_head(sock, limit=65536):
    buf = b""
    while b"\r\n\r\n" not in buf:
        if len(buf) > limit:
            return None
        try:
            chunk = sock.recv(4096, socket.MSG_PEEK)
        except Exception:
            return None
        if not chunk:
            return None
        idx = chunk.find(b"\r\n\r\n")
        if idx >= 0:
            need = idx + 4
            while len(buf) < need:
                part = sock.recv(need - len(buf))
                if not part:
                    return None
                buf += part
            return buf
        try:
            part = sock.recv(len(chunk))
        except Exception:
            return None
        if not part:
            return None
        buf += part
    return buf


def _tune_socket(s):
    for opt, val in ((socket.SO_RCVBUF, SOCK_BUF), (socket.SO_SNDBUF, SOCK_BUF)):
        try:
            s.setsockopt(socket.SOL_SOCKET, opt, val)
        except Exception:
            pass
    try:
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except Exception:
        pass


def relay(a, b):
    def one(src, dst):
        try:
            while True:
                data = src.recv(RELAY_BUF)
                if not data:
                    break
                dst.sendall(data)
        except Exception:
            pass
        try:
            dst.shutdown(socket.SHUT_WR)
        except Exception:
            pass

    t = threading.Thread(target=one, args=(a, b), daemon=True)
    t.start()
    one(b, a)
    t.join(timeout=180)
    for s in (a, b):
        try:
            s.close()
        except Exception:
            pass


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            raise OSError("socks5 closed")
        buf += part
    return buf


def parse_warp_socks():
    spec = WARP_SOCKS
    if not spec:
        return None
    h, _, p = spec.rpartition(":")
    if not h:
        h, p = "127.0.0.1", spec
    try:
        return h.strip("[]"), int(p)
    except Exception:
        return None


def socks5_connect(proxy, host, port, timeout=6):
    """Open a SOCKS5 CONNECT tunnel to host:port; domain names are resolved by the proxy."""
    ph, pp = proxy
    s = socket.create_connection((ph, pp), timeout=timeout)
    s.settimeout(timeout)
    try:
        s.sendall(b"\x05\x01\x00")
        if _recv_exact(s, 2) != b"\x05\x00":
            raise OSError("socks5 greeting rejected")
        try:
            hb = host.encode("idna") if any(ord(c) > 127 for c in host) else host.encode("ascii")
        except Exception:
            hb = host.encode("ascii", "ignore")
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb + struct.pack(">H", port))
        hdr = _recv_exact(s, 4)
        if hdr[0] != 5 or hdr[1] != 0:
            raise OSError("socks5 connect failed (code %d)" % hdr[1])
        if hdr[3] == 1:
            _recv_exact(s, 4)
        elif hdr[3] == 4:
            _recv_exact(s, 16)
        elif hdr[3] == 3:
            _recv_exact(s, _recv_exact(s, 1)[0])
        else:
            raise OSError("socks5 bad address type")
        _recv_exact(s, 2)
        return s
    except Exception:
        try:
            s.close()
        except Exception:
            pass
        raise


def warp_route(host):
    return bool(WARP_SUFFIXES) and parse_warp_socks() is not None and matches(host, WARP_SUFFIXES)


def try_warp_tunnel(conn, host, port):
    """Relay the raw TLS stream to host:port through the local WARP SOCKS5 proxy."""
    proxy = parse_warp_socks()
    if proxy is None:
        return False
    try:
        up = socks5_connect(proxy, host, port)
    except Exception as e:
        log("warp socks fail %s:%s %r" % (host, port, e))
        return False
    try:
        conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    except Exception:
        try:
            up.close()
        except Exception:
            pass
        return True
    _tune_socket(conn)
    up.settimeout(None)
    conn.settimeout(None)
    relay(conn, up)
    return True


def do_connect(conn, host, port):
    host = clean_host(host)
    mode = mode_for(host) if port == 443 else None
    if mode == "yt" and warp_route(host):
        if try_warp_tunnel(conn, host, port):
            return
    if mode:
        client_tls = None
        upstream = None
        try:
            _tune_socket(conn)
            conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            conn.settimeout(15)
            is_gv = mode == "yt" and (host == "googlevideo.com" or host.endswith(".googlevideo.com"))
            alpn_list = ["http/1.1"] if is_gv else ["h2", "http/1.1"]
            sctx = get_server_ctx(host, alpn_list)
            client_tls = sctx.wrap_socket(conn, server_side=True)
            client_alpn = None
            try:
                client_alpn = client_tls.selected_alpn_protocol()
            except Exception:
                pass
            want_alpn = "h2" if client_alpn == "h2" else "http/1.1"
            upstream = connect_upstream(host, mode, want_alpn)
            up_alpn = None
            try:
                up_alpn = upstream.selected_alpn_protocol()
            except Exception:
                pass
            if (up_alpn or "http/1.1") != want_alpn:
                log("alpn mismatch %s: client=%s upstream=%s" % (host, want_alpn, up_alpn))
                try:
                    client_tls.close()
                except Exception:
                    pass
                try:
                    upstream.close()
                except Exception:
                    pass
                return
        except Exception as e:
            log("setup fail %s (%s): %r" % (host, mode, e))
            for s in (client_tls, upstream, conn):
                try:
                    if s is not None:
                        s.close()
                except Exception:
                    pass
            return
        try:
            _tune_socket(client_tls)
            _tune_socket(upstream)
            client_tls.settimeout(None)
            upstream.settimeout(None)
            relay(client_tls, upstream)
        except Exception as e:
            log("relay err %s: %r" % (host, e))
            try:
                client_tls.close()
            except Exception:
                pass
            try:
                upstream.close()
            except Exception:
                pass
        return
    # opaque tunnel
    try:
        raw = socket.create_connection((host, port), timeout=8)
    except Exception as e:
        log("tunnel connect fail %s:%s %r" % (host, port, e))
        try:
            conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        except Exception:
            pass
        return
    try:
        conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
    except Exception:
        try:
            raw.close()
        except Exception:
            pass
        return
    _tune_socket(conn)
    _tune_socket(raw)
    conn.settimeout(None)
    raw.settimeout(None)
    relay(conn, raw)


def do_plain_http(conn, head):
    """Minimal handler for absolute-form plain HTTP requests."""
    try:
        text = head.decode("latin1")
        lines = text.split("\r\n")
        method, target, ver = lines[0].split(" ", 2)
        if not target.lower().startswith("http://"):
            conn.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            return
        rest = target[7:]
        hostport, _, path = rest.partition("/")
        path = "/" + path
        host, _, port = hostport.partition(":")
        port = int(port) if port else 80
        out_headers = []
        for ln in lines[1:]:
            if not ln:
                continue
            low = ln.lower()
            if low.startswith("proxy-connection:") or low.startswith("proxy-authorization:"):
                continue
            out_headers.append(ln)
        new_head = "%s %s %s\r\n%s\r\n\r\n" % (method, path, ver, "\r\n".join(out_headers))
        raw = socket.create_connection((host, port), timeout=8)
        try:
            raw.sendall(new_head.encode("latin1"))
            raw.settimeout(None)
            conn.settimeout(None)
            relay(conn, raw)
        except Exception:
            try:
                raw.close()
            except Exception:
                pass
    except Exception as e:
        log("plain http err: %r" % e)
        try:
            conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        except Exception:
            pass


def handle_client(conn, addr):
    try:
        conn.settimeout(30)
        head = read_http_head(conn)
        if not head:
            return
        first = head.split(b"\r\n", 1)[0].decode("latin1", "replace")
        parts = first.split(" ")
        if len(parts) < 2:
            return
        method, target = parts[0], parts[1]
        if method.upper() == "CONNECT":
            host, _, port = target.rpartition(":")
            if not host:
                host, port = target, "443"
            try:
                port = int(port)
            except Exception:
                port = 443
            do_connect(conn, host, port)
        else:
            do_plain_http(conn, head)
    except Exception as e:
        log("handle err: %r %s" % (e, traceback.format_exc(limit=2)))
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ---------------- updates ----------------
def _parse_ver(v):
    out = []
    for p in str(v).lstrip("v").split("."):
        num = "".join(ch for ch in p if ch.isdigit())
        out.append(int(num) if num else 0)
    return tuple(out)


def _read_update_state():
    try:
        with open(UPDATE_STATE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def check_update(force=False):
    state = _read_update_state()
    now = time.time()
    if not force and state.get("checked", 0) and now - float(state.get("checked", 0)) < 86400:
        return state
    try:
        req = urllib.request.Request(UPDATE_URL, headers={
            "User-Agent": "ytproxy/" + __version__,
            "Accept": "application/vnd.github+json",
        })
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
        latest = str(data.get("tag_name") or "").lstrip("v")
        if latest:
            state = {
                "checked": now,
                "latest": latest,
                "url": data.get("html_url") or REPO_URL + "/releases/latest",
                "newer": _parse_ver(latest) > _parse_ver(__version__),
            }
            try:
                with open(UPDATE_STATE_PATH, "w", encoding="utf-8") as f:
                    json.dump(state, f, ensure_ascii=False)
            except Exception:
                pass
            if state["newer"]:
                log("update available: %s (current %s)" % (latest, __version__))
            return state
    except Exception as e:
        log("update check failed: %r" % (e,))
    return state


def _update_thread():
    try:
        check_update(False)
    except Exception:
        pass


def run_server():
    ensure_ca()
    _rotate_log()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((LISTEN_HOST, LISTEN_PORT))
    srv.listen(512)
    log("listening on %s:%d (version %s, discord_mode=%s, youtube_mode=%s)" % (LISTEN_HOST, LISTEN_PORT, __version__, discord_mode(), youtube_mode()))
    threading.Thread(target=_update_thread, daemon=True).start()
    threading.Thread(target=_prewarm_auto_modes, daemon=True).start()
    while True:
        try:
            conn, addr = srv.accept()
        except Exception as e:
            log("accept err: %r" % e)
            time.sleep(0.1)
            continue
        try:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except Exception:
            pass
        t = threading.Thread(target=handle_client, args=(conn, addr), daemon=True)
        t.start()


# ---------------- selftest ----------------
def port_open(timeout=1.5):
    try:
        s = socket.create_connection((LISTEN_HOST, LISTEN_PORT), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def _reg_get(name):
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        val, typ = winreg.QueryValueEx(key, name)
        winreg.CloseKey(key)
        return val
    except Exception:
        return None


def _refresh_wininet():
    try:
        import ctypes
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, 39, 0, 0)
        wininet.InternetSetOptionW(0, 37, 0, 0)
    except Exception:
        pass


def disable_system_proxy():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Internet Settings", 0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
        winreg.CloseKey(key)
        _refresh_wininet()
        log("system proxy disabled by watchdog")
    except Exception as e:
        log("disable proxy err: %r" % (e,))


def proxy_https_status(host, path="/", timeout=12, use_ca=True):
    t0 = time.time()
    raw = socket.create_connection((LISTEN_HOST, LISTEN_PORT), timeout=timeout)
    raw.settimeout(timeout)
    raw.sendall(("CONNECT %s:443 HTTP/1.1\r\nHost: %s:443\r\n\r\n" % (host, host)).encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = raw.recv(4096)
        if not chunk:
            raise OSError("proxy closed connection")
        buf += chunk
    head = buf.split(b"\r\n\r\n", 1)[0]
    if b" 200" not in head.split(b"\r\n", 1)[0]:
        raise OSError("proxy CONNECT failed: " + head.split(b"\r\n", 1)[0].decode("latin1", "replace"))
    ctx = ssl.create_default_context(cafile=CA_CERT_PATH) if use_ca else ssl.create_default_context()
    ss = ctx.wrap_socket(raw, server_hostname=host)
    ss.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUser-Agent: ytproxy-selftest/%s\r\nConnection: close\r\n\r\n" % (path, host, __version__)).encode())
    data = b""
    while len(data) < 4096:
        try:
            chunk = ss.recv(4096)
        except Exception:
            break
        if not chunk:
            break
        data += chunk
    line = data.split(b"\r\n", 1)[0].decode("latin1", "replace")
    parts = line.split()
    status = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    ss.close()
    return status, time.time() - t0


def _voice_check():
    ps = ("$t = Get-ScheduledTask -TaskName 'YTDiscordVoiceTunnel' -ErrorAction SilentlyContinue; "
          "$r = Get-NetRoute -DestinationPrefix '104.29.128.0/18' -ErrorAction SilentlyContinue; "
          "if ($t -and $r) { 'VOICE_OK' } else { 'VOICE_MISSING' }")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, timeout=25, creationflags=CREATE_NO_WINDOW)
        return b"VOICE_OK" in r.stdout
    except Exception:
        return False


def run_selftest():
    lines = ["yt-discord-sni-bypass %s — проверка" % __version__, ""]
    core_ok = True

    def add(ok, name, detail=""):
        lines.append(("[OK] " if ok else "[FAIL] ") + name + (" — " + detail if detail else ""))

    ca_ok = os.path.exists(CA_CERT_PATH) and os.path.exists(CA_THUMBPRINT_PATH)
    add(ca_ok, "Локальный сертификат создан")
    trusted = False
    if ca_ok:
        try:
            thumb = open(CA_THUMBPRINT_PATH, "r").read().strip().upper()
            for der, enc, trust in ssl.enum_certificates("ROOT"):
                if hashlib.sha1(der).hexdigest().upper() == thumb:
                    trusted = True
                    break
        except Exception:
            trusted = False
    add(trusted, "Сертификат в доверенных (текущий пользователь)")
    core_ok = core_ok and trusted
    pe = _reg_get("ProxyEnable")
    ps = _reg_get("ProxyServer")
    proxy_set = (pe == 1 and isinstance(ps, str) and str(LISTEN_PORT) in ps)
    add(proxy_set, "Системный прокси включён", "ProxyEnable=%r ProxyServer=%r" % (pe, ps))
    core_ok = core_ok and proxy_set
    listening = port_open()
    add(listening, "Прокси слушает порт %d" % LISTEN_PORT)
    warp_proxy = parse_warp_socks()
    if warp_proxy:
        warp_ok = False
        try:
            ws = socket.create_connection(warp_proxy, timeout=1.5)
            ws.close()
            warp_ok = True
        except Exception:
            warp_ok = False
        add(warp_ok, "WARP SOCKS для видео YouTube", "%s:%d %s" % (warp_proxy[0], warp_proxy[1], "слушает" if warp_ok else "не отвечает, проверь warp-socks.ps1"))
        core_ok = core_ok and warp_ok
    if listening:
        yt_ca = youtube_effective_mode() != "plain"
        dc_ca = discord_effective_mode() != "plain"
        checks = [
            ("www.youtube.com", "/", (200,), "YouTube", yt_ca),
            ("i.ytimg.com", "/vi/aqz-KE-bpKQ/hqdefault.jpg", (200,), "Картинки YouTube", yt_ca),
            ("discord.com", "/", (200,), "Discord", dc_ca),
            ("gateway.discord.gg", "/", tuple(range(200, 600)), "Discord Gateway", dc_ca),
        ]
        if warp_route("redirector.googlevideo.com"):
            checks.append(("redirector.googlevideo.com", "/generate_204", (204,), "Видео YouTube (googlevideo через WARP)", False))
        for host, path, ok_codes, label, use_ca in checks:
            try:
                st, dt = proxy_https_status(host, path, use_ca=use_ca)
                ok = st in ok_codes
                add(ok, label, "HTTP %d, %.2f с" % (st, dt))
                core_ok = core_ok and ok
            except Exception as e:
                add(False, label, repr(e))
                core_ok = False
    else:
        add(False, "Проверка YouTube и Discord", "прокси не отвечает, запусти install.bat")
        core_ok = False
    voice = _voice_check()
    add(voice, "Голос Discord (туннель WARP)", "работает" if voice else "не настроен, запусти setup-voice.bat")
    st = _read_update_state()
    if st.get("newer"):
        lines.append("[INFO] Доступно обновление %s: %s" % (st.get("latest"), st.get("url", REPO_URL)))
    yt_eff = youtube_effective_mode()
    dc_eff = discord_effective_mode()
    yt_labels = {"plain": "обычный туннель", "upper": "перехват, SNI в верхнем регистре"}
    dc_labels = {"plain": "обычный туннель", "upper": "перехват, SNI в верхнем регистре", "nosni": "перехват без SNI"}
    lines.append("[INFO] YouTube: %s (%s, youtube_mode=%s)" % (yt_labels.get(yt_eff, yt_eff), yt_eff, youtube_mode()))
    lines.append("[INFO] Discord: %s (%s, discord_mode=%s)" % (dc_labels.get(dc_eff, dc_eff), dc_eff, discord_mode()))
    if warp_route("redirector.googlevideo.com"):
        lines.append("[INFO] Видео YouTube: через WARP SOCKS %s" % WARP_SOCKS)
    lines.append("[INFO] Telegram не поддерживается: для приложения используйте tg-ws-proxy")
    lines.append("")
    lines.append("Итог: " + ("всё работает" if core_ok else "есть проблемы, смотри строки [FAIL]"))
    report = "\n".join(lines) + "\n"
    try:
        with open(REPORT_PATH, "w", encoding="utf-8-sig") as f:
            f.write(report)
    except Exception:
        pass
    try:
        print(report)
    except Exception:
        pass
    return 0 if core_ok else 1


# ---------------- watchdog ----------------
def _spawn_serve():
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--serve"]
    else:
        cmd = [sys.executable, os.path.abspath(__file__), "--serve"]
    return subprocess.Popen(
        cmd, cwd=BASE, creationflags=CREATE_NO_WINDOW,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def watchdog_main():
    log("watchdog starting (version %s)" % __version__)
    child = None
    restarts = []
    fails = 0
    last_health = 0.0
    try:
        while True:
            if child is None or child.poll() is not None:
                if child is not None:
                    log("proxy process exited code=%r" % (child.returncode,))
                if port_open(1.0):
                    log("port %d is already served by another process, watchdog stops" % LISTEN_PORT)
                    return
                now = time.time()
                restarts = [t for t in restarts if now - t < 120]
                if len(restarts) >= 4:
                    log("too many proxy crashes in 120s, disabling system proxy and stopping watchdog")
                    disable_system_proxy()
                    return
                restarts.append(now)
                child = _spawn_serve()
                fails = 0
                last_health = 0.0
                log("proxy process started pid=%d" % child.pid)
            time.sleep(2)
            if child.poll() is not None:
                continue
            now = time.time()
            if now - last_health >= 8:
                last_health = now
                if port_open(1.5):
                    fails = 0
                else:
                    fails += 1
                    if fails >= 4:
                        log("proxy is not answering on port %d, restarting" % LISTEN_PORT)
                        try:
                            child.terminate()
                        except Exception:
                            pass
                        try:
                            child.wait(timeout=3)
                        except Exception:
                            try:
                                child.kill()
                            except Exception:
                                pass
                        child = None
    except KeyboardInterrupt:
        pass
    finally:
        if child is not None and child.poll() is None:
            try:
                child.terminate()
            except Exception:
                pass


def main():
    args = sys.argv[1:]
    if "--version" in args:
        print(__version__)
        return
    if "--init" in args:
        ensure_ca()
        print("CA ready:", CA_CERT_PATH)
        try:
            print("thumbprint:", open(CA_THUMBPRINT_PATH).read().strip())
        except Exception:
            pass
        return
    if "--selftest" in args:
        sys.exit(run_selftest())
    if "--check-update" in args:
        st = check_update(True)
        print(json.dumps(st, ensure_ascii=False))
        return
    if "--probe" in args:
        try:
            idx = args.index("--probe")
            host = clean_host(args[idx + 1])
        except Exception:
            print("usage: --probe <domain>")
            return
        ensure_ca()
        res = {m: _probe_one(host, m) for m in ("plain", "upper", "nosni")}
        line = "probe %s: plain=%s upper=%s nosni=%s" % (host, res["plain"], res["upper"], res["nosni"])
        log(line)
        print(line)
        return
    if "--serve" in args:
        run_server()
        return
    watchdog_main()


if __name__ == "__main__":
    main()

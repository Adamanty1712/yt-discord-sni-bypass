# -*- coding: utf-8 -*-
"""
Local bypass proxy for YouTube and Discord on ISPs with SNI-based DPI
(Beeline 5G etc.).

How it works:
  * HTTPS to YouTube/Google-video domains is intercepted with a locally
    trusted CA and re-encrypted upstream using an UPPERCASE SNI, which the
    DPI filter fails to match.
  * HTTPS/WSS to Discord domains is intercepted and re-encrypted upstream
    WITHOUT SNI at all; Cloudflare routes by the Host/:authority header.
  * Everything else is passed through as an opaque CONNECT tunnel.
"""
import datetime
import os
import random
import socket
import ssl
import struct
import sys
import threading
import time
import traceback

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE = os.path.dirname(os.path.abspath(__file__))
CA_KEY_PATH = os.path.join(BASE, "ca.key")
CA_CERT_PATH = os.path.join(BASE, "ca.crt")
CERTS_DIR = os.path.join(BASE, "certs")
LOG_PATH = os.path.join(BASE, "proxy.log")
CA_THUMBPRINT_PATH = os.path.join(BASE, "ca.thumbprint")

LISTEN_HOST = os.environ.get("YT_PROXY_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("YT_PROXY_PORT", "8899"))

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
    # store SHA1 thumbprint for cert store removal
    import hashlib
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


def mode_for(host):
    if matches(host, YT_SUFFIXES):
        return "yt"
    if matches(host, DC_SUFFIXES):
        return "dc"
    return None


def clean_host(host):
    host = host.strip().strip("[]")
    if any(ord(c) > 127 for c in host):
        try:
            host = host.encode("idna").decode("ascii")
        except Exception:
            pass
    return host.lower().rstrip(".")


# Known Google edge IPs whose path allows uppercase SNI for googlevideo.
# Used only as a fallback when DNS-returned GGC nodes do not accept the
# "www.google.com" entrance.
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
    # system resolver failed (AdGuardHome hiccup under burst): ask the router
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


def connect_upstream(host, mode, alpn):
    errors = []
    is_gv = mode == "yt" and (host == "googlevideo.com" or host.endswith(".googlevideo.com"))
    if is_gv:
        # Proper local GGC node from DNS, entered through the allowed SNI
        # "www.google.com". The HTTP Host header routes to googlevideo.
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
        # Fallback: known Google edges with uppercase SNI
        for ip in GOOD_GV_IPS:
            try:
                return tls_connect(ip, host.upper(), True, "http/1.1")
            except Exception as e:
                errors.append(e)
    else:
        for ip in resolve_ips(host):
            try:
                if mode == "yt":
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
        # header is longer than what is currently buffered: consume it all
        try:
            part = sock.recv(len(chunk))
        except Exception:
            return None
        if not part:
            return None
        buf += part
    return buf


def relay(a, b):
    def one(src, dst):
        try:
            while True:
                data = src.recv(65536)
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


def do_connect(conn, host, port):
    host = clean_host(host)
    mode = mode_for(host) if port == 443 else None
    if mode:
        client_tls = None
        upstream = None
        try:
            conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            conn.settimeout(15)
            # the Google edge nodes used for googlevideo do not speak h2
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


def main():
    if "--init" in sys.argv:
        ensure_ca()
        print("CA ready:", CA_CERT_PATH)
        try:
            print("thumbprint:", open(CA_THUMBPRINT_PATH).read().strip())
        except Exception:
            pass
        return
    ensure_ca()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((LISTEN_HOST, LISTEN_PORT))
    srv.listen(512)
    log("listening on %s:%d" % (LISTEN_HOST, LISTEN_PORT))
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


if __name__ == "__main__":
    main()

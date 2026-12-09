"""Mechanizmy bezpieczeństwa StonX (część 7 pracy). Każdy włączany osobno przez env,
żeby ten sam kod mierzył wariant bez obrony i z obroną.

  STONX_TLS=1           TLS 1.3 na wszystkich połączeniach TCP (login, zlecenia, snapshot TCP)
  STONX_PW_HASH=1       hasła na serwerze jako scrypt + sól zamiast tekstu jawnego
  STONX_FEED_AUTH=      none | hmac (klucz grupowy, 16 B znacznika) | ed25519 (podpis, 64 B)
  STONX_RUDP_AUTH=1     RUDP: klucz transferu w SNAPSHOT_REQ (po TLS), losowe nonce w chunku, ACK = HMAC(klucz, tid|idx|nonce)
  STONX_RUDP_ENC=1      RUDP: chunk szyfrowany AES-128-GCM kluczem transferu (nonce wewnątrz szyfrogramu), włącza RUDP_AUTH;
                        parity FEC liczona po szyfrogramie, więc FEC działa razem z uwierzytelnionymi ACK
  STONX_RATE_LIMIT=1    token bucket na zlecenia (per połączenie) i nieudane logowania (per IP)
  STONX_DETECT=1        detektor anomalii per IP (CUSUM na cechach ruchu) + ban (security_detect.py)
  STONX_CERT_DIR        katalog z ca.pem, server.pem, server.key (gen_certs())
"""
import hashlib
import hmac
import os
import secrets
import ssl
import struct
import subprocess
from pathlib import Path

import protocol

TLS = os.environ.get("STONX_TLS", "0") == "1"
PW_HASH = os.environ.get("STONX_PW_HASH", "0") == "1"
FEED_AUTH = os.environ.get("STONX_FEED_AUTH", "none")
RUDP_ENC = os.environ.get("STONX_RUDP_ENC", "0") == "1"
RUDP_AUTH = RUDP_ENC or os.environ.get("STONX_RUDP_AUTH", "0") == "1"   # szyfrowanie wymaga klucza transferu
RATE_LIMIT = os.environ.get("STONX_RATE_LIMIT", "0") == "1"
DETECT = os.environ.get("STONX_DETECT", "0") == "1"
CERT_DIR = Path(os.environ.get("STONX_CERT_DIR", Path(__file__).resolve().parent / "certs"))
SERVER_NAME = "stonx-server"

assert FEED_AUTH in ("none", "hmac", "ed25519"), FEED_AUTH


# ============================================================
# TLS
# ============================================================

def gen_certs(cert_dir=CERT_DIR):
    """Własne CA + certyfikat serwera (openssl CLI, jest w każdym Ubuntu). Idempotentne."""
    d = Path(cert_dir)
    if (d / "server.pem").exists():
        return d
    d.mkdir(parents=True, exist_ok=True)

    def run(*a):
        subprocess.run(["openssl", *a], check=True, capture_output=True)

    run("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
        "-keyout", str(d / "ca.key"), "-out", str(d / "ca.pem"), "-days", "3650", "-subj", "/CN=StonX CA")
    run("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
        "-keyout", str(d / "server.key"), "-out", str(d / "server.csr"), "-subj", f"/CN={SERVER_NAME}")
    (d / "san.ext").write_text(f"subjectAltName=DNS:{SERVER_NAME}\n")
    run("x509", "-req", "-in", str(d / "server.csr"), "-CA", str(d / "ca.pem"), "-CAkey", str(d / "ca.key"),
        "-CAcreateserial", "-out", str(d / "server.pem"), "-days", "3650", "-extfile", str(d / "san.ext"))
    return d


def server_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_cert_chain(CERT_DIR / "server.pem", CERT_DIR / "server.key")
    # Bez biletów sesji: TLS 1.3 wysyła je po handshake'u, a klient czyta i pisze na tym samym
    # gnieździe z dwóch wątków (tcp_loop + bot) - bilety wymuszałyby zapis w trakcie odczytu.
    ctx.num_tickets = 0
    return ctx


def client_context():
    # Klient ufa tylko naszemu CA i sprawdza nazwę serwera -> brak MITM z fałszywym certyfikatem
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.load_verify_locations(CERT_DIR / "ca.pem")
    return ctx


# ============================================================
# HASŁA
# ============================================================

SCRYPT = dict(n=2 ** 14, r=8, p=1)   # ~16 MB RAM, kilkadziesiąt ms na próbę (parametry z RFC 7914)


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt, hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)


def check_password(stored, password):
    """stored: tekst jawny (stary wariant) albo (salt, hash)."""
    if isinstance(stored, tuple):
        salt, digest = stored
        return hmac.compare_digest(hash_password(password, salt)[1], digest)
    return hmac.compare_digest(stored.encode(), password.encode())


# ============================================================
# UWIERZYTELNIANIE FEEDU MULTICAST
# ============================================================
# MSG_PRICE_AUTH payload = epoch(H) + ST_PRICE_UPDATE (25 B) + znacznik (HMAC 16 B / podpis 64 B)
# Znacznik obejmuje typ, epokę i seq, więc nie da się podmienić ceny ani przenieść pakietu do innej epoki.

EPOCH = struct.Struct("!H")
HMAC_LEN = 16


class FeedSigner:
    """Strona serwera: podpisuje datagramy feedu i wydaje materiał klucza klientom po zalogowaniu."""

    def __init__(self, mode=FEED_AUTH):
        self.mode = mode
        self.epoch = 1
        if mode == "hmac":
            self.key = secrets.token_bytes(32)
            self.public = self.key          # klucz grupowy - ten sam u wszystkich klientów
        elif mode == "ed25519":
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives import serialization
            self._sk = Ed25519PrivateKey.generate()
            self.public = self._sk.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw)   # klient dostaje tylko klucz publiczny

    def pack(self, seq, ticker, price, ts):
        if self.mode == "none":
            return protocol.pack_price_update(seq, ticker, price, ts)
        body = EPOCH.pack(self.epoch) + protocol.ST_PRICE_UPDATE.pack(seq, ticker.encode("ascii"), price, ts)
        signed = bytes([protocol.MSG_PRICE_AUTH]) + body
        if self.mode == "hmac":
            tag = hmac.new(self.key, signed, hashlib.sha256).digest()[:HMAC_LEN]
        else:
            tag = self._sk.sign(signed)
        return protocol._pack_message(protocol.MSG_PRICE_AUTH, body + tag)

    def key_message(self):
        return protocol.pack_feed_key(self.mode, self.epoch, self.public)


class FeedVerifier:
    """Strona klienta. Zwraca (seq, ticker, price, ts) albo None, gdy znacznik jest zły."""

    def __init__(self, mode, epoch, key):
        self.mode, self.epoch, self.key = mode, epoch, key
        if mode == "ed25519":
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            self._pk = Ed25519PublicKey.from_public_bytes(key)

    def verify(self, payload):
        tag_len = HMAC_LEN if self.mode == "hmac" else 64
        n = EPOCH.size + protocol.ST_PRICE_UPDATE.size
        if len(payload) != n + tag_len:
            return None
        body, tag = payload[:n], payload[n:]
        if EPOCH.unpack_from(body)[0] != self.epoch:
            return None
        signed = bytes([protocol.MSG_PRICE_AUTH]) + body
        if self.mode == "hmac":
            if not hmac.compare_digest(hmac.new(self.key, signed, hashlib.sha256).digest()[:HMAC_LEN], tag):
                return None
        else:
            try:
                self._pk.verify(tag, signed)
            except Exception:
                return None
        return protocol.unpack_price_update(body[EPOCH.size:])


# ============================================================
# RUDP - UWIERZYTELNIONE ACK
# ============================================================
# Samo nonce (jak losowy ISN w TCP) chroni przed napastnikiem spoza ścieżki i przed złośliwym
# odbiorcą (optimistic ACK - nie zna nonce chunka, którego nie dostał). Napastnik na ścieżce widzi
# nonce, dlatego ACK jest dodatkowo HMAC-iem z kluczem transferu przesłanym w SNAPSHOT_REQ po TLS.

def rudp_mac(key, tid, idx, nonce):
    return hmac.new(key, struct.pack("!IH", tid, idx) + nonce, hashlib.sha256).digest()[:protocol.RUDP_MAC]


# ============================================================
# RUDP - SZYFROWANIE CHUNKÓW (STONX_RUDP_ENC)
# ============================================================
# Zamiast DTLS (brak w bibliotece standardowej Pythona): AES-128-GCM z kluczem transferu, który i tak idzie
# w SNAPSHOT_REQ po TLS. Klucz jest nowy dla każdego transferu, a para (tid, idx) jest w nim unikalna, więc
# IV = tid|idx|0 nie powtarza się dla różnych danych (retransmisja wysyła ten sam szyfrogram).
# Nagłówek chunka (tid, idx, total) jest danymi dodatkowymi AEAD - nie da się przenieść chunka na inne miejsce.
# Losowe nonce dowodu odbioru jest WEWNĄTRZ szyfrogramu: chunk odtworzony z XOR po deszyfrowaniu
# daje nonce, więc odbiorca może go potwierdzić (przy samym RUDP_AUTH FEC musiał być wyłączony).

_aead_cache = {}


def _aead(key):
    a = _aead_cache.get(key)
    if a is None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        if len(_aead_cache) > 512:
            _aead_cache.clear()
        a = _aead_cache[key] = AESGCM(key)
    return a


def _rudp_iv(tid, idx):
    return struct.pack("!IH", tid, idx) + b"\0" * 6


def rudp_seal(key, tid, idx, total, plaintext):
    return _aead(key).encrypt(_rudp_iv(tid, idx), plaintext, protocol.SNAP_HDR.pack(tid, idx, total))


def rudp_open(key, tid, idx, total, body):
    """Zwraca tekst jawny albo None (zły klucz / chunk zmieniony lub podrobiony)."""
    try:
        return _aead(key).decrypt(_rudp_iv(tid, idx), body, protocol.SNAP_HDR.pack(tid, idx, total))
    except Exception:
        return None


# ============================================================
# TOKEN BUCKET
# ============================================================

class TokenBucket:
    def __init__(self, rate, burst):
        import time
        self._time = time.monotonic
        self.rate, self.burst = rate, burst
        self.tokens, self.t = float(burst), self._time()

    def _refill(self):
        now = self._time()
        self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate)
        self.t = now

    def available(self, n=1):
        self._refill()
        return self.tokens >= n

    def take(self, n=1):
        self._refill()
        if self.tokens >= n:
            self.tokens -= n
            return True
        return False

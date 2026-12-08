import os
import re
import time
import hmac
import base64
import hashlib
import secrets

from backend.config import BASE_DIR

_KEY_CACHE = None

def _get_master_key() -> bytes:
    global _KEY_CACHE
    if _KEY_CACHE is not None:
        return _KEY_CACHE
    env_secret = os.environ.get("WASL_SECRET_KEY", "").strip()
    if env_secret:
        _KEY_CACHE = hashlib.sha256(env_secret.encode("utf-8")).digest()
        return _KEY_CACHE
    key_file = os.path.join(BASE_DIR, ".wasl_secret.key")
    if os.path.isfile(key_file):
        with open(key_file, "rb") as f:
            raw = f.read().strip()
        if len(raw) >= 32:
            _KEY_CACHE = hashlib.sha256(raw).digest()
            return _KEY_CACHE
    raw = secrets.token_bytes(32)
    try:
        with open(key_file, "wb") as f:
            f.write(raw)
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    _KEY_CACHE = hashlib.sha256(raw).digest()
    return _KEY_CACHE

def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])

def encrypt_text(plaintext: str) -> str:
    """Authenticated encryption (SHA256-CTR + HMAC-SHA256) for message storage at rest."""
    if not plaintext:
        return ""
    if plaintext.startswith("enc1:"):
        return plaintext
    master = _get_master_key()
    enc_key = hashlib.sha256(master + b":enc").digest()
    mac_key = hashlib.sha256(master + b":mac").digest()
    nonce = secrets.token_bytes(16)
    pt = plaintext.encode("utf-8")
    ks = _keystream(enc_key, nonce, len(pt))
    ct = bytes(a ^ b for a, b in zip(pt, ks))
    tag = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    blob = base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii")
    return "enc1:" + blob

def decrypt_text(stored: str) -> str:
    """Decrypts enc1:... ciphertext; safely returns legacy plaintext if unencrypted."""
    if not stored or not stored.startswith("enc1:"):
        return stored or ""
    try:
        raw = base64.urlsafe_b64decode(stored[5:].encode("ascii"))
        if len(raw) < 48:
            return stored
        nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
        master = _get_master_key()
        enc_key = hashlib.sha256(master + b":enc").digest()
        mac_key = hashlib.sha256(master + b":mac").digest()
        expected = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
        if not secrets.compare_digest(tag, expected):
            return "[رسالة مشفرة]"
        ks = _keystream(enc_key, nonce, len(ct))
        pt = bytes(a ^ b for a, b in zip(ct, ks))
        return pt.decode("utf-8", errors="replace")
    except Exception:
        return stored

def hash_password(password: str, salt: str = None):
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120000)
    return dk.hex(), salt

def verify_password(password: str, stored_hash: str, salt: str) -> bool:
    calc, _ = hash_password(password, salt)
    return secrets.compare_digest(calc, stored_hash)

def clean_username(raw: str) -> str:
    u = (raw or "").strip().lower()
    return u[1:] if u.startswith("@") else u

def valid_username(u: str) -> bool:
    return bool(re.match(r"^[a-z0-9_.]{3,24}$", u))

def now_ts() -> int:
    return int(time.time())

def new_token() -> str:
    return secrets.token_urlsafe(32)

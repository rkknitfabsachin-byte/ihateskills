"""Read secrets OpenBot (Electron) encrypted with Windows safeStorage.

Chromium on Windows protects a random 32-byte master key with DPAPI and keeps it
in ``Local State`` under ``os_crypt.encrypted_key``. Every secret is then
AES-256-GCM encrypted and stored as ``v10`` + nonce + ciphertext + tag, base64
encoded.

Everything here is read-only and in-memory: the master key and the decrypted
values never touch the disk, and nothing is written to a log. Both primitives
are reached through the operating system (``crypt32``/``bcrypt``), so this adds
no third-party dependency.

Outside Windows the whole module is inert and every call returns ``None``.
"""
from __future__ import annotations

import base64
import ctypes
import json
import platform
from ctypes import wintypes
from pathlib import Path

IS_WIN = platform.system() == "Windows"

# Kept in memory only, for the lifetime of this process.
_MASTER_CACHE: dict[str, bytes] = {}


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


class _AUTH_INFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.ULONG),
        ("dwInfoVersion", wintypes.ULONG),
        ("pbNonce", ctypes.POINTER(ctypes.c_ubyte)),
        ("cbNonce", wintypes.ULONG),
        ("pbAuthData", ctypes.POINTER(ctypes.c_ubyte)),
        ("cbAuthData", wintypes.ULONG),
        ("pbTag", ctypes.POINTER(ctypes.c_ubyte)),
        ("cbTag", wintypes.ULONG),
        ("pbMacContext", ctypes.POINTER(ctypes.c_ubyte)),
        ("cbMacContext", wintypes.ULONG),
        ("cbAAD", wintypes.ULONG),
        ("cbData", ctypes.c_ulonglong),
        ("dwFlags", wintypes.ULONG),
    ]


def available() -> bool:
    return IS_WIN


def _libs():
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    bcrypt = ctypes.WinDLL("bcrypt", use_last_error=True)
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    return crypt32, kernel32, bcrypt


def unprotect(blob: bytes) -> bytes | None:
    """Undo DPAPI for the current Windows user. Returns None on refusal."""
    if not IS_WIN or not blob:
        return None
    crypt32, kernel32, _ = _libs()
    buf = ctypes.create_string_buffer(blob, len(blob))
    din = _DATA_BLOB(len(blob), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    dout = _DATA_BLOB()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(din), None, None, None, None, 0, ctypes.byref(dout)
    )
    if not ok:
        return None
    try:
        return ctypes.string_at(dout.pbData, dout.cbData)
    finally:
        kernel32.LocalFree(dout.pbData)


def _aes_gcm_open(key: bytes, nonce: bytes, sealed: bytes) -> bytes | None:
    """AES-256-GCM decrypt (ciphertext || 16-byte tag) through bcrypt."""
    if len(key) not in (16, 24, 32) or len(nonce) < 8 or len(sealed) < 16:
        return None
    _, _, bcrypt = _libs()
    alg = ctypes.c_void_p()
    if bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "AES", None, 0) < 0:
        return None
    hkey = ctypes.c_void_p()
    try:
        mode = "ChainingModeGCM".encode("utf-16-le")
        mode_buf = ctypes.create_string_buffer(mode, len(mode))
        if bcrypt.BCryptSetProperty(alg, "ChainingMode", mode_buf, len(mode), 0) < 0:
            return None
        if bcrypt.BCryptGenerateSymmetricKey(
            alg, ctypes.byref(hkey), None, 0, key, len(key), 0
        ) < 0:
            return None

        ct, tag = sealed[:-16], sealed[-16:]
        nbuf = (ctypes.c_ubyte * len(nonce)).from_buffer_copy(nonce)
        tbuf = (ctypes.c_ubyte * len(tag)).from_buffer_copy(tag)
        cbuf = (ctypes.c_ubyte * len(ct)).from_buffer_copy(ct)
        out = (ctypes.c_ubyte * max(len(ct), 1))()

        info = _AUTH_INFO()
        info.cbSize = ctypes.sizeof(_AUTH_INFO)
        info.dwInfoVersion = 1
        info.pbNonce = ctypes.cast(nbuf, ctypes.POINTER(ctypes.c_ubyte))
        info.cbNonce = len(nonce)
        info.pbTag = ctypes.cast(tbuf, ctypes.POINTER(ctypes.c_ubyte))
        info.cbTag = len(tag)
        info.cbData = len(ct)

        written = wintypes.ULONG()
        status = bcrypt.BCryptDecrypt(
            hkey,
            cbuf,
            len(ct),
            ctypes.byref(info),
            None,
            0,
            out,
            len(ct),
            ctypes.byref(written),
            0,
        )
        if status < 0:
            return None
        return bytes(out[: written.value])
    finally:
        if hkey:
            bcrypt.BCryptDestroyKey(hkey)
        bcrypt.BCryptCloseAlgorithmProvider(alg, 0)


def master_key(app_dir: Path) -> bytes | None:
    """Chromium's DPAPI-protected AES key, from ``Local State``."""
    if not IS_WIN:
        return None
    cache_key = str(app_dir)
    if cache_key in _MASTER_CACHE:
        return _MASTER_CACHE[cache_key]
    try:
        state = json.loads((Path(app_dir) / "Local State").read_text(encoding="utf-8"))
        raw = base64.b64decode(state["os_crypt"]["encrypted_key"])
    except Exception:
        return None
    if raw.startswith(b"DPAPI"):
        raw = raw[5:]
    key = unprotect(raw)
    if key:
        _MASTER_CACHE[cache_key] = key
    return key


def decrypt(app_dir: Path, value: str) -> str | None:
    """Decrypt one safeStorage string. Returns None if it is not readable."""
    if not IS_WIN or not isinstance(value, str) or not value.strip():
        return None
    try:
        raw = base64.b64decode(value, validate=True)
    except Exception:
        return None
    if len(raw) < 3 + 12 + 16:
        return None
    key = master_key(Path(app_dir))
    if not key:
        return None
    if raw[:3] == b"v10":
        body = raw[3:]
    elif raw[:3] in (b"v11", b"v20"):
        # App-bound encryption on newer Chromium: not readable with DPAPI alone.
        return None
    else:
        return None
    plain = _aes_gcm_open(key, body[:12], body[12:])
    if plain is None:
        return None
    try:
        return plain.decode("utf-8").rstrip("\x00")
    except UnicodeDecodeError:
        return None

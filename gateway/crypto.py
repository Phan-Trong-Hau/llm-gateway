"""Authenticated encryption for anything that stores completion text at rest."""

import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


class Box:
    def __init__(self, master: bytes):
        if len(master) < 32:
            raise ValueError("master key must be at least 32 bytes")
        self.master = master

    def _key(self, info: str) -> bytes:
        return HKDF(SHA256(), 32, None, info.encode()).derive(self.master)

    def mac(self, info: str, data: bytes) -> str:
        return hmac.new(self._key("mac:" + info), data, hashlib.sha256).hexdigest()

    def seal(self, tenant: str, aad: str, data: bytes) -> bytes:
        n = os.urandom(12)
        return n + AESGCM(self._key("enc:" + tenant)).encrypt(n, data, aad.encode())

    def open(self, tenant: str, aad: str, blob: bytes) -> bytes:
        return AESGCM(self._key("enc:" + tenant)).decrypt(blob[:12], blob[12:], aad.encode())

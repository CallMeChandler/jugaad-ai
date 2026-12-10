"""Authenticated encryption for third-party tokens at rest (AES-256-GCM).

Ciphertext layout: b"v1" || key_id (4 bytes) || nonce (12 bytes) || ciphertext+tag.
The associated data binds each value to its owner and purpose (e.g.
`github:token:<user_id>`), so a ciphertext copied to another user's row or
another field fails to decrypt. The key comes from `JUGAAD_SECRETS_KEY`
(32 random bytes, urlsafe base64) and never leaves the API process; in mock /
local mode without a key an ephemeral random key is used (tokens then do not
survive a restart, which is acceptable for synthetic mock connections).
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import SecretStr

VERSION = b"v1"


class SecretBoxError(Exception):
    pass


class SecretBox:
    def __init__(self, key: bytes) -> None:
        if len(key) != 32:
            raise ValueError("SecretBox key must be 32 bytes")
        self._aead = AESGCM(key)
        self.key_id = hashlib.sha256(b"jugaad-secretbox" + key).digest()[:4]

    @classmethod
    def from_setting(cls, value: SecretStr | None) -> SecretBox:
        if value is None:
            return cls(os.urandom(32))
        return cls(base64.urlsafe_b64decode(value.get_secret_value() + "=="))

    def seal(self, plaintext: str, aad: str) -> bytes:
        nonce = os.urandom(12)
        ct = self._aead.encrypt(nonce, plaintext.encode(), aad.encode())
        return VERSION + self.key_id + nonce + ct

    def open(self, blob: bytes, aad: str) -> str:
        if len(blob) < 2 + 4 + 12 + 16 or blob[:2] != VERSION:
            raise SecretBoxError("malformed ciphertext")
        if blob[2:6] != self.key_id:
            raise SecretBoxError("encrypted with a different key")
        try:
            return self._aead.decrypt(blob[6:18], blob[18:], aad.encode()).decode()
        except InvalidTag:
            raise SecretBoxError("authentication failed") from None

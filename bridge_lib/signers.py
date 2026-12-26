"""Guardian signing backends. Production guardians use an HSM through PKCS#11."""

from __future__ import annotations

import os
import threading
from typing import Protocol

from nacl.signing import SigningKey


class Signer(Protocol):
    public_key: bytes

    def sign(self, message: bytes) -> bytes: ...


class LocalSigner:
    """A key held in process memory. For tests and local networks only."""

    def __init__(self, key: SigningKey):
        self._key = key
        self.public_key = bytes(key.verify_key)

    def sign(self, message: bytes) -> bytes:
        return self._key.sign(message).signature


class Pkcs11Signer:
    """An Ed25519 key that never leaves a PKCS#11 token."""

    def __init__(self, module: str, token_label: str, key_label: str, pin: str):
        import pkcs11
        from pkcs11 import Attribute, KeyType, Mechanism, ObjectClass

        self._mechanism = Mechanism.EDDSA
        self._lock = threading.Lock()
        token = pkcs11.lib(module).get_token(token_label=token_label)
        self._session = token.open(user_pin=pin)
        self._private = self._session.get_key(
            object_class=ObjectClass.PRIVATE_KEY, key_type=KeyType.EC_EDWARDS, label=key_label
        )
        if self._private[Attribute.EXTRACTABLE] or not self._private[Attribute.SENSITIVE]:
            raise RuntimeError("guardian key must be sensitive and non-extractable")
        public = self._session.get_key(
            object_class=ObjectClass.PUBLIC_KEY, key_type=KeyType.EC_EDWARDS, label=key_label
        )
        point = bytes(public[Attribute.EC_POINT])
        # Tokens return either the raw point or a DER OCTET STRING around it.
        if len(point) == 34 and point[:2] == b"\x04\x20":
            point = point[2:]
        if len(point) != 32:
            raise RuntimeError("unexpected Ed25519 public key encoding")
        self.public_key = point

    def sign(self, message: bytes) -> bytes:
        with self._lock:
            return bytes(self._private.sign(message, mechanism=self._mechanism))


INSECURE_LOCAL_ENV = "MONSTERBRIDGE_ALLOW_INSECURE_LOCAL_SIGNER"


def load_signer(config: dict) -> Signer:
    kind = config["type"]
    if kind == "pkcs11":
        return Pkcs11Signer(
            config["module"], config["token_label"], config["key_label"], os.environ[config["pin_env"]]
        )
    if kind == "insecure-local":
        if os.environ.get(INSECURE_LOCAL_ENV) != "1":
            raise RuntimeError(
                "insecure-local signer is disabled; set "
                f"{INSECURE_LOCAL_ENV}=1 only for tests and local development"
            )
        return LocalSigner(SigningKey(bytes.fromhex(os.environ[config["seed_env"]])))
    raise ValueError(f"unknown signer type: {kind}")

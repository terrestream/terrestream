"""Pair over the local network after the monitor approves this exchange."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

import aiohttp
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from homeassistant.core import HomeAssistant

from terrestream_local import Client, Credentials
from terrestream_local.client import _host
from terrestream_local.errors import AuthenticationError, ClientError, TransportError

from .approval_words import WORDS

_CONTEXT = b"TS-R500 approval v1 "
_TERMINAL = frozenset({"busy", "declined", "cancelled", "expired", "closed"})
_MAX_BODY = 768


class ApprovalError(ClientError):
    """A local pairing request could not complete."""

    def __init__(self, reason: str) -> None:
        self.reason = reason if reason in _TERMINAL else "approval_unavailable"
        super().__init__(self.reason)


def _digest(label: bytes, *fields: bytes) -> bytes:
    return hashlib.sha256(_CONTEXT + label + b"".join(fields)).digest()


def _hex(value: object, size: int) -> bytes:
    if not isinstance(value, str) or len(value) != size * 2:
        raise ApprovalError("approval_unavailable")
    try:
        decoded = bytes.fromhex(value)
    except ValueError as err:
        raise ApprovalError("approval_unavailable") from err
    if decoded.hex() != value:
        raise ApprovalError("approval_unavailable")
    return decoded


async def _request(
    session: aiohttp.ClientSession,
    host: str,
    payload: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        async with session.request(
            "POST" if payload is not None else "GET",
            f"http://{_host(host)}:6054/approval",
            json=payload,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=5),
            headers={"Connection": "close"},
        ) as response:
            if response.status == 503:
                raise TransportError("Pairing listener busy")
            if response.status != 200:
                raise ApprovalError("approval_unavailable")
            buffer = bytearray()
            async for chunk in response.content.iter_chunked(_MAX_BODY):
                buffer.extend(chunk)
                if len(buffer) > _MAX_BODY:
                    raise ApprovalError("approval_unavailable")
            data = json.loads(buffer)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise TransportError("Cannot reach pairing listener") from err
    except (ValueError, TypeError, UnicodeError) as err:
        raise ApprovalError("approval_unavailable") from err
    if not isinstance(data, dict) or type(data.get("status")) is not str:
        raise ApprovalError("approval_unavailable")
    return data


def _require(response: dict[str, Any], expected: str) -> None:
    if response["status"] != expected:
        raise ApprovalError(response["status"])


@dataclass(frozen=True)
class PendingApproval:
    """Authenticated request, valid only for this device and this HA attempt."""

    session: aiohttp.ClientSession
    host: str
    uuid: str
    words: str
    request_id: bytes = field(repr=False)
    transcript: bytes = field(repr=False)
    mac: bytes = field(repr=False)
    encryption: bytes = field(repr=False)

    async def _action(self, operation: str) -> dict[str, Any]:
        return await _request(
            self.session,
            self.host,
            {
                "op": operation,
                "id": self.request_id.hex(),
                "proof": hmac.digest(
                    self.mac, operation.encode("ascii"), "sha256"
                ).hex(),
            },
        )

    async def cancel(self) -> None:
        with suppress(ClientError):
            await self._action("cancel")

    async def wait(self) -> Credentials:
        completed = False
        try:
            # The firmware limits delivery and visible time separately. Allow
            # for a sleeping or occupied device plus one transport retry window.
            async with asyncio.timeout(360):
                misses = 0
                while True:
                    try:
                        response = await self._action("poll")
                    except TransportError:
                        misses += 1
                        if misses >= 4:
                            raise
                        await asyncio.sleep(1)
                        continue
                    misses = 0
                    if response["status"] == "waiting":
                        await asyncio.sleep(1)
                        continue
                    _require(response, "approved")
                    credentials = self._credentials(response)
                    # The exchange authorizes one certificate and bearer token.
                    # Prove this exact device before allowing the entry to save.
                    await Client(self.session, self.host, credentials).identity()
                    completed = True
                    return credentials
        except TimeoutError as err:
            raise ApprovalError("expired") from err
        finally:
            if not completed:
                await self.cancel()

    def _credentials(self, response: dict[str, Any]) -> Credentials:
        if response.get("uuid") != self.uuid:
            raise AuthenticationError("Device identity changed during pairing")
        try:
            plaintext = AESGCM(self.encryption).decrypt(
                _hex(response.get("iv"), 12),
                _hex(response.get("credentials"), 80),
                self.transcript,
            )
        except InvalidTag as err:
            raise AuthenticationError(
                "Device did not prove this pairing request"
            ) from err
        return Credentials(self.uuid, plaintext[:32].hex(), plaintext[32:].hex())


def _generate_key_pair() -> tuple[ec.EllipticCurvePrivateKey, bytes]:
    secret = ec.generate_private_key(ec.SECP256R1())
    public = secret.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return secret, public


def _derive_keys(
    secret: ec.EllipticCurvePrivateKey, peer_public: bytes, transcript: bytes
) -> bytes:
    try:
        peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), peer_public)
        shared = secret.exchange(ec.ECDH(), peer)
    except ValueError as err:
        raise AuthenticationError("Invalid device pairing key") from err
    return HKDF(hashes.SHA256(), 96, transcript, _CONTEXT + b"keys").derive(shared)


async def begin_approval(
    hass: HomeAssistant,
    session: aiohttp.ClientSession,
    host: str,
    expected_uuid: str | None,
) -> PendingApproval:
    info = await _request(session, host)
    _require(info, "ready")
    identity = info.get("uuid")
    if (
        type(info.get("version")) is not int
        or info["version"] != 1
        or not isinstance(identity, str)
    ):
        raise ApprovalError("approval_unavailable")
    try:
        if str(UUID(identity)) != identity:
            raise ValueError
    except ValueError as err:
        raise ApprovalError("approval_unavailable") from err
    if expected_uuid is not None and identity != expected_uuid:
        raise AuthenticationError("Device identity differs from discovery")
    device = identity.encode("ascii")
    secret, public = await hass.async_add_executor_job(_generate_key_pair)
    nonce = secrets.token_bytes(32)
    commit = _digest(b"client", device, public, nonce)
    begin = {"op": "begin", "uuid": identity, "commit": commit.hex()}
    started = await _request(session, host, begin)
    if started["status"] == "busy":
        # A just-cancelled transaction can still be in the monitor's short
        # cooldown. Try once. An active request stays owned by its controller.
        await asyncio.sleep(2.1)
        started = await _request(session, host, begin)
    _require(started, "committed")
    request_id = _hex(started.get("id"), 16)
    device_commit = _hex(started.get("commit"), 32)
    revealed = await _request(
        session,
        host,
        {
            "op": "reveal",
            "id": request_id.hex(),
            "key": public.hex(),
            "nonce": nonce.hex(),
        },
    )
    _require(revealed, "revealed")
    peer_public = _hex(revealed.get("key"), 65)
    peer_nonce = _hex(revealed.get("nonce"), 32)
    if not hmac.compare_digest(
        device_commit,
        _digest(b"device", device, request_id, commit, peer_public, peer_nonce),
    ):
        raise AuthenticationError("Device did not prove its pairing commitment")
    transcript = _digest(
        b"transcript", device, request_id, public, nonce, peer_public, peer_nonce
    )
    keys = await hass.async_add_executor_job(
        _derive_keys, secret, peer_public, transcript
    )
    bits = int.from_bytes(keys[64:69], "big")
    words = " ".join(WORDS[(bits >> shift) & 2047].upper() for shift in (29, 18, 7))
    return PendingApproval(
        session, host, identity, words, request_id, transcript, keys[:32], keys[32:64]
    )

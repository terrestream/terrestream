"""Test the approval handoff, progress UI and failure cleanup."""

import asyncio
import hashlib
import json
from threading import get_ident
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from homeassistant.data_entry_flow import FlowResultType

from custom_components.terrestream_local import approval
from custom_components.terrestream_local.approval import (
    ApprovalError,
    PendingApproval,
    _hex,
    _request,
    begin_approval,
)
from terrestream_local import Credentials
from terrestream_local.errors import AuthenticationError, TransportError

from .test_flow_coverage import UUID, config_entry, discovery

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.mark.parametrize("result_type", ["accepted", "declined", "offline"])
async def test_discovered_firmware_uses_progress_then_commits(hass, result_type):
    credentials = Credentials(UUID, "ab" * 32, "cd" * 32)
    finish = asyncio.Event()

    async def accept():
        await finish.wait()
        if result_type == "declined":
            raise ApprovalError("declined")
        if result_type == "offline":
            raise TransportError("offline")
        return credentials

    pending = SimpleNamespace(words="CEDAR LAKE FINCH", wait=accept)
    with (
        patch(
            "custom_components.terrestream_local.config_flow.begin_approval",
            return_value=pending,
        ),
        patch(
            "custom_components.terrestream_local.async_setup_entry", return_value=True
        ),
    ):
        flow = await hass.config_entries.flow.async_init(
            "terrestream_local",
            context={"source": "zeroconf"},
            data=discovery({"uuid": UUID, "approval": "1"}),
        )
        assert flow["step_id"] == "approval"
        assert "code" not in {str(k) for k in flow["data_schema"].schema}
        flow_id = flow["flow_id"]
        progress = await hass.config_entries.flow.async_configure(
            flow_id, {"host": "device.local"}
        )
        assert progress["type"] is FlowResultType.SHOW_PROGRESS
        assert progress["description_placeholders"] == {"words": "CEDAR LAKE FINCH"}
        assert hass.config_entries.async_entries("terrestream_local") == []
        finish.set()
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(flow_id)
        if result_type == "accepted":
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["data"]["pairing_method"] == "approval"
        else:
            expected = (
                "declined" if result_type == "declined" else "approval_unavailable"
            )
            assert result["errors"] == {"base": expected}
            assert hass.config_entries.async_entries("terrestream_local") == []


def _pending():
    return PendingApproval(
        None,
        "device.local",
        UUID,
        "CEDAR LAKE FINCH",
        b"i" * 16,
        b"t" * 32,
        b"m" * 32,
        b"e" * 32,
    )


@pytest.mark.parametrize(
    "fails", [None, "changed_device", "bad_tag", "transport", "cancel"]
)
async def test_wait_verifies_pin_and_cancels_on_failure(fails):
    pending = _pending()
    iv = b"n" * 12
    sealed = AESGCM(pending.encryption).encrypt(
        iv, b"p" * 32 + b"t" * 32, pending.transcript
    )
    response = {
        "status": "approved",
        "uuid": UUID,
        "iv": iv.hex(),
        "credentials": sealed.hex(),
    }
    if fails == "changed_device":
        response["uuid"] = "different"
    if fails == "bad_tag":
        response["credentials"] = (sealed[:-1] + bytes([sealed[-1] ^ 1])).hex()

    async def respond(_, operation):
        if operation == "cancel":
            return {"status": "cancelled"}
        if fails == "transport":
            raise TransportError("offline")
        if fails == "cancel":
            raise asyncio.CancelledError
        return response

    with (
        patch.object(
            PendingApproval, "_action", autospec=True, side_effect=respond
        ) as action,
        patch(
            "custom_components.terrestream_local.approval.Client", autospec=True
        ) as client,
        patch(
            "custom_components.terrestream_local.approval.asyncio.sleep",
            new=AsyncMock(),
        ),
    ):
        if fails is None:
            actual = await pending.wait()
            assert actual == Credentials(UUID, (b"p" * 32).hex(), (b"t" * 32).hex())
            client.return_value.identity.assert_awaited_once()
        else:
            error = {
                "changed_device": AuthenticationError,
                "bad_tag": AuthenticationError,
                "transport": TransportError,
                "cancel": asyncio.CancelledError,
            }[fails]
            with pytest.raises(error):
                await pending.wait()
            assert action.await_args.args[-1] == "cancel"
            client.return_value.identity.assert_not_awaited()


@pytest.mark.parametrize(
    "fault", [None, "wrong_uuid", "commit", "point", "busy", "encoding"]
)
async def test_pairing_commitment_and_transcript(hass, fault):
    key = ec.derive_private_key(47, ec.SECP256R1())
    public = key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    if fault == "point":
        public = b"\x04" + b"\x00" * 64
    nonce, request_id = b"n" * 32, b"i" * 16
    commit = transcript = keys = b""
    begins = 0
    loop_thread = get_ident()
    generate_key_pair = approval._generate_key_pair
    derive_keys = approval._derive_keys

    def generate_off_loop():
        assert get_ident() != loop_thread
        return generate_key_pair()

    def derive_off_loop(secret, peer_public, transcript):
        assert get_ident() != loop_thread
        return derive_keys(secret, peer_public, transcript)

    async def responder(_session, _host, data=None):
        nonlocal commit, transcript, keys, begins
        if data is None:
            return {"status": "ready", "version": 1, "uuid": UUID}
        if data["op"] == "begin":
            begins += 1
            if fault == "busy":
                return {"status": "busy"}
            commit = bytes.fromhex(data["commit"])
            body = (
                b"TS-R500 approval v1 device"
                + UUID.encode()
                + request_id
                + commit
                + public
                + nonce
            )
            return {
                "status": "committed",
                "id": request_id.hex(),
                "commit": "zz" * 32
                if fault == "encoding"
                else hashlib.sha256(body).hexdigest(),
            }
        assert data["op"] == "reveal"
        client_public, client_nonce = (
            bytes.fromhex(data["key"]),
            bytes.fromhex(data["nonce"]),
        )
        assert (
            hashlib.sha256(
                b"TS-R500 approval v1 client"
                + UUID.encode()
                + client_public
                + client_nonce
            ).digest()
            == commit
        )
        transcript = hashlib.sha256(
            b"TS-R500 approval v1 transcript"
            + UUID.encode()
            + request_id
            + client_public
            + client_nonce
            + public
            + nonce
        ).digest()
        shared = key.exchange(
            ec.ECDH(),
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), client_public),
        )
        keys = HKDF(
            hashes.SHA256(), 96, transcript, b"TS-R500 approval v1 keys"
        ).derive(shared)
        return {
            "status": "revealed",
            "key": public.hex(),
            "nonce": (b"x" * 32 if fault == "commit" else nonce).hex(),
        }

    with (
        patch.object(approval, "_generate_key_pair", generate_off_loop),
        patch.object(approval, "_derive_keys", derive_off_loop),
        patch.object(approval, "_request", side_effect=responder),
        patch(
            "custom_components.terrestream_local.approval.asyncio.sleep",
            new=AsyncMock(),
        ),
    ):
        expected = (
            "00000000-0000-0000-0000-000000000001" if fault == "wrong_uuid" else UUID
        )
        if fault is None:
            pending = await begin_approval(
                hass, MagicMock(spec=aiohttp.ClientSession), "device.local", expected
            )
            assert len(pending.words.split()) == 3 and pending.mac == keys[:32]
            assert (
                pending.encryption == keys[32:64] and pending.transcript == transcript
            )
        else:
            with pytest.raises((AuthenticationError, ApprovalError)):
                await begin_approval(
                    hass,
                    MagicMock(spec=aiohttp.ClientSession),
                    "device.local",
                    expected,
                )
        if fault == "busy":
            assert begins == 2


@pytest.mark.parametrize(
    ("status", "body", "length", "error"),
    [
        (200, b'{"status":"ready"}', None, None),
        (200, b"", None, ApprovalError),
        (200, b"[]", 2, ApprovalError),
        (200, b"x" * 769, None, ApprovalError),
        (200, b"", 769, ApprovalError),
        (302, b"", 0, ApprovalError),
        (503, b"", 0, TransportError),
    ],
)
async def test_response_is_bounded_and_redirects_are_disabled(
    status, body, length, error
):
    async def chunks(_):
        yield body

    session = MagicMock(spec=aiohttp.ClientSession)
    response = session.request.return_value.__aenter__.return_value
    response.status = status
    response.content_length = length
    response.content.iter_chunked = chunks
    if error:
        with pytest.raises(error):
            await _request(session, "device.local", {"op": "info"})
    else:
        assert await _request(session, "device.local", {"op": "info"}) == json.loads(
            body
        )
    assert session.request.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("value", ["00", "AA" * 16, None])
def test_rejects_noncanonical_binary_fields(value):
    with pytest.raises(ApprovalError):
        _hex(value, 16)


@pytest.mark.parametrize(
    "info",
    [
        {"status": "ready", "version": 2, "uuid": UUID},
        {"status": "ready", "version": 1, "uuid": "not a device ID"},
        {
            "status": "ready",
            "version": 1,
            "uuid": "ABCDEF01-2345-6789-ABCD-EF0123456789",
        },
    ],
)
async def test_probe_requires_expected_protocol_and_identity_shape(hass, info):
    with (
        patch(
            "custom_components.terrestream_local.approval._request", return_value=info
        ),
        pytest.raises(ApprovalError),
    ):
        await begin_approval(
            hass, MagicMock(spec=aiohttp.ClientSession), "device.local", None
        )


async def test_wait_retries_while_pending_and_cancels_on_deadline():
    pending = _pending()
    with (
        patch(
            "custom_components.terrestream_local.approval._request",
            side_effect=[
                {"status": "waiting"},
                TimeoutError(),
                TransportError("offline"),
            ],
        ) as send,
        patch(
            "custom_components.terrestream_local.approval.asyncio.sleep",
            new=AsyncMock(),
        ),
        pytest.raises(ApprovalError, match="expired"),
    ):
        await pending.wait()
    assert [call.args[-1]["op"] for call in send.await_args_list] == [
        "poll",
        "poll",
        "cancel",
    ]
    assert all(
        call.args[-1]["id"] == pending.request_id.hex() for call in send.await_args_list
    )


async def test_request_reports_transport_failure():
    session = MagicMock(spec=aiohttp.ClientSession)
    session.request.side_effect = TimeoutError
    with pytest.raises(TransportError):
        await _request(session, "device.local")


@pytest.mark.parametrize(
    "error", [ApprovalError("busy"), TransportError("unreachable")]
)
async def test_approval_reauth_preserves_device_and_reports_start_failure(hass, error):
    entry = config_entry()
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "pairing_method": "approval"}
    )
    with patch(
        "custom_components.terrestream_local.config_flow.begin_approval",
        side_effect=error,
    ) as begin:
        form = await hass.config_entries.flow.async_init(
            "terrestream_local",
            context={"source": "reauth", "entry_id": entry.entry_id},
            data=entry.data,
        )
        assert form["step_id"] == "approval"
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {"host": "device.local"}
        )
        assert result["errors"] == {
            "base": "busy"
            if isinstance(error, ApprovalError)
            else "approval_unavailable"
        }
        assert begin.await_args.args[0] is hass
        assert begin.await_args.args[-1] == entry.data["credentials"]["uuid"]


async def test_approval_does_not_start_without_selected_cloud_history(hass):
    flow = await hass.config_entries.flow.async_init(
        "terrestream_local", context={"source": "user"}
    )
    await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": "approval"}
    )
    with patch(
        "custom_components.terrestream_local.config_flow.begin_approval"
    ) as begin:
        result = await hass.config_entries.flow.async_configure(
            flow["flow_id"], {"host": "device.local", "legacy_source": "terrestream"}
        )
        begin.assert_not_awaited()
    assert result["errors"] == {"base": "select_cloud_device"}

import asyncio
import logging
from unittest.mock import AsyncMock

import pytest
from aiohttp import web

from spatius import (
    AgoraEgressConfig,
    AvatarSDKError,
    LiveKitEgressConfig,
    TRTCEgressConfig,
    TRTCTransportConfig,
    new_prism_session,
    new_spectrum_session,
)


CREDS = dict(sdk_app_id=7, user_id="user", user_sig=" sig! ")


@pytest.mark.parametrize("config", [TRTCEgressConfig, TRTCTransportConfig])
@pytest.mark.parametrize(
    ("overrides", "field"),
    [
        ({"sdk_app_id": 0}, "sdk_app_id"),
        ({"sdk_app_id": 2**32}, "sdk_app_id"),
        ({"sdk_app_id": True}, "sdk_app_id"),
        ({"user_id": ""}, "user_id"),
        ({"user_sig": " \t"}, "user_sig"),
        ({"user_sig": b"sensitive"}, "user_sig"),
        ({"room_id": -1}, "room_id"),
        ({"room_id": 2**32}, "room_id"),
        ({"room_id": 0}, "exactly one"),
        ({"str_room_id": "both"}, "exactly one"),
        ({"str_room_id": None}, "str_room_id"),
        ({"role": 0}, "role"),
        ({"role": 20.0}, "role"),
        ({"scene": 4}, "scene"),
        ({"scene": False}, "scene"),
        ({"private_map_key": b"sensitive"}, "private_map_key"),
    ],
)
def test_invalid_trtc_params(config, overrides, field):
    with pytest.raises(ValueError, match=field) as error:
        config(**(CREDS | {"room_id": 1} | overrides))
    assert "sensitive" not in str(error.value)


def test_trtc_rejects_wrong_model_or_competing_egress():
    egress = TRTCEgressConfig(**CREDS, room_id=1)
    with pytest.raises(TypeError, match="trtc_egress"):
        new_spectrum_session(trtc_egress=egress)
    with pytest.raises(TypeError, match="transport"):
        new_prism_session(transport=TRTCTransportConfig(**CREDS, room_id=1))
    for other in (
        dict(livekit_egress=LiveKitEgressConfig()),
        dict(agora_egress=AgoraEgressConfig()),
    ):
        with pytest.raises(ValueError, match="egress"):
            new_prism_session(trtc_egress=egress, **other)


@pytest.mark.parametrize("version", ["v2", "v3"])
@pytest.mark.parametrize(
    ("params", "wire_fields"),
    [
        (dict(room_id=42), b"\x28\x2a"),  # role and scene absent
        (
            dict(
                str_room_id="room",
                role=20,
                stream_id="stream",
                user_define_record_id="record",
                private_map_key="map-key",
                business_info="biz-info",
                scene=0,
            ),
            b"\x32\x04room\x38\x14\x42\x06stream\x4a\x06record\x52\x07map-key\x5a\x08biz-info\x60\x00",
        ),
        (dict(room_id=1, role=21, scene=3), b"\x28\x01\x38\x15\x60\x03"),
    ],
)
def test_trtc_start_sends_typed_params_without_logging_secrets(
    version, params, wire_fields, caplog
):
    secrets = (CREDS["user_sig"], "map-key", "biz-info")
    received = []

    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        received.append(await ws.receive_bytes())
        # ServerConfirmSession(connection_id="ok") has the same envelope in V2/V3.
        await ws.send_bytes(bytes.fromhex("08021a040a026f6b"))
        await ws.receive()
        return ws

    async def handshake():
        app = web.Application()
        app.router.add_get(f"/{version}/driveningress/websocket", websocket)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            options = (
                dict(trtc_egress=TRTCEgressConfig(**CREDS, **params))
                if version == "v2"
                else dict(
                    transport=TRTCTransportConfig(**CREDS, **params)
                )
            )
            factory = new_prism_session if version == "v2" else new_spectrum_session
            session = factory(
                region="us-west", app_id="app", avatar_id="avatar", **options
            )
            config = session.config
            assert all(secret not in repr(config) for secret in secrets)
            assert config.ingress_endpoint_url.endswith(f"/{version}/driveningress")
            config.ingress_endpoint_url = (
                f"ws://127.0.0.1:{runner.addresses[0][1]}/{version}/driveningress"
            )
            session._session_token = "test"
            try:
                assert await session.start() == "ok"
                attributes = session._telemetry_trace_attributes()
                assert attributes["egress_type"] == "trtc"
                assert all(secret not in repr(attributes) for secret in secrets)
            finally:
                await session.close()
        finally:
            await runner.cleanup()

    with caplog.at_level(logging.DEBUG):
        asyncio.run(handshake())
    # Check literal tags independently of our generated descriptors. These test
    # envelopes all fit a single-byte protobuf length prefix.
    trtc = b"\x10\x07\x1a\x04user\x22\x06 sig! " + wire_fields
    if version == "v2":  # egress_type(5)=3, trtc_egress(9)
        output = b"\x28\x03\x4a" + bytes([len(trtc)]) + trtc
    else:  # transport(3).trtc(4)
        output = b"\x1a" + bytes([len(trtc) + 2, 0x22, len(trtc)]) + trtc
    configure = bytes.fromhex("08807d") + output
    assert received == [b"\x08\x01\x12" + bytes([len(configure)]) + configure]
    assert all(secret not in caplog.text for secret in secrets)
    assert "> BINARY" not in caplog.text  # websockets dumps frames in hex


@pytest.mark.parametrize("config", [TRTCEgressConfig, TRTCTransportConfig])
def test_trtc_server_rejections_do_not_echo_secrets(config):
    params = config(
        **CREDS, room_id=1, private_map_key="map-key", business_info="biz-info"
    )
    options = (
        dict(trtc_egress=params)
        if config is TRTCEgressConfig
        else dict(transport=params)
    )
    errors = []
    factory = new_prism_session if config is TRTCEgressConfig else new_spectrum_session
    session = factory(on_error=errors.append, **options)
    msg = session._wire.Message(type=session._wire.MESSAGE_SERVER_ERROR)
    msg.server_error.message = "unsupported business_info: biz-info; map-key; sig! "
    payload = msg.SerializeToString()
    session._connection = AsyncMock()
    session._connection.recv.return_value = payload
    with pytest.raises(AvatarSDKError) as rejection:
        asyncio.run(session._await_server_confirm_session())
    asyncio.run(session._handle_binary_message(payload))
    assert len(errors) == 1
    for error in (rejection.value, errors[0]):
        assert "unsupported business_info" in str(error)
        for secret in ("sig!", "map-key", "biz-info"):
            assert secret not in str(error)
            assert secret not in error.server_detail

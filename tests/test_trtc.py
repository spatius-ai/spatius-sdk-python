import asyncio
import logging

import pytest
from aiohttp import web

from spatius import (
    AgoraEgressConfig,
    LiveKitEgressConfig,
    TRTCEgressConfig,
    TRTCTransportConfig,
    new_avatar_session,
)


@pytest.mark.parametrize("config", [TRTCEgressConfig, TRTCTransportConfig])
@pytest.mark.parametrize("invalid", [None, b"secret", "", " \t"])
def test_room_session_requires_a_nonblank_string(config, invalid):
    with pytest.raises(ValueError, match="^room_session must be a nonblank string$"):
        config(room_session=invalid)


def test_trtc_rejects_wrong_model_or_competing_egress():
    egress = TRTCEgressConfig(room_session="test")
    with pytest.raises(ValueError, match="prism"):
        new_avatar_session(model="spectrum", trtc_egress=egress)
    with pytest.raises(ValueError, match="spectrum"):
        new_avatar_session(transport=TRTCTransportConfig(room_session="test"))
    for other in (
        dict(livekit_egress=LiveKitEgressConfig()),
        dict(agora_egress=AgoraEgressConfig()),
    ):
        with pytest.raises(ValueError, match="egress"):
            new_avatar_session(trtc_egress=egress, **other)


# Literal backend wire tags: V2 egress_type(5)=3, trtc_egress(9);
# V3 transport(3).trtc(4). In both versions the credential is field 1.
@pytest.mark.parametrize(
    ("version", "prefix"),
    [
        ("v2", "0801121008807d28034a090a07"),
        ("v3", "0801121008807d1a0b22090a07"),
    ],
)
def test_trtc_start_sends_opaque_room_session_without_logging_it(
    version, prefix, caplog
):
    room_session = " s/+== "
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
                dict(trtc_egress=TRTCEgressConfig(room_session))
                if version == "v2"
                else dict(model="spectrum", transport=TRTCTransportConfig(room_session))
            )
            session = new_avatar_session(
                region="us-west", app_id="app", avatar_id="avatar", **options
            )
            config = session.config
            assert room_session not in repr(config)
            assert config.ingress_endpoint_url.endswith(f"/{version}/driveningress")
            config.ingress_endpoint_url = (
                f"ws://127.0.0.1:{runner.addresses[0][1]}/{version}/driveningress"
            )
            session._session_token = "test"
            try:
                assert await session.start() == "ok"
                attributes = session._telemetry_trace_attributes()
                assert attributes["egress_type"] == "trtc"
                assert room_session not in repr(attributes)
            finally:
                await session.close()
        finally:
            await runner.cleanup()

    with caplog.at_level(logging.DEBUG):
        asyncio.run(handshake())
    assert received == [bytes.fromhex(prefix) + room_session.encode()]
    assert room_session not in caplog.text
    assert "> BINARY" not in caplog.text  # websockets dumps frames in hex

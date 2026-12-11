import asyncio
from contextlib import AsyncExitStack
import unittest

from aiohttp import web
from spatius import (
    AgoraEgressConfig,
    LiveKitTransportConfig,
    new_prism_session,
    new_spectrum_session,
    prewarm,
)
from spatius.proto.generated import message_pb2 as prism
from spatius.proto.generated.spectrum import spectrum_pb2 as spectrum


class TestModel(unittest.IsolatedAsyncioTestCase):
    async def test_two_models_share_one_process(self):
        packets = {prism: [], spectrum: []}
        interrupts = {prism: asyncio.Queue(), spectrum: asyncio.Queue()}
        lookups = []
        replies = {}

        async def token(request):
            return web.json_response({"sessionToken": "token"})

        async def detail(request):
            lookups.append(request.match_info["avatar"])
            return web.json_response(
                {"availableEmotions": ["calm"], "defaultEmotion": "calm"}
            )

        async def websocket(request):
            self.assertEqual(request.query.getall("route"), ["alpha", "beta"])
            wire = prism if request.match_info["version"] == "v2" else spectrum
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            async for packet in ws:
                msg = wire.Message.FromString(packet.data)
                event = msg.WhichOneof("data")
                packets[wire].append(
                    (msg.type, getattr(getattr(msg, event), "req_id", ""))
                )
                if event == "client_configure_session":
                    reply = wire.Message(type=wire.MESSAGE_SERVER_CONFIRM_SESSION)
                    reply.server_confirm_session.connection_id = wire.DESCRIPTOR.package
                    await ws.send_bytes(reply.SerializeToString())
                elif event == "client_audio_input" and wire is prism:
                    reply = prism.Message(type=prism.MESSAGE_SERVER_RESPONSE_ANIMATION)
                    frame = reply.server_response_animation
                    frame.req_id = msg.client_audio_input.req_id
                    frame.end = True
                    raw = reply.SerializeToString() + bytes([120, 1])
                    replies[frame.req_id] = raw
                    await ws.send_bytes(raw)
                elif event == "client_interrupt":
                    req_id = msg.client_interrupt.req_id
                    interrupts[wire].put_nowait(req_id)
                    if wire is prism:
                        await ws.send_bytes(replies[req_id])
            return ws

        app = web.Application()
        app.router.add_post("/session-tokens", token)
        app.router.add_get("/v3/avatar/{avatar}", detail)
        app.router.add_get("/{version}/driveningress/websocket", websocket)
        server = web.AppRunner(app)
        await server.setup()
        self.addAsyncCleanup(server.cleanup)
        site = web.TCPSite(server, "127.0.0.1", 0)
        await site.start()
        origin = f"http://127.0.0.1:{server.addresses[0][1]}"
        async with AsyncExitStack() as stack:
            sessions = {}
            received = asyncio.Queue()
            for version, wire in (("v2", prism), ("v3", spectrum)):
                options = dict(
                    api_key="key",
                    app_id="app",
                    avatar_id=version,
                    console_endpoint_url=origin,
                    ingress_endpoint_url=f"{origin}/{version}/driveningress/?route=alpha&route=beta",
                )
                if wire is prism:
                    session = new_prism_session(
                        **options,
                        transport_frames=lambda data, end: received.put_nowait((data, end)),
                    )
                else:
                    session = new_spectrum_session(
                        **options,
                        transport=LiveKitTransportConfig(url="wss://rtc.invalid", token="token"),
                    )
                await stack.enter_async_context(session)
                sessions[wire] = session
                self.assertEqual(lookups, ["v3"] if wire is spectrum else [])
            for _ in range(2):
                for wire, session in sessions.items():
                    req_id = await session.send_audio(b"\x01\x00", end=True)
                    if wire is prism:
                        frame = await asyncio.wait_for(received.get(), 2)
                        self.assertEqual(frame, (replies[req_id], True))
                    self.assertEqual(await session.interrupt(), req_id)
                    self.assertEqual(
                        await asyncio.wait_for(interrupts[wire].get(), 2), req_id
                    )
                    if wire is prism:
                        self.assertEqual(
                            await asyncio.wait_for(received.get(), 2),
                            (replies[req_id], True),
                        )
                    expected = [(3, req_id), (7 if wire is prism else 6, req_id)]
                    if wire is spectrum:
                        expected.insert(0, (10, req_id))
                    self.assertEqual(packets[wire][-len(expected) :], expected)
            self.assertEqual(lookups, ["v3"])

    async def test_model_selection(self):
        transport = LiveKitTransportConfig(url="wss://rtc.invalid", token="token")
        with self.assertRaisesRegex(TypeError, "transport"):
            new_prism_session(transport=transport)
        with self.assertRaisesRegex(TypeError, "agora_egress"):
            new_spectrum_session(transport=transport, agora_egress=AgoraEgressConfig())
        prism_session = new_prism_session(region="us-west")
        spectrum_session = new_spectrum_session(region="us-west", transport=transport)
        for name in (
            "user_speak_start",
            "user_speak_end",
            "begin_reply",
            "get_avatar_detail",
        ):
            self.assertFalse(hasattr(prism_session, name))
            self.assertTrue(hasattr(spectrum_session, name))
        for session, version in ((prism_session, "v2"), (spectrum_session, "v3")):
            config = session.config
            result = await prewarm(
                model=config.model, app_id="app", region="us-west", warm_tls=False
            )
            self.assertEqual(result.ingress_endpoint_url, config.ingress_endpoint_url)
            self.assertTrue(
                result.ingress_endpoint_url.endswith(f"/{version}/driveningress")
            )

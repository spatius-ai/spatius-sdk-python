import asyncio
from contextlib import AsyncExitStack
import unittest

from aiohttp import web
from spatius import (
    AgoraEgressConfig,
    LiveKitTransportConfig,
    SessionConfig,
    new_avatar_session,
    prewarm,
)
from spatius.proto.generated import message_pb2 as prism
from spatius.proto.generated.spectrum import spectrum_pb2 as spectrum


class TestModel(unittest.IsolatedAsyncioTestCase):
    async def test_two_models_share_one_process(self):
        packets = {prism: [], spectrum: []}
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
                elif event == "client_audio_input":
                    reply = wire.Message(type=5)
                    frame = (
                        reply.server_response_animation
                        if wire is prism
                        else reply.server_response_motion
                    )
                    frame.req_id = msg.client_audio_input.req_id
                    frame.end = True
                    raw = reply.SerializeToString() + bytes([120, 1])
                    replies[frame.req_id] = raw
                    await ws.send_bytes(raw)
                elif event == "client_interrupt":
                    await ws.send_bytes(replies[msg.client_interrupt.req_id])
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
            for version, wire in (("v2", prism), ("v3", spectrum)):
                received = asyncio.Queue()
                options = {"model": "spectrum"} if wire is spectrum else {}
                session = new_avatar_session(
                    **options,
                    api_key="key",
                    app_id="app",
                    avatar_id=version,
                    console_endpoint_url=origin,
                    ingress_endpoint_url=f"{origin}/{version}/driveningress/?route=alpha&route=beta",
                    transport_frames=lambda data, end, q=received: q.put_nowait(
                        (data, end)
                    ),
                )
                await stack.enter_async_context(session)
                sessions[wire] = session, received
                self.assertEqual(lookups, ["v3"] if wire is spectrum else [])
            for _ in range(2):
                for wire, (session, received) in sessions.items():
                    req_id = await session.send_audio(b"\x01\x00", end=True)
                    frame = await asyncio.wait_for(received.get(), 2)
                    self.assertEqual(frame, (replies[req_id], True))
                    self.assertEqual(await session.interrupt(), req_id)
                    await asyncio.wait_for(received.get(), 2)
                    expected = [(3, req_id), (7 if wire is prism else 6, req_id)]
                    if wire is spectrum:
                        expected.insert(0, (10, req_id))
                    self.assertEqual(packets[wire][-len(expected) :], expected)
            self.assertEqual(lookups, ["v3"])

    async def test_model_selection(self):
        with self.assertRaisesRegex(ValueError, "Unknown avatar model"):
            new_avatar_session(model="typo")
        with self.assertRaisesRegex(ValueError, "spectrum"):
            new_avatar_session(
                transport=LiveKitTransportConfig(url="wss://rtc.invalid", token="token")
            )
        with self.assertRaisesRegex(ValueError, "prism"):
            new_avatar_session(model="spectrum", agora_egress=AgoraEgressConfig())
        session = new_avatar_session()
        self.assertEqual(session.config.model, "prism")
        for call in (
            session.user_speak_start(),
            session.user_speak_end(),
            session.set_expression("happy"),
            session.get_avatar_detail(),
        ):
            with self.assertRaisesRegex(ValueError, "spectrum"):
                await call
        for model, version in (("prism", "v2"), ("spectrum", "v3")):
            config = SessionConfig(model=model, region="us-west")
            result = await prewarm(
                model=model, app_id="app", region="us-west", warm_tls=False
            )
            self.assertEqual(result.ingress_endpoint_url, config.ingress_endpoint_url)
            self.assertTrue(
                result.ingress_endpoint_url.endswith(f"/{version}/driveningress")
            )

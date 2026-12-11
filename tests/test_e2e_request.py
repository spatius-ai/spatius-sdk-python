import asyncio
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from spatius import (
    AudioFormat,
    OggOpusEncoderConfig,
    SessionTokenError,
    new_prism_session,
)
from spatius.proto.generated import message_pb2


def _require_env(*names: str) -> dict[str, str]:
    values: dict[str, str] = {}
    missing: list[str] = []
    for name in names:
        value = os.getenv(name, "").strip()
        if not value:
            missing.append(name)
        else:
            values[name] = value
    if missing:
        raise unittest.SkipTest("Missing required e2e env vars: " + ", ".join(missing))
    return values


def _endpoint_kwargs() -> dict[str, str]:
    return {
        "region": os.getenv("SPATIUS_E2E_REGION", "us-west").strip() or "us-west",
        "console_endpoint_url": os.getenv("SPATIUS_E2E_CONSOLE_ENDPOINT", "").strip(),
        "ingress_endpoint_url": os.getenv("SPATIUS_E2E_INGRESS_ENDPOINT", "").strip(),
    }


class _AnimationCollector:
    def __init__(self):
        self.frames: list[tuple[message_pb2.Message, bool]] = []
        self.last = False
        self.error: Exception | None = None
        self._done = asyncio.Event()

    def on_frame(self, payload: bytes, is_last: bool) -> None:
        envelope = message_pb2.Message()
        envelope.ParseFromString(payload)
        self.frames.append((envelope, is_last))
        if is_last:
            self.last = True
            self.finish(None)

    def on_error(self, error: Exception) -> None:
        self.finish(error)

    def on_close(self) -> None:
        if not self.last and not self.error:
            self.finish(Exception("Session closed before final animation frame"))
        else:
            self.finish(None)

    def finish(self, error: Exception | None) -> None:
        if error is not None and self.error is None:
            self.error = error
        self._done.set()

    async def wait(self, timeout: float) -> None:
        try:
            await asyncio.wait_for(self._done.wait(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise TimeoutError("Timed out waiting for animation frames") from exc

        if self.error is not None:
            raise self.error


@unittest.skipUnless(
    os.getenv("SPATIUS_RUN_E2E") == "1",
    "Set SPATIUS_RUN_E2E=1 to run end-to-end network tests",
)
class TestE2ERequest(unittest.IsolatedAsyncioTestCase):
    async def test_prism_send_audio_receives_animation_frames(self):
        env = _require_env(
            "SPATIUS_E2E_API_KEY",
            "SPATIUS_E2E_APP_ID",
            "SPATIUS_E2E_AVATAR_ID",
        )

        audio_format = AudioFormat(
            os.getenv("SPATIUS_E2E_AUDIO_FORMAT", AudioFormat.PCM_S16LE.value)
            .strip()
            .lower()
        )
        use_internal_ogg_opus_encoder = _env_flag(
            "SPATIUS_E2E_USE_INTERNAL_OGG_OPUS_ENCODER"
        )
        sample_rate = int(
            os.getenv(
                "SPATIUS_E2E_SAMPLE_RATE",
                (
                    "16000"
                    if audio_format == AudioFormat.OGG_OPUS
                    and use_internal_ogg_opus_encoder
                    else "24000"
                    if audio_format == AudioFormat.OGG_OPUS
                    else "16000"
                ),
            )
        )
        bitrate = int(os.getenv("SPATIUS_E2E_BITRATE", "32000"))
        timeout_seconds = float(os.getenv("SPATIUS_E2E_TIMEOUT_SECONDS", "45"))
        chunk_size = int(os.getenv("SPATIUS_E2E_CHUNK_SIZE", "4096"))
        self.assertGreater(chunk_size, 0)
        audio_path = Path(
            os.getenv(
                "SPATIUS_E2E_AUDIO_PATH",
                "tests/fixtures/audio/audio_16000.pcm"
                if audio_format == AudioFormat.PCM_S16LE
                or use_internal_ogg_opus_encoder
                else "audio.ogg",
            )
        )
        if not audio_path.is_absolute():
            audio_path = Path(__file__).resolve().parents[1] / audio_path

        if not audio_path.exists():
            raise unittest.SkipTest(f"E2E audio file not found: {audio_path}")

        audio_bytes = audio_path.read_bytes()
        collector = _AnimationCollector()
        session = new_prism_session(
            api_key=env["SPATIUS_E2E_API_KEY"],
            app_id=env["SPATIUS_E2E_APP_ID"],
            **_endpoint_kwargs(),
            avatar_id=env["SPATIUS_E2E_AVATAR_ID"],
            expire_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            sample_rate=sample_rate,
            bitrate=bitrate,
            audio_format=audio_format,
            ogg_opus_encoder=(
                OggOpusEncoderConfig()
                if audio_format == AudioFormat.OGG_OPUS
                and use_internal_ogg_opus_encoder
                else None
            ),
            transport_frames=collector.on_frame,
            on_error=collector.on_error,
            on_close=collector.on_close,
        )

        try:
            await session.init()
            connection_id = await session.start()
        except SessionTokenError as exc:
            raise AssertionError(
                "Expected valid e2e credentials, but session token creation failed"
            ) from exc

        try:
            req_id = await self._send_audio_for_format(
                session, audio_bytes, audio_format, chunk_size
            )
            await collector.wait(timeout=timeout_seconds)
        finally:
            await session.close()

        self.assertGreater(len(collector.frames), 0)
        self.assertTrue(collector.last)
        for envelope, is_last in collector.frames:
            self.assertEqual(envelope.type, message_pb2.MESSAGE_SERVER_RESPONSE_ANIMATION)
            self.assertEqual(envelope.WhichOneof("data"), "server_response_animation")
            animation = envelope.server_response_animation
            self.assertEqual(animation.req_id, req_id)
            self.assertEqual(animation.connection_id, connection_id)
            self.assertEqual(animation.end, is_last)
        self.assertTrue(collector.frames[-1][1])

    async def _send_audio_for_format(
        self,
        session,
        audio_bytes: bytes,
        audio_format: AudioFormat,
        chunk_size: int,
    ) -> str:
        req_id = ""
        for offset in range(0, len(audio_bytes), chunk_size):
            req_id = await session.send_audio(
                audio_bytes[offset : offset + chunk_size],
                end=(
                    audio_format == AudioFormat.PCM_S16LE
                    and offset + chunk_size >= len(audio_bytes)
                ),
            )
        if audio_format == AudioFormat.OGG_OPUS or not audio_bytes:
            return await session.send_audio(b"", end=True)
        return req_id


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "y", "on"}

from datetime import datetime, timezone
import warnings

import pytest

import spatius
from spatius import (
    AgoraEgressConfig,
    AgoraTransportConfig,
    LiveKitTransportConfig,
    SpectrumSessionConfig,
    new_prism_session,
    new_spectrum_session,
)


def test_only_prism_legacy_output_warns():
    with pytest.warns(
        DeprecationWarning,
        match=r"WebSocket frame output.*2\.0\.0.*LiveKit, Agora, or TRTC",
    ):
        new_prism_session()
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        new_prism_session(agora_egress=AgoraEgressConfig(channel_name="room"))
        new_spectrum_session(
            transport=LiveKitTransportConfig(url="wss://rtc.example.com", token="token")
        )


@pytest.mark.parametrize("factory", [SpectrumSessionConfig, new_spectrum_session])
def test_spectrum_requires_keyword_rtc_transport_and_has_no_frame_callback(factory):
    transport = LiveKitTransportConfig(url="wss://rtc.example.com", token="token")
    with pytest.raises(TypeError, match="transport"):
        factory()
    with pytest.raises(TypeError):
        factory(transport)
    with pytest.raises((ValueError, TypeError), match="transport"):
        factory(transport=None)
    with pytest.raises(TypeError, match="transport_frames"):
        factory(transport=transport, transport_frames=lambda *_: None)
    assert not hasattr(spatius, "WebSocketTransportConfig")


def test_explicit_ingress_url_is_preserved():
    config = SpectrumSessionConfig(
        region="us-west",
        ingress_endpoint_url="ws://localhost/session",
        transport=LiveKitTransportConfig(url="wss://rtc.example.com", token="token"),
    )
    assert config.ingress_endpoint_url == "ws://localhost/session"


def test_factory_passes_transport_and_keeps_encoder_bitrate_local():
    transport = AgoraTransportConfig(channel_name="room", token="test-token", uid=123)
    session = new_spectrum_session(
        transport=transport,
        sample_rate=24000,
        bitrate=32000,
        expire_at=datetime(2030, 1, 1, tzinfo=timezone.utc),
    )
    assert session.config.transport is transport
    assert session.config.sample_rate == 24000
    assert session.config.bitrate == 32000


def test_unsupported_transport_is_rejected():
    with pytest.raises(ValueError, match="transport"):
        SpectrumSessionConfig(transport="livekit")


@pytest.mark.parametrize("scheme", ["ws", "wss", "http", "https"])
def test_livekit_accepts_server_url_schemes_and_copies_attributes(scheme):
    attributes = {"role": "avatar", "old": ""}
    config = LiveKitTransportConfig(
        url=f"{scheme}://rtc.example.com",
        token="secret-token",
        idle_timeout=60,
        agent_identity="agent",
        extra_attributes=attributes,
    )
    attributes["role"] = "changed"
    assert config.extra_attributes == {"role": "avatar", "old": ""}
    assert config.agent_identity == "agent"
    assert "secret-token" not in repr(config)


@pytest.mark.parametrize(
    "overrides",
    [
        {"url": ""},
        {"url": "ftp://rtc.example.com"},
        {"url": "rtc.example.com"},
        {"url": "wss://"},
        {"url": "wss://rtc.example.com:bad"},
        {"url": "wss://rtc.example.com/ whitespace"},
        {"token": ""},
        {"token": None},
        {"idle_timeout": -1},
        {"idle_timeout": 2**31},
        {"idle_timeout": True},
        {"idle_timeout": 1.5},
        {"agent_identity": None},
        {"extra_attributes": {"key": 1}},
        {"extra_attributes": {1: "value"}},
        {"extra_attributes": None},
    ],
)
def test_livekit_rejects_invalid_configuration(overrides):
    args = {"url": "wss://rtc.example.com", "token": "test-token"}
    args.update(overrides)
    with pytest.raises(ValueError):
        LiveKitTransportConfig(**args)


@pytest.mark.parametrize("uid", [1, 123, 2**32 - 1])
def test_agora_accepts_explicit_numeric_uid(uid):
    config = AgoraTransportConfig(channel_name="room", token="secret-token", uid=uid)
    assert config.uid == uid
    assert "secret-token" not in repr(config)


def test_agora_requires_explicit_uid():
    with pytest.raises(TypeError, match="uid"):
        AgoraTransportConfig(channel_name="room", token="test-token")


@pytest.mark.parametrize("uid", [0, -1, 2**32, True, 1.5, "123", None])
def test_agora_rejects_invalid_uid(uid):
    with pytest.raises(ValueError, match="uid"):
        AgoraTransportConfig(channel_name="room", token="test-token", uid=uid)


@pytest.mark.parametrize("overrides", [{"channel_name": ""}, {"token": ""}])
def test_agora_requires_channel_and_token(overrides):
    args = {"channel_name": "room", "token": "test-token", "uid": 123}
    args.update(overrides)
    with pytest.raises(ValueError):
        AgoraTransportConfig(**args)

"""Configuration options and factory for avatar sessions."""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from functools import wraps
from typing import Callable, Optional, TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from .avatar_session import PrismSession, SpectrumSession


DEFAULT_REGION = "us-west"
CN_REGION_PREFIX = "cn-"

# Sentinel meaning "let the global bootstrap API schedule the ingress region".
# This is the default when the user does not pin a region; it is not a usable
# region by itself and is resolved in ``session.init()``.
DEFAULT_REGION_REQUEST = "auto"

# Default session-token lifetime applied by ``new_prism_session()`` when the
# caller does not pass ``expire_at``.
DEFAULT_SESSION_TOKEN_TTL = timedelta(hours=1)


class AudioFormat(str, Enum):
    """
    Audio input format negotiated with the avatar service.

    Values:
        PCM_S16LE: Raw mono 16-bit little-endian PCM bytes.
        OGG_OPUS: One continuous mono Ogg Opus stream per request ID.
    """

    PCM_S16LE = "pcm_s16le"
    OGG_OPUS = "ogg_opus"


@dataclass
class OggOpusEncoderConfig:
    """
    Settings for the optional client-side PCM to Ogg Opus encoder.

    Pass this to ``new_prism_session(ogg_opus_encoder=...)`` together with
    ``audio_format=AudioFormat.OGG_OPUS`` when callers provide raw PCM input but the
    session should send Ogg Opus to the service.

    Attributes:
        frame_duration_ms: Opus frame duration in milliseconds. Supported values are
            10, 20, 40, and 60.
        application: Opus encoder application mode. Defaults to ``voip``. Supported
            values are ``audio``, ``voip``, and ``restricted_lowdelay``.
    """

    frame_duration_ms: int = 20
    application: str = "voip"


@dataclass
class LiveKitEgressConfig:
    """
    Configuration for streaming to a LiveKit room.

    When set on a SessionConfig, audio and animation data are streamed to a LiveKit room
    via the egress service instead of being returned through the WebSocket connection.

    Attributes:
        url: LiveKit server URL (e.g., wss://livekit.example.com).
        api_key: Deprecated LiveKit API key. Optional when api_token is provided.
        api_secret: Deprecated LiveKit API secret. Optional when api_token is provided.
        api_token: Pre-generated LiveKit access token. Preferred over api_key and
            api_secret when provided.
        room_name: LiveKit room name to join.
        publisher_id: Publisher identity in the room.
        extra_attributes: Additional key-value attributes for the LiveKit participant.
        idle_timeout: Idle timeout in seconds for egress connection auto-close. 0 means
            use server defaults.
    """

    url: str = ""
    # deprecated
    api_key: str = field(default="", repr=False)
    # deprecated
    api_secret: str = field(default="", repr=False)
    api_token: str = field(default="", repr=False)
    room_name: str = ""
    publisher_id: str = ""
    extra_attributes: dict[str, str] = field(default_factory=dict)
    idle_timeout: int = 0

    def __post_init__(self) -> None:
        if self.api_key or self.api_secret:
            warnings.warn(
                "LiveKitEgressConfig.api_key and LiveKitEgressConfig.api_secret are "
                "deprecated and will be removed in a future release; use api_token "
                "instead.",
                FutureWarning,
                stacklevel=2,
            )


@dataclass
class AgoraEgressConfig:
    """
    Configuration for streaming to an Agora channel.

    When set on a SessionConfig, audio and animation data are streamed to an Agora channel
    via the egress service instead of being returned through the WebSocket connection.

    Attributes:
        channel_name: Agora channel name to join.
        token: Agora token for authentication (optional for testing).
        uid: Publisher UID in the channel (0 for auto-assign).
        publisher_id: Publisher identity/name.
    """

    channel_name: str = ""
    token: str = field(default="", repr=False)
    uid: int = 0
    publisher_id: str = ""


def _require_nonempty_string(name: str, value: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{name} must be a nonempty string")


@dataclass(frozen=True)
class _TRTCParams:
    sdk_app_id: int
    user_id: str
    user_sig: str = field(repr=False)
    room_id: int = 0
    str_room_id: str = ""
    role: Optional[int] = None  # 20: anchor; 21: audience
    stream_id: str = ""
    user_define_record_id: str = ""
    private_map_key: str = field(default="", repr=False)
    business_info: str = field(default="", repr=False)
    scene: Optional[int] = None  # 0: VideoCall; 1: Live; 2: AudioCall; 3: VoiceChatRoom

    def __post_init__(self) -> None:
        for name, minimum in (("sdk_app_id", 1), ("room_id", 0)):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not minimum <= value < 2**32
            ):
                raise ValueError(
                    f"{name} must be an integer from {minimum} to 4294967295"
                )
        for name in ("user_id", "user_sig"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a nonblank string")
        for name in (
            "str_room_id",
            "stream_id",
            "user_define_record_id",
            "private_map_key",
            "business_info",
        ):
            if not isinstance(getattr(self, name), str):
                raise ValueError(f"{name} must be a string")
        if bool(self.room_id) == bool(self.str_room_id):
            raise ValueError("set exactly one of room_id and str_room_id")
        for name, allowed in (("role", (20, 21)), ("scene", (0, 1, 2, 3))):
            value = getattr(self, name)
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int)
                or value not in allowed
            ):
                raise ValueError(f"{name} must be one of {allowed}")


@dataclass(frozen=True)
class TRTCEgressConfig(_TRTCParams):
    """Publish Prism output to a TRTC room identified by room_id or str_room_id."""


@dataclass
class LiveKitTransportConfig:
    """Publish audio and motion to a LiveKit room authorized by ``token``.

    The token supplies the room and publisher identity. ``extra_attributes``
    update the participant after joining, requiring the token's
    ``canUpdateOwnMetadata`` permission. Empty attribute values remove keys.
    ``agent_identity`` identifies the source agent receiving playback callbacks.
    A zero ``idle_timeout`` uses the server default.
    """

    url: str
    token: str = field(repr=False)
    idle_timeout: int = 0
    agent_identity: str = ""
    extra_attributes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _require_nonempty_string("url", self.url)
        try:
            parsed = urlsplit(self.url)
            valid_url = parsed.scheme in {"ws", "wss", "http", "https"} and bool(
                parsed.hostname
            )
            parsed.port
        except ValueError:
            valid_url = False
        if not valid_url or any(character.isspace() for character in self.url):
            raise ValueError("url must be an absolute ws, wss, http, or https URL")
        _require_nonempty_string("token", self.token)
        if (
            isinstance(self.idle_timeout, bool)
            or not isinstance(self.idle_timeout, int)
            or not 0 <= self.idle_timeout <= 2**31 - 1
        ):
            raise ValueError("idle_timeout must be an integer from 0 to 2147483647")
        if not isinstance(self.agent_identity, str):
            raise ValueError("agent_identity must be a string")
        if not isinstance(self.extra_attributes, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in self.extra_attributes.items()
        ):
            raise ValueError("extra_attributes must map strings to strings")
        self.extra_attributes = dict(self.extra_attributes)


@dataclass
class AgoraTransportConfig:
    """Publish audio and motion to an Agora channel using a numeric UID.

    ``uid`` must be from 1 through 4294967295. The token must authorize the selected
    channel and UID.
    """

    channel_name: str
    token: str = field(repr=False)
    uid: int

    def __post_init__(self) -> None:
        _require_nonempty_string("channel_name", self.channel_name)
        _require_nonempty_string("token", self.token)
        if (
            isinstance(self.uid, bool)
            or not isinstance(self.uid, int)
            or not 1 <= self.uid <= 2**32 - 1
        ):
            raise ValueError("uid must be an integer from 1 to 4294967295")


@dataclass(frozen=True)
class TRTCTransportConfig(_TRTCParams):
    """Publish Spectrum output to a TRTC room identified by room_id or str_room_id."""


TransportConfig = LiveKitTransportConfig | AgoraTransportConfig | TRTCTransportConfig


def _endpoint_domain_for_region(region: str) -> str:
    if region.startswith(CN_REGION_PREFIX):
        return "spatialwalk.top"
    return "spatius.ai"


def _console_endpoint_url_for_region(region: str) -> str:
    return f"https://console.{region}.{_endpoint_domain_for_region(region)}/v1/console"


def _ingress_endpoint_url_for_region(region: str, model: str) -> str:
    version = "v3" if model == "spectrum" else "v2"
    return f"wss://api.{region}.{_endpoint_domain_for_region(region)}/{version}/driveningress"


@dataclass
class _SessionConfig:
    """
    Complete configuration for an ``AvatarSession``.

    Most users should create this indirectly with ``new_prism_session()``. Direct
    construction is still useful for advanced tests or dependency injection. If explicit
    endpoint URLs are omitted, ``region`` composes Spatius production endpoints.

    Attributes:
        avatar_id: The avatar identifier for the session.
        api_key: The API key for authentication.
        app_id: The application identifier.
        use_query_auth: If true, send app/session credentials as URL query params (web-style
            auth). If false (default), send them as headers (mobile-style auth).
        expire_at: Expiration time for the session.
        sample_rate: Audio sample rate in Hz (default: 16000).
        bitrate: Target bitrate for the optional local Ogg Opus encoder. This setting
            is not sent to the service. For PCM this may be 0.
        audio_format: Session audio input format. PCM remains the default for backward
            compatibility. Use OGG_OPUS when streaming one continuous Ogg Opus stream per
            request ID.
        ogg_opus_encoder: Optional client-side encoder settings. When set together with
            ``audio_format=AudioFormat.OGG_OPUS``, ``send_audio()`` accepts raw PCM input
            and the SDK encodes it to continuous Ogg Opus before sending.
        on_encoded_audio: Optional callback invoked when internal Ogg Opus encoding
            finishes for a request. Receives ``(req_id, encoded_audio_bytes)``.
        on_error: Callback for error handling.
        on_close: Callback invoked when session closes.
        region: Spatius region used to compose endpoint URLs when explicit URLs are not
            provided. Defaults to "auto", which resolves the recommended region via the
            global bootstrap API during ``session.init()``. Pass a concrete region
            (e.g. "us-west") to skip resolution, or explicit endpoint URLs to override
            region composition entirely.
        console_endpoint_url: URL for the console API endpoint.
        ingress_endpoint_url: URL for the ingress websocket endpoint.
        trtc_egress: Optional TRTC output configuration for Prism.
        transport: Required LiveKit, Agora, or TRTC output configuration for Spectrum.
        extra_params: Optional extension parameters sent during the WebSocket session
            handshake.
    """

    avatar_id: str = ""
    api_key: str = field(default="", repr=False)
    app_id: str = ""
    use_query_auth: bool = False
    expire_at: Optional[datetime] = None
    sample_rate: int = 16000
    bitrate: int = 0
    audio_format: AudioFormat = AudioFormat.PCM_S16LE
    ogg_opus_encoder: Optional[OggOpusEncoderConfig] = None
    on_encoded_audio: Optional[Callable[[str, bytes], None]] = None

    # Concrete configs declare these as dataclass fields to keep the positional
    # Prism signature (its frame callback precedes the region and error options).
    region = DEFAULT_REGION_REQUEST
    console_endpoint_url = ""
    ingress_endpoint_url = ""

    @property
    def model(self) -> str:
        raise NotImplementedError

    def _validate_output(self) -> None:
        raise NotImplementedError

    def __post_init__(self) -> None:
        self._validate_output()
        self.audio_format = AudioFormat(self.audio_format)
        self.region = self.region.strip()
        if self._has_concrete_region():
            self.apply_resolved_region(self.region)

    def _has_concrete_region(self) -> bool:
        return bool(self.region) and self.region != DEFAULT_REGION_REQUEST

    def apply_resolved_region(self, region: str) -> None:
        """
        Set a concrete region and compose any missing endpoint URLs from it.

        Explicitly configured endpoint URLs are always preserved. Called by
        ``session.init()`` after ``auto`` region resolution, and at
        construction time when a concrete region was given.
        """
        self.region = region.strip()
        if not self.console_endpoint_url:
            self.console_endpoint_url = _console_endpoint_url_for_region(self.region)
        if not self.ingress_endpoint_url:
            self.ingress_endpoint_url = _ingress_endpoint_url_for_region(self.region, self.model)


@dataclass
class PrismSessionConfig(_SessionConfig):
    """Prism V2 configuration. Use LiveKit, Agora, or TRTC egress for output.

    Omitting egress selects deprecated WebSocket animation output until 2.0.0.
    """

    transport_frames: Callable[[bytes, bool], None] = field(default=lambda data, last: None)
    on_error: Callable[[Exception], None] = field(default=lambda err: None)
    on_close: Callable[[], None] = field(default=lambda: None)
    region: str = DEFAULT_REGION_REQUEST
    console_endpoint_url: str = ""
    ingress_endpoint_url: str = ""
    livekit_egress: Optional[LiveKitEgressConfig] = None
    agora_egress: Optional[AgoraEgressConfig] = None
    extra_params: dict[str, str] = field(default_factory=dict)
    trtc_egress: Optional[TRTCEgressConfig] = None

    @property
    def model(self) -> str:
        return "prism"

    def _validate_output(self) -> None:
        if self.trtc_egress is not None:
            if not isinstance(self.trtc_egress, TRTCEgressConfig):
                raise ValueError("trtc_egress must be a TRTCEgressConfig")
            if self.livekit_egress is not None or self.agora_egress is not None:
                raise ValueError("trtc_egress cannot be combined with another egress")


SessionConfig = PrismSessionConfig


@dataclass
class SpectrumSessionConfig(_SessionConfig):
    """Spectrum V3 configuration. Select a LiveKit, Agora, or TRTC output transport."""

    on_error: Callable[[Exception], None] = field(default=lambda err: None)
    on_close: Callable[[], None] = field(default=lambda: None)
    region: str = DEFAULT_REGION_REQUEST
    console_endpoint_url: str = ""
    ingress_endpoint_url: str = ""
    transport: TransportConfig = field(kw_only=True)
    extra_params: dict[str, str] = field(default_factory=dict)

    @property
    def model(self) -> str:
        return "spectrum"

    def _validate_output(self) -> None:
        if not isinstance(self.transport, TransportConfig):
            raise ValueError("Spectrum transport must be LiveKit, Agora, or TRTC")


def _noop_transport_frames(data: bytes, last: bool) -> None:
    pass


def _noop_error(error: Exception) -> None:
    pass


def _noop_close() -> None:
    pass


def new_prism_session(
    *,
    avatar_id: str = "",
    api_key: str = "",
    app_id: str = "",
    use_query_auth: bool = False,
    expire_at: Optional[datetime] = None,
    sample_rate: int = 16000,
    bitrate: int = 0,
    audio_format: AudioFormat = AudioFormat.PCM_S16LE,
    ogg_opus_encoder: Optional[OggOpusEncoderConfig] = None,
    on_encoded_audio: Optional[Callable[[str, bytes], None]] = None,
    transport_frames: Callable[[bytes, bool], None] = _noop_transport_frames,
    on_error: Callable[[Exception], None] = _noop_error,
    on_close: Callable[[], None] = _noop_close,
    region: str = DEFAULT_REGION_REQUEST,
    console_endpoint_url: str = "",
    ingress_endpoint_url: str = "",
    livekit_egress: Optional[LiveKitEgressConfig] = None,
    agora_egress: Optional[AgoraEgressConfig] = None,
    trtc_egress: Optional[TRTCEgressConfig] = None,
    extra_params: Optional[dict[str, str]] = None,
) -> "PrismSession":
    """
    Configure livekit_egress, agora_egress, or trtc_egress for output.
    The default WebSocket animation output is deprecated and will be removed in 2.0.0.

    Args:
        avatar_id: Avatar identifier to connect to.
        api_key: Console API key used to request a session token.
        app_id: Application identifier used during WebSocket authentication.
        use_query_auth: When true, send ``appId`` and ``sessionKey`` in the WebSocket
            URL query string. When false, send credentials as headers.
        expire_at: UTC expiration time for the session token. Defaults to
            ``DEFAULT_SESSION_TOKEN_TTL`` from now. Naive datetimes are assumed
            to be UTC (consistent with the token cache).
        sample_rate: Input audio sample rate in Hz.
        bitrate: Target bitrate for the optional local Ogg Opus encoder. Not sent
            during session configuration. PCM sessions normally use 0.
        audio_format: Session input format.
        ogg_opus_encoder: Optional internal encoder config for converting PCM input to
            Ogg Opus before upload.
        on_encoded_audio: Callback invoked with ``(req_id, encoded_audio_bytes)`` when
            internal encoding finishes for a request.
        transport_frames: Callback invoked with ``(frame_bytes, is_last)`` for each
            serialized V2 Message envelope containing server_response_animation.
        on_error: Callback invoked for structured SDK/runtime errors.
        on_close: Callback invoked after the session closes.
        region: Region used to compose default endpoint URLs. Defaults to "auto":
            the recommended region is resolved via the global bootstrap API during
            ``init()``. Pass a concrete region to skip resolution.
        console_endpoint_url: Optional explicit Console API URL. Overrides ``region``.
        ingress_endpoint_url: Optional explicit ingress WebSocket URL. Overrides
            ``region``.
        trtc_egress: Optional Prism TRTC output configuration.
        extra_params: Optional extension parameters sent during the WebSocket session
            handshake. Keys and values must be strings.

    Returns:
        A configured, uninitialized ``PrismSession``. Call ``init()`` then ``start()``
        before sending audio.
    """
    from .avatar_session import PrismSession

    if expire_at is None:
        expire_at = datetime.now(timezone.utc) + DEFAULT_SESSION_TOKEN_TTL
    elif expire_at.tzinfo is None:
        expire_at = expire_at.replace(tzinfo=timezone.utc)

    config = PrismSessionConfig(
        avatar_id=avatar_id,
        api_key=api_key,
        app_id=app_id,
        use_query_auth=use_query_auth,
        expire_at=expire_at,
        sample_rate=sample_rate,
        bitrate=bitrate,
        audio_format=audio_format,
        ogg_opus_encoder=ogg_opus_encoder,
        on_encoded_audio=on_encoded_audio,
        transport_frames=transport_frames,
        on_error=on_error,
        on_close=on_close,
        region=region,
        console_endpoint_url=console_endpoint_url,
        ingress_endpoint_url=ingress_endpoint_url,
        livekit_egress=livekit_egress,
        agora_egress=agora_egress,
        trtc_egress=trtc_egress,
        extra_params=dict(extra_params or {}),
    )
    return PrismSession(config)


def new_spectrum_session(
    *,
    transport: TransportConfig,
    avatar_id: str = "",
    api_key: str = "",
    app_id: str = "",
    use_query_auth: bool = False,
    expire_at: Optional[datetime] = None,
    sample_rate: int = 16000,
    bitrate: int = 0,
    audio_format: AudioFormat = AudioFormat.PCM_S16LE,
    ogg_opus_encoder: Optional[OggOpusEncoderConfig] = None,
    on_encoded_audio: Optional[Callable[[str, bytes], None]] = None,
    on_error: Callable[[Exception], None] = _noop_error,
    on_close: Callable[[], None] = _noop_close,
    region: str = DEFAULT_REGION_REQUEST,
    console_endpoint_url: str = "",
    ingress_endpoint_url: str = "",
    extra_params: Optional[dict[str, str]] = None,
) -> "SpectrumSession":
    """Create a Spectrum session with LiveKit, Agora, or TRTC output."""
    from .avatar_session import SpectrumSession

    if expire_at is None:
        expire_at = datetime.now(timezone.utc) + DEFAULT_SESSION_TOKEN_TTL
    elif expire_at.tzinfo is None:
        expire_at = expire_at.replace(tzinfo=timezone.utc)

    config = SpectrumSessionConfig(
        avatar_id=avatar_id,
        api_key=api_key,
        app_id=app_id,
        use_query_auth=use_query_auth,
        expire_at=expire_at,
        sample_rate=sample_rate,
        bitrate=bitrate,
        audio_format=audio_format,
        ogg_opus_encoder=ogg_opus_encoder,
        on_encoded_audio=on_encoded_audio,
        on_error=on_error,
        on_close=on_close,
        region=region,
        console_endpoint_url=console_endpoint_url,
        ingress_endpoint_url=ingress_endpoint_url,
        transport=transport,
        extra_params=dict(extra_params or {}),
    )
    return SpectrumSession(config)


if TYPE_CHECKING:
    new_avatar_session = new_prism_session
else:
    @wraps(new_prism_session)
    def new_avatar_session(**kwargs):
        warnings.warn("new_avatar_session is deprecated; use new_prism_session. It will be removed in 2.0.0.", DeprecationWarning, stacklevel=2)
        return new_prism_session(**kwargs)

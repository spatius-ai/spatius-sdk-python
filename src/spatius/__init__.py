"""Spatius Python SDK for avatar sessions."""

from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

from .avatar_detail import AvatarDetail
from .avatar_session import PrismSession, SpectrumSession, __getattr__ as __getattr__
from .errors import AvatarSDKError, AvatarSDKErrorCode, SessionTokenError
from .session_config import (
    AudioFormat,
    OggOpusEncoderConfig,
    SessionConfig,
    PrismSessionConfig,
    SpectrumSessionConfig,
    LiveKitEgressConfig,
    AgoraEgressConfig,
    TRTCEgressConfig,
    WebSocketTransportConfig,
    LiveKitTransportConfig,
    AgoraTransportConfig,
    TRTCTransportConfig,
    new_avatar_session,
    new_prism_session,
    new_spectrum_session,
)
from .logid import generate_log_id
from .prewarm import PrewarmResult, prewarm
from .telemetry import (
    DEFAULT_TELEMETRY_ENDPOINT,
    configure_telemetry,
    shutdown_telemetry,
)

try:
    __version__ = version("spatius")
except PackageNotFoundError:  # pragma: no cover - only when imported without install
    __version__ = "0+unknown"

__all__ = [
    "AvatarSession",
    "PrismSession",
    "SpectrumSession",
    "PrismSessionConfig",
    "SpectrumSessionConfig",
    "new_prism_session",
    "new_spectrum_session",
    "AvatarDetail",
    "SessionTokenError",
    "AvatarSDKError",
    "AvatarSDKErrorCode",
    "new_avatar_session",
    "AudioFormat",
    "OggOpusEncoderConfig",
    "SessionConfig",
    "LiveKitEgressConfig",
    "AgoraEgressConfig",
    "TRTCEgressConfig",
    "WebSocketTransportConfig",
    "LiveKitTransportConfig",
    "AgoraTransportConfig",
    "TRTCTransportConfig",
    "generate_log_id",
    "prewarm",
    "PrewarmResult",
    "DEFAULT_TELEMETRY_ENDPOINT",
    "configure_telemetry",
    "shutdown_telemetry",
]


if TYPE_CHECKING:
    AvatarSession = PrismSession

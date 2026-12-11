import pytest

from spatius import OggOpusEncoderConfig, PrismSession, SessionConfig, new_avatar_session, new_prism_session


def test_legacy_names_still_construct_and_identify_prism_sessions():
    with pytest.warns(DeprecationWarning, match="PrismSession.*2.0.0"):
        from spatius import AvatarSession
    with pytest.warns(DeprecationWarning, match="new_prism_session.*2.0.0"):
        session = new_avatar_session(app_id="legacy")
    assert session.config.app_id == "legacy"
    assert type(session) is type(AvatarSession(SessionConfig())) is PrismSession
    assert isinstance(new_prism_session(), AvatarSession)


def test_ogg_opus_encoder_config_defaults_to_voip_application():
    assert OggOpusEncoderConfig().application == "voip"

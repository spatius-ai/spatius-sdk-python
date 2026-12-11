# Spatius Python SDK

Python server SDK for creating Spatius avatar sessions.

## Installation

```bash
pip install spatius
```

Install the optional Ogg Opus encoder support when you want the SDK to encode raw PCM before sending:

```bash
pip install "spatius[opus]"
```

## Choosing a session

Use `new_prism_session(...)` for Prism V2 animation or `new_spectrum_session(...)` for Spectrum V3 motion. Both accept `api_key`, `app_id` and `avatar_id`, and both support `async with` to initialize, start and close the connection. For WebSocket output, supply `transport_frames` to receive binary frames. For room output, configure a Prism egress or pass a Spectrum `transport`.

```python
from spatius import new_spectrum_session

async with new_spectrum_session(api_key=api_key, app_id=app_id, avatar_id=avatar_id,
                                transport_frames=on_frame) as session:
    # The first chunk opens a reply with the avatar's default expression.
    await session.send_audio(first_reply_pcm, end=True)

    # For the next reply, choose its expression before sending any audio.
    detail = await session.get_avatar_detail()
    await session.begin_reply(detail.available_emotions[0])
    await session.send_audio(next_reply_pcm, end=True)
```

`begin_reply` starts a reply immediately. Call it at most once per reply; `end=True` ends its audio input. Apps with speech detection can call `user_speak_start()` when the user starts speaking and `user_speak_end()` before sending the reply.

In 1.x, `AvatarSession` and `new_avatar_session` remain deprecated names for `PrismSession` and `new_prism_session`. They will be removed in 2.0.0. `SessionConfig` remains compatible with `PrismSessionConfig`. If migrating from the Spectrum release candidate, replace `new_avatar_session(model="spectrum", ...)` with `new_spectrum_session(...)` and `set_expression("happy")` with `begin_reply("happy")`.

## Documentation

See the full Python SDK guide at [docs.spatius.ai/sdk-reference/python-sdk/python-sdk](https://docs.spatius.ai/sdk-reference/python-sdk/python-sdk).

## License

MIT

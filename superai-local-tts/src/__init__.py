"""SuperAI Local TTS package."""

from .superai_local_tts import (
    ENGINE_PROFILES,
    PLUGIN_ID,
    PLUGIN_VERSION,
    TOOL_SPEC,
    SynthesisQueue,
    build_launcher_spec,
    build_tts_payload,
    decode_jsonl_frame,
    encode_jsonl_frame,
    handle_tool,
    main,
    split_sentences,
)

__all__ = [
    "ENGINE_PROFILES",
    "PLUGIN_ID",
    "PLUGIN_VERSION",
    "TOOL_SPEC",
    "SynthesisQueue",
    "build_launcher_spec",
    "build_tts_payload",
    "decode_jsonl_frame",
    "encode_jsonl_frame",
    "handle_tool",
    "main",
    "split_sentences",
]

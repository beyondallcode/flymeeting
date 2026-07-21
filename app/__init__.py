"""Flymeeting runtime package with lightweight, lazy public imports."""

from .config import DEFAULT_CONFIG, ensure_logging_dir, load_config

__all__ = [
    "DEFAULT_CONFIG",
    "ensure_logging_dir",
    "load_config",
    "AudioCapture",
    "TranscriptionWorker",
    "TranscriptionResult",
    "HotkeyManager",
    "type_text",
]


def __getattr__(name):
    """Avoid importing ASR engines when running small tools such as model list."""
    if name == "AudioCapture":
        from .audio_capture import AudioCapture

        return AudioCapture
    if name in {"TranscriptionWorker", "TranscriptionResult"}:
        from .transcribe import TranscriptionResult, TranscriptionWorker

        return {"TranscriptionWorker": TranscriptionWorker, "TranscriptionResult": TranscriptionResult}[name]
    if name == "HotkeyManager":
        from .hotkeys import HotkeyManager

        return HotkeyManager
    if name == "type_text":
        from .output import type_text

        return type_text
    raise AttributeError(name)



"""Flymeeting runtime package with lightweight, lazy public imports."""

from .config import DEFAULT_CONFIG, ensure_logging_dir, load_config

__all__ = [
    "DEFAULT_CONFIG",
    "ensure_logging_dir",
    "load_config",
    "type_text",
]


def __getattr__(name):
    """Avoid importing ASR engines when running small tools such as model list."""
    if name == "type_text":
        from .output import type_text

        return type_text
    raise AttributeError(name)



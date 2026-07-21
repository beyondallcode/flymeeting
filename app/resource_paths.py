"""Resolve Flymeeting resources without depending on another source checkout."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PUBLIC_DIR = Path(os.environ.get("SystemDrive", "C:")) / "Users" / "Public"
PUBLIC_MODEL_ROOT = Path(os.environ.get("PUBLIC") or DEFAULT_PUBLIC_DIR) / "FlyModels"


def _expanded(path: str | os.PathLike[str] | None) -> Optional[Path]:
    if not path:
        return None
    return Path(os.path.expandvars(os.path.expanduser(str(path)))).resolve()


def model_dir_candidates(
    explicit_path: str | os.PathLike[str] | None,
    model_name: str,
) -> list[Path]:
    """Return model locations in configured, shared, then repository order."""

    candidates: list[Path] = []
    explicit = _expanded(explicit_path)
    if explicit is not None:
        candidates.append(explicit)
    candidates.extend(
        [
            PUBLIC_MODEL_ROOT / model_name,
            PROJECT_ROOT / "models" / model_name,
        ]
    )
    # Avoid checking the same directory twice when config points at a default.
    return list(dict.fromkeys(candidates))


def resolve_model_dir(
    explicit_path: str | os.PathLike[str] | None,
    model_name: str,
    required_files: Iterable[str] = (),
    *,
    allow_project_fallback: bool = False,
) -> Optional[Path]:
    """Resolve a usable model directory using Flymeeting's three-level policy."""

    required = tuple(required_files)
    candidates = model_dir_candidates(explicit_path, model_name)
    for candidate in candidates:
        if candidate.is_dir() and all((candidate / name).is_file() for name in required):
            return candidate
    if allow_project_fallback:
        return PROJECT_ROOT / "models" / model_name
    return None


def dictionary_path_candidates(
    explicit_path: str | os.PathLike[str] | None,
    project_root: str | os.PathLike[str] | None = None,
) -> list[Path]:
    """Return private dictionary locations without opening any dictionary file."""

    root = _expanded(project_root) or PROJECT_ROOT
    candidates: list[Path] = []
    explicit = _expanded(explicit_path)
    if explicit is not None:
        candidates.append(explicit)
    candidates.extend(
        [
            Path.home() / "FlyVocab" / "dictionary_local.json",
            root / "dictionary_local.json",
        ]
    )
    return list(dict.fromkeys(candidates))


def resolve_dictionary_path(
    explicit_path: str | os.PathLike[str] | None,
    project_root: str | os.PathLike[str] | None = None,
) -> Optional[Path]:
    """Return the first existing private dictionary in configured priority order."""

    for candidate in dictionary_path_candidates(explicit_path, project_root):
        if candidate.is_file():
            return candidate
    return None

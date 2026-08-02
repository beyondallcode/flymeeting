"""Resolve Flymeeting resources without depending on another source checkout."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

from app.runtime_profile import (
    CANDIDATE,
    DEVELOPMENT,
    DATA_ROOT_ENV,
    DICTIONARY_PATH_ENV,
    assert_plain_single_link,
    bind_runtime_profile,
)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PUBLIC_DIR = Path(os.environ.get("SystemDrive", "C:")) / "Users" / "Public"
PUBLIC_MODEL_ROOT = Path(os.environ.get("PUBLIC") or DEFAULT_PUBLIC_DIR) / "FlyModels"


def _expanded(path: str | os.PathLike[str] | None) -> Optional[Path]:
    if not path:
        return None
    return Path(os.path.expandvars(os.path.expanduser(str(path)))).resolve()


def default_data_root() -> Path:
    """Return the data root already bound to this process profile."""
    return bind_runtime_profile(PROJECT_ROOT).data_root


def resolve_data_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    """Resolve data_root without crossing a development/candidate boundary."""
    layout = bind_runtime_profile(PROJECT_ROOT)
    if explicit is None or not str(explicit).strip():
        return layout.data_root
    expanded = _expanded(str(explicit).strip())
    if expanded is None:
        return layout.data_root
    if layout.profile in {DEVELOPMENT, CANDIDATE} and expanded != layout.data_root:
        raise RuntimeError(
            f"{layout.profile} profile 拒绝配置其他数据根：{expanded}；"
            f"期望 {layout.data_root}。"
        )
    return expanded


@dataclass(frozen=True)
class RuntimeDataDirs:
    """Fixed layout under data_root: logs / records / transcripts."""

    root: Path
    logs: Path
    records: Path
    transcripts: Path


def resolve_runtime_data_dirs(explicit_data_root: str | os.PathLike[str] | None = None) -> RuntimeDataDirs:
    root = resolve_data_root(explicit_data_root)
    return RuntimeDataDirs(
        root=root,
        logs=root / "logs",
        records=root / "records",
        transcripts=root / "transcripts",
    )


def ensure_runtime_data_dirs(
    explicit_data_root: str | os.PathLike[str] | None = None,
    *,
    create_logs: bool = True,
    create_records: bool = False,
    create_transcripts: bool = False,
) -> RuntimeDataDirs:
    """Resolve and optionally create runtime data directories.

    Raises RuntimeError with a user-readable Chinese message on failure.
    """
    dirs = resolve_runtime_data_dirs(explicit_data_root)
    to_create: list[tuple[Path, str]] = []
    if create_logs:
        to_create.append((dirs.logs, "日志"))
    if create_records:
        to_create.append((dirs.records, "录音"))
    if create_transcripts:
        to_create.append((dirs.transcripts, "转写稿"))
    for path, kind in to_create:
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RuntimeError(
                f"无法创建{kind}目录：{path}\n"
                f"原因：{exc}\n"
                "请检查 config.json 的 data_root 是否可写；"
                "不要把 data_root 指向 OneDrive 等云同步目录。"
            ) from exc
    return dirs


def model_dir_candidates(
    explicit_path: str | os.PathLike[str] | None,
    model_name: str,
) -> list[Path]:
    """Return model locations in configured, shared, then repository order."""

    layout = bind_runtime_profile(PROJECT_ROOT)
    candidates: list[Path] = []
    explicit = _expanded(explicit_path)
    if explicit is not None:
        if layout.profile == CANDIDATE:
            try:
                explicit.relative_to(PUBLIC_MODEL_ROOT.resolve())
            except ValueError as exc:
                raise RuntimeError(
                    f"candidate 只允许复用共享模型根 {PUBLIC_MODEL_ROOT.resolve()}，"
                    f"拒绝外部模型路径 {explicit}。"
                ) from exc
        candidates.append(explicit)
    candidates.append(PUBLIC_MODEL_ROOT / model_name)
    if layout.profile != CANDIDATE:
        candidates.append(PROJECT_ROOT / "models" / model_name)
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

    _ = project_root
    layout = bind_runtime_profile(PROJECT_ROOT)
    forced = _expanded(os.environ.get(DICTIONARY_PATH_ENV))
    if forced is not None:
        return [forced]
    candidates: list[Path] = []
    explicit = _expanded(explicit_path)
    if explicit is not None:
        if layout.profile in {DEVELOPMENT, CANDIDATE} and explicit != layout.dictionary:
            raise RuntimeError(
                f"{layout.profile} profile 拒绝配置其他词库：{explicit}；"
                f"期望 {layout.dictionary}。"
            )
        return [explicit]
    return [layout.dictionary]


def resolve_dictionary_path(
    explicit_path: str | os.PathLike[str] | None,
    project_root: str | os.PathLike[str] | None = None,
) -> Optional[Path]:
    """Return the first existing private dictionary in configured priority order."""

    layout = bind_runtime_profile(PROJECT_ROOT)
    for candidate in dictionary_path_candidates(explicit_path, project_root):
        if candidate.is_file():
            if layout.profile in {DEVELOPMENT, CANDIDATE}:
                assert_plain_single_link(candidate, "私人词库")
            return candidate
    return None

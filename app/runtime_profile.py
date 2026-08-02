"""Bind Flymeeting processes to one explicit runtime/data profile.

The profile is selected before any configuration or private dictionary is
opened.  Development and candidate profiles are deliberately fail-closed:
they cannot fall back to the stable data root or the shared stable vocabulary.
"""

from __future__ import annotations

import json
import hashlib
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path


PROFILE_ENV = "FLYMEETING_RUNTIME_PROFILE"
DATA_ROOT_ENV = "FLYMEETING_DATA_ROOT"
DICTIONARY_PATH_ENV = "FLYMEETING_DICTIONARY_PATH"

STABLE = "stable"
DEVELOPMENT = "development"
CANDIDATE = "candidate"
VALID_PROFILES = frozenset({STABLE, DEVELOPMENT, CANDIDATE})

DEVELOPMENT_MARKER = ".flymeeting-development"
CANDIDATE_MARKER = ".flymeeting-candidate"
SCHEMA_FILE = "SCHEMA.json"
DATA_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class RuntimeLayout:
    profile: str
    app_root: Path
    data_root: Path
    config: Path
    dictionary: Path
    logs: Path
    records: Path
    transcripts: Path
    state: Path
    temp: Path


def _local_app_data() -> Path:
    configured = os.environ.get("LOCALAPPDATA")
    if configured:
        return Path(configured).expanduser().resolve()
    return (Path.home() / "AppData" / "Local").resolve()


def default_data_root(profile: str) -> Path:
    if profile == STABLE:
        suffix = "Flymeeting"
    elif profile == DEVELOPMENT:
        suffix = "Flymeeting-dev"
    elif profile == CANDIDATE:
        suffix = "Flymeeting-candidate"
    else:
        raise RuntimeError(f"未知 Flymeeting 运行 profile：{profile!r}")
    return (_local_app_data() / suffix).resolve()


def _profile_from_tree(app_root: Path) -> str | None:
    has_candidate = (app_root / CANDIDATE_MARKER).is_file()
    has_development = (app_root / DEVELOPMENT_MARKER).is_file()
    if has_candidate and has_development:
        raise RuntimeError("应用目录同时含 candidate 与 development 标记，拒绝启动。")
    if has_candidate:
        return CANDIDATE
    # A source distribution contains install.bat but no .git directory.  The
    # launchers already treat that tree as development, so Python must do the
    # same before choosing a data root.
    if has_development or (app_root / ".git").exists() or (app_root / "install.bat").is_file():
        return DEVELOPMENT
    return None


def detect_profile(app_root: str | os.PathLike[str]) -> str:
    """Determine a single profile without consulting any private config."""
    app = Path(app_root).resolve()
    tree_profile = _profile_from_tree(app)
    env_profile = os.environ.get(PROFILE_ENV, "").strip().casefold() or None
    if env_profile is not None and env_profile not in VALID_PROFILES:
        raise RuntimeError(f"非法 {PROFILE_ENV}：{env_profile!r}")
    if tree_profile is not None and env_profile not in (None, tree_profile):
        raise RuntimeError(
            f"运行 profile 冲突：应用目录要求 {tree_profile}，环境要求 {env_profile}。"
        )
    return tree_profile or env_profile or STABLE


def bind_runtime_profile(app_root: str | os.PathLike[str]) -> RuntimeLayout:
    """Bind profile, data root and dictionary path before private I/O."""
    app = Path(app_root).resolve()
    profile = detect_profile(app)
    root = default_data_root(profile)

    forced_root = os.environ.get(DATA_ROOT_ENV, "").strip()
    if forced_root:
        selected = Path(os.path.expandvars(os.path.expanduser(forced_root))).resolve()
        if profile in {DEVELOPMENT, CANDIDATE} and selected != root:
            raise RuntimeError(
                f"{profile} profile 的数据根必须是 {root}，拒绝使用 {selected}。"
            )
        root = selected

    if profile == STABLE:
        dictionary = (Path.home() / "FlyVocab" / "dictionary_local.json").resolve()
    else:
        dictionary = (root / "dictionary_local.json").resolve()

    forced_dictionary = os.environ.get(DICTIONARY_PATH_ENV, "").strip()
    if forced_dictionary:
        selected_dictionary = Path(
            os.path.expandvars(os.path.expanduser(forced_dictionary))
        ).resolve()
        if profile in {DEVELOPMENT, CANDIDATE} and selected_dictionary != dictionary:
            raise RuntimeError(
                f"{profile} profile 的词库必须是 {dictionary}，拒绝使用 {selected_dictionary}。"
            )
        dictionary = selected_dictionary

    os.environ[PROFILE_ENV] = profile
    os.environ[DATA_ROOT_ENV] = str(root)
    os.environ[DICTIONARY_PATH_ENV] = str(dictionary)
    return RuntimeLayout(
        profile=profile,
        app_root=app,
        data_root=root,
        config=root / "config.json",
        dictionary=dictionary,
        logs=root / "logs",
        records=root / "records",
        transcripts=root / "transcripts",
        state=root / "state",
        temp=root / "temp",
    )


def current_layout(app_root: str | os.PathLike[str]) -> RuntimeLayout:
    return bind_runtime_profile(app_root)


def assert_profile_path(path: str | os.PathLike[str], layout: RuntimeLayout, kind: str) -> Path:
    """Reject config/dictionary paths that cross the bound profile boundary."""
    resolved = Path(os.path.expandvars(os.path.expanduser(str(path)))).resolve()
    expected = layout.config if kind == "config" else layout.dictionary
    if resolved != expected:
        raise RuntimeError(
            f"{layout.profile} profile 拒绝读取其他{kind}路径：{resolved}；期望 {expected}。"
        )
    if expected.exists():
        assert_plain_single_link(expected, kind)
    return resolved


def assert_plain_single_link(path: Path, kind: str) -> None:
    """Reject links, reparse points and multiply-linked private control files."""
    try:
        info = path.lstat()
    except OSError as exc:
        raise RuntimeError(f"无法检查{kind}文件：{path}（{exc}）") from exc
    attributes = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if stat.S_ISLNK(info.st_mode) or attributes & reparse:
        raise RuntimeError(f"{kind}文件不得是链接或 reparse point：{path}")
    if not stat.S_ISREG(info.st_mode):
        raise RuntimeError(f"{kind}路径不是普通文件：{path}")
    if getattr(info, "st_nlink", 1) != 1:
        raise RuntimeError(f"{kind}文件必须只有一个硬链接：{path}")


def _write_new_file(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        assert_plain_single_link(path, "profile")
        return
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            path.unlink(missing_ok=True)
        finally:
            raise


def ensure_profile_bootstrap(layout: RuntimeLayout, example_config: Path) -> None:
    """Create only empty/profile metadata; never migrate existing private data."""
    if not example_config.is_file():
        raise RuntimeError(f"缺少示例配置：{example_config}")
    _write_new_file(layout.config, example_config.read_bytes())
    schema = {
        "product": "Flymeeting",
        "profile": layout.profile,
        "schema_version": DATA_SCHEMA_VERSION,
    }
    _write_new_file(
        layout.data_root / SCHEMA_FILE,
        (json.dumps(schema, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )


def validate_profile_schema(layout: RuntimeLayout, *, require_present: bool = False) -> None:
    path = layout.data_root / SCHEMA_FILE
    if not path.is_file():
        if require_present:
            raise RuntimeError(f"缺少数据 schema：{path}")
        return
    assert_plain_single_link(path, "数据 schema")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取数据 schema：{path}（{exc}）") from exc
    if payload.get("product") != "Flymeeting":
        raise RuntimeError(f"数据 schema 产品身份不匹配：{path}")
    if payload.get("profile") != layout.profile:
        raise RuntimeError(f"数据 schema profile 不匹配：{path}")
    if payload.get("schema_version") != DATA_SCHEMA_VERSION:
        raise RuntimeError(f"不支持的数据 schema 版本：{payload.get('schema_version')!r}")


def validate_release_runtime(layout: RuntimeLayout) -> None:
    """Bind an installed app to the versioned runtime declared by its package."""
    if layout.profile == DEVELOPMENT:
        return
    runtime_id_path = layout.app_root / "RUNTIME_ID.txt"
    requirements_lock = layout.app_root / "requirements-lock.txt"
    assert_plain_single_link(runtime_id_path, "runtime ID")
    assert_plain_single_link(requirements_lock, "requirements lock")
    try:
        runtime_bytes = runtime_id_path.read_bytes()
        runtime_id = runtime_bytes[:-1].decode("ascii")
    except (OSError, UnicodeDecodeError) as exc:
        raise RuntimeError(f"无法读取 runtime ID：{runtime_id_path}") from exc
    valid = (
        runtime_bytes.endswith(b"\n")
        and runtime_bytes.count(b"\n") == 1
        and runtime_bytes == runtime_id.encode("ascii") + b"\n"
        and 1 <= len(runtime_id) <= 64
        and runtime_id[0].isalnum()
        and all(char.islower() or char.isdigit() or char in "._-" for char in runtime_id)
    )
    if not valid:
        raise RuntimeError(f"非法 RUNTIME_ID.txt：{runtime_id_path}")

    marker_path = Path(sys.prefix).resolve() / "FLYMEETING_RUNTIME.json"
    assert_plain_single_link(marker_path, "runtime marker")
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取 Flymeeting runtime marker：{marker_path}") from exc
    lock_hash = hashlib.sha256(requirements_lock.read_bytes()).hexdigest()
    expected = {
        "product": "Flymeeting",
        "requirements_lock_sha256": lock_hash,
        "runtime_id": runtime_id,
        "schema": 1,
    }
    if marker != expected:
        raise RuntimeError(
            f"当前 Python runtime 身份与应用包不匹配：{marker_path}；"
            f"请安装并使用 runtimes\\{runtime_id}。"
        )

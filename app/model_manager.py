"""On-demand model download and status queries for Flymeeting."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from app.funasr_config import (
    ASR_MODEL_CONTEXTUAL,
    ASR_MODEL_STANDARD,
    MODEL_REVISION,
    MODELS,
)
from app.resource_paths import PUBLIC_MODEL_ROOT
from app.whisper_server import DEFAULT_WHISPER_MODEL, DEFAULT_WHISPER_REVISION


PROJECT_DIR = Path(__file__).resolve().parent.parent
PROJECT_MODEL_ROOT = PROJECT_DIR / "models"
FUNASR_CACHE_ROOT = Path.home() / ".cache" / "modelscope" / "hub" / "models" / "iic"

QWEN_MODEL_NAME = "qwen3-asr-1.7b"
QWEN_LEGACY_MODEL_NAME = "Qwen3-ASR"
QWEN_DOWNLOAD_DIR = PUBLIC_MODEL_ROOT / QWEN_MODEL_NAME
QWEN_PROJECT_DIR = PROJECT_MODEL_ROOT / QWEN_MODEL_NAME
QWEN_LEGACY_PUBLIC_DIR = PUBLIC_MODEL_ROOT / QWEN_LEGACY_MODEL_NAME
QWEN_LEGACY_PROJECT_DIR = PROJECT_MODEL_ROOT / QWEN_LEGACY_MODEL_NAME
QWEN_MODEL_URL = os.environ.get(
    "FLYMEETING_QWEN_MODEL_URL",
    "https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Qwen3-ASR-1.7B-q5_k.zip",
)
QWEN_MODEL_SIZE = 1_951_570_656
QWEN_MODEL_SHA256 = "f40040fe62a5ef0c09f8699fdbcb30f18bb8ae2bcd515ed4954e1f62b8b0e88f"
QWEN_MODEL_MEMBERS = {
    "Qwen3-ASR-1.7B/qwen3_asr_encoder_frontend.onnx": "qwen3_asr_encoder_frontend.onnx",
    "Qwen3-ASR-1.7B/qwen3_asr_encoder_backend.onnx": "qwen3_asr_encoder_backend.onnx",
    "Qwen3-ASR-1.7B/qwen3_asr_llm.gguf": "qwen3_asr_llm.gguf",
}

WHISPER_MODEL_NAME = "whisper"
WHISPER_PROJECT_DIR = PROJECT_MODEL_ROOT / WHISPER_MODEL_NAME
WHISPER_PUBLIC_DIR = PUBLIC_MODEL_ROOT / WHISPER_MODEL_NAME
WHISPER_REPO_CACHE_NAME = "models--" + DEFAULT_WHISPER_MODEL.replace("/", "--")

Progress = Callable[[str, str, int, int], None]


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    name: str
    advantage: str
    download_size: str


MODEL_SPECS = {
    "funasr_standard": ModelSpec(
        "funasr_standard",
        "FunASR 小巧快速",
        "推荐；低配电脑也流畅",
        "约 230MB",
    ),
    "funasr_contextual": ModelSpec(
        "funasr_contextual",
        "FunASR 热词增强",
        "姓名和专有词更准确",
        "约 900MB",
    ),
    "whisper": ModelSpec(
        "whisper",
        "Whisper 多语言",
        "中英混说与多语言更稳",
        "约 3GB",
    ),
    "qwen": ModelSpec(
        "qwen",
        "Qwen3-ASR 准确率优先",
        "中文准确率最高（已测试固定版）",
        "约 2GB",
    ),
}


def _expanded(path: str | os.PathLike[str] | None) -> Path | None:
    if not path:
        return None
    return Path(os.path.expandvars(os.path.expanduser(str(path)))).resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def funasr_model_path(model_name: str) -> Path:
    short_name = model_name.split("/")[-1]
    return FUNASR_CACHE_ROOT / short_name


def _onnx_ready(path: Path) -> bool:
    return (path / "model_quant.onnx").is_file() or (path / "model.onnx").is_file()


def qwen_model_ready(path: Path) -> bool:
    return all((path / name).is_file() for name in QWEN_MODEL_MEMBERS.values())


def qwen_model_candidates(
    explicit_path: str | os.PathLike[str] | None = None,
) -> list[Path]:
    candidates: list[Path] = []
    explicit = _expanded(explicit_path)
    if explicit is not None:
        candidates.append(explicit)
    candidates.extend(
        (
            QWEN_DOWNLOAD_DIR,
            QWEN_PROJECT_DIR,
            QWEN_LEGACY_PUBLIC_DIR,
            QWEN_LEGACY_PROJECT_DIR,
        )
    )
    return list(dict.fromkeys(candidates))


def installed_qwen_path(
    explicit_path: str | os.PathLike[str] | None = None,
) -> Path | None:
    for candidate in qwen_model_candidates(explicit_path):
        if qwen_model_ready(candidate):
            return candidate
    return None


def whisper_cache_root(
    explicit_path: str | os.PathLike[str] | None = None,
) -> Path:
    """Mirror WhisperServer's explicit, public, project, then project-fallback policy."""
    candidates: list[Path] = []
    explicit = _expanded(explicit_path)
    if explicit is not None:
        candidates.append(explicit)
    candidates.extend((WHISPER_PUBLIC_DIR, WHISPER_PROJECT_DIR))
    for candidate in dict.fromkeys(candidates):
        if candidate.is_dir():
            return candidate
    return WHISPER_PROJECT_DIR


def whisper_model_ready(path: Path) -> bool:
    if (path / "model.bin").is_file():
        return True
    snapshot = (
        path
        / WHISPER_REPO_CACHE_NAME
        / "snapshots"
        / DEFAULT_WHISPER_REVISION
        / "model.bin"
    )
    return snapshot.is_file()


def is_installed(
    model_id: str,
    *,
    qwen_explicit_path: str | os.PathLike[str] | None = None,
    whisper_explicit_path: str | os.PathLike[str] | None = None,
) -> bool:
    punc_ready = _onnx_ready(funasr_model_path(MODELS["punc"]["name"]))
    if model_id == "funasr_standard":
        return _onnx_ready(funasr_model_path(ASR_MODEL_STANDARD)) and punc_ready
    if model_id == "funasr_contextual":
        path = funasr_model_path(ASR_MODEL_CONTEXTUAL)
        hotword_model = (path / "model_eb_quant.onnx").is_file() or (
            path / "model_eb.onnx"
        ).is_file()
        return _onnx_ready(path) and hotword_model and punc_ready
    if model_id == "whisper":
        return whisper_model_ready(whisper_cache_root(whisper_explicit_path))
    if model_id == "qwen":
        return installed_qwen_path(qwen_explicit_path) is not None
    raise KeyError(model_id)


def installed_path(
    model_id: str,
    *,
    qwen_explicit_path: str | os.PathLike[str] | None = None,
    whisper_explicit_path: str | os.PathLike[str] | None = None,
) -> Path:
    if model_id == "funasr_standard":
        return funasr_model_path(ASR_MODEL_STANDARD)
    if model_id == "funasr_contextual":
        return funasr_model_path(ASR_MODEL_CONTEXTUAL)
    if model_id == "whisper":
        return whisper_cache_root(whisper_explicit_path)
    if model_id == "qwen":
        return installed_qwen_path(qwen_explicit_path) or QWEN_DOWNLOAD_DIR
    raise KeyError(model_id)


def installed_size(
    model_id: str,
    *,
    qwen_explicit_path: str | os.PathLike[str] | None = None,
    whisper_explicit_path: str | os.PathLike[str] | None = None,
) -> int:
    return _dir_size(
        installed_path(
            model_id,
            qwen_explicit_path=qwen_explicit_path,
            whisper_explicit_path=whisper_explicit_path,
        )
    )


def _download_file(
    url: str,
    target: Path,
    expected_size: int,
    expected_hash: str,
    progress: Progress,
) -> None:
    """Download with HTTP Range resume and remove completed-but-invalid parts."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_suffix(target.suffix + ".part")
    offset = part.stat().st_size if part.is_file() else 0
    if offset >= expected_size:
        offset = 0
        part.unlink(missing_ok=True)

    headers = {"User-Agent": "Flymeeting/0.1"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
        progress("Qwen 模型", "继续上次下载", offset, expected_size)

    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        resumed = offset > 0 and getattr(response, "status", None) == 206
        mode = "ab" if resumed else "wb"
        done = offset if resumed else 0
        with part.open(mode) as output:
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                output.write(block)
                done += len(block)
                progress("Qwen 模型", "下载中", done, expected_size)

    progress("Qwen 模型", "下载完成，正在校验 SHA256", expected_size, expected_size)
    actual_size = part.stat().st_size
    actual_hash = _sha256(part)
    if actual_size != expected_size or actual_hash != expected_hash:
        part.unlink(missing_ok=True)
        raise RuntimeError(
            "Qwen 模型下载校验失败（文件大小或 SHA256 不匹配），"
            "已删除损坏的临时文件，请重试。"
        )
    part.replace(target)


def _atomic_replace_dir(stage: Path, target: Path) -> None:
    """Install a staged directory and restore the previous version on failure."""
    target.parent.mkdir(parents=True, exist_ok=True)
    _recover_or_remove_stale_backups(target)
    backup = target.with_name(f".{target.name}-backup-{uuid.uuid4().hex}")
    moved_old = False
    try:
        if target.exists():
            target.rename(backup)
            moved_old = True
        stage.rename(target)
    except Exception:
        if moved_old and backup.exists() and not target.exists():
            backup.rename(target)
        raise
    else:
        if backup.exists():
            try:
                shutil.rmtree(backup)
            except OSError:
                pass


def _recover_or_remove_stale_backups(target: Path) -> None:
    backups = sorted(
        target.parent.glob(f".{target.name}-backup-*"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not backups:
        return
    if not target.exists():
        backups.pop(0).rename(target)
    for backup in backups:
        try:
            shutil.rmtree(backup)
        except OSError:
            pass


def _download_funasr(model_name: str, progress: Progress) -> Path:
    from modelscope.hub.snapshot_download import snapshot_download

    model_path = funasr_model_path(model_name)
    if not _onnx_ready(model_path):
        progress("FunASR 模型", "正在从 ModelScope 下载", 0, 0)
        snapshot_download(model_name, revision=MODEL_REVISION)

    punc_name = MODELS["punc"]["name"]
    if not _onnx_ready(funasr_model_path(punc_name)):
        progress("FunASR 标点模型", "正在从 ModelScope 下载", 0, 0)
        snapshot_download(punc_name, revision=MODEL_REVISION)
    return model_path


def _download_whisper(
    progress: Progress,
    explicit_path: str | os.PathLike[str] | None = None,
) -> Path:
    from faster_whisper.utils import download_model

    target = whisper_cache_root(explicit_path)
    if whisper_model_ready(target):
        progress("Whisper 模型", "模型已存在，无需重复下载", 1, 1)
        return target
    target.mkdir(parents=True, exist_ok=True)
    progress("Whisper 模型", "正在从 Hugging Face 下载", 0, 0)
    download_model(
        DEFAULT_WHISPER_MODEL,
        cache_dir=str(target),
        revision=DEFAULT_WHISPER_REVISION,
    )
    return target


def download_qwen(
    progress: Progress | None = None,
    explicit_path: str | os.PathLike[str] | None = None,
) -> Path:
    """Install Qwen into the public model directory unless any candidate is ready."""
    from app.runtime_profile import CANDIDATE, bind_runtime_profile

    if bind_runtime_profile(PROJECT_DIR).profile == CANDIDATE:
        raise RuntimeError("candidate 只复用已安装的共享模型，不允许下载模型。")
    callback = progress or (lambda _stage, _detail, _done, _total: None)
    existing = installed_qwen_path(explicit_path)
    if existing is not None:
        callback("Qwen 模型", "三文件已存在，无需重复下载", 1, 1)
        return existing

    public_root = QWEN_DOWNLOAD_DIR.parent
    public_root.mkdir(parents=True, exist_ok=True)
    cache = public_root / ".downloads"
    archive = cache / "Flymeeting-Qwen3-ASR-1.7B-q5_k.zip"
    if archive.is_file():
        callback(
            "Qwen 模型",
            "正在校验已下载文件",
            archive.stat().st_size,
            QWEN_MODEL_SIZE,
        )
    if (
        not archive.is_file()
        or archive.stat().st_size != QWEN_MODEL_SIZE
        or _sha256(archive) != QWEN_MODEL_SHA256
    ):
        archive.unlink(missing_ok=True)
        _download_file(
            QWEN_MODEL_URL,
            archive,
            QWEN_MODEL_SIZE,
            QWEN_MODEL_SHA256,
            callback,
        )

    callback("Qwen 模型", "正在拍平解压并安装到公共目录", 0, 0)
    try:
        with tempfile.TemporaryDirectory(
            prefix="flymeeting-qwen-",
            dir=str(public_root),
        ) as temp_name:
            model_stage = Path(temp_name) / "model"
            model_stage.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                names = {
                    info.filename
                    for info in bundle.infolist()
                    if not info.is_dir()
                }
                if names != set(QWEN_MODEL_MEMBERS):
                    raise RuntimeError(
                        "Qwen 模型压缩包文件清单不符，请重新下载固定版本。"
                    )
                for source, destination in QWEN_MODEL_MEMBERS.items():
                    with bundle.open(source) as src, (
                        model_stage / destination
                    ).open("wb") as dst:
                        shutil.copyfileobj(src, dst)
            _atomic_replace_dir(model_stage, QWEN_DOWNLOAD_DIR)
    finally:
        archive.unlink(missing_ok=True)

    if not qwen_model_ready(QWEN_DOWNLOAD_DIR):
        raise RuntimeError("Qwen 模型安装结束，但三文件完整性检查没有通过。")
    callback("Qwen 模型", "安装完成", 1, 1)
    return QWEN_DOWNLOAD_DIR


def download(
    model_id: str,
    progress: Progress | None = None,
    *,
    qwen_explicit_path: str | os.PathLike[str] | None = None,
    whisper_explicit_path: str | os.PathLike[str] | None = None,
) -> Path:
    from app.runtime_profile import CANDIDATE, PROFILE_ENV

    if os.environ.get(PROFILE_ENV, "").strip().casefold() == CANDIDATE:
        raise RuntimeError("candidate 只复用已安装的共享模型，不允许下载模型。")
    callback = progress or (lambda _stage, _detail, _done, _total: None)
    if is_installed(
        model_id,
        qwen_explicit_path=qwen_explicit_path,
        whisper_explicit_path=whisper_explicit_path,
    ):
        path = installed_path(
            model_id,
            qwen_explicit_path=qwen_explicit_path,
            whisper_explicit_path=whisper_explicit_path,
        )
        callback(MODEL_SPECS[model_id].name, "已安装，无需重复下载", 1, 1)
        return path

    if model_id == "funasr_standard":
        path = _download_funasr(ASR_MODEL_STANDARD, callback)
    elif model_id == "funasr_contextual":
        path = _download_funasr(ASR_MODEL_CONTEXTUAL, callback)
    elif model_id == "whisper":
        path = _download_whisper(callback, whisper_explicit_path)
    elif model_id == "qwen":
        path = download_qwen(callback, qwen_explicit_path)
    else:
        raise KeyError(model_id)

    if not is_installed(
        model_id,
        qwen_explicit_path=qwen_explicit_path,
        whisper_explicit_path=whisper_explicit_path,
    ):
        raise RuntimeError("下载已结束，但模型完整性检查没有通过。")
    callback(MODEL_SPECS[model_id].name, "安装完成", 1, 1)
    return path


def _is_managed_path(path: Path) -> bool:
    """True only for installs this app owns (public FlyModels / project models / ModelScope cache)."""
    try:
        resolved = path.resolve()
    except OSError:
        return False
    roots = (
        PUBLIC_MODEL_ROOT.resolve(),
        PROJECT_MODEL_ROOT.resolve(),
        FUNASR_CACHE_ROOT.resolve(),
    )
    for root in roots:
        try:
            resolved.relative_to(root)
            return True
        except ValueError:
            continue
    return False


def remove(
    model_id: str,
    *,
    qwen_explicit_path: str | os.PathLike[str] | None = None,
    whisper_explicit_path: str | os.PathLike[str] | None = None,
) -> int:
    """Delete a managed model install. External (non-managed) directories are never removed.

    Returns approximate bytes reclaimed. Shared FunASR punctuation is kept so the
    other FunASR variant remains usable.
    """
    from app.runtime_profile import CANDIDATE, PROFILE_ENV

    if os.environ.get(PROFILE_ENV, "").strip().casefold() == CANDIDATE:
        raise RuntimeError("candidate 不允许删除模型。")
    if model_id not in MODEL_SPECS:
        raise KeyError(model_id)

    size = installed_size(
        model_id,
        qwen_explicit_path=qwen_explicit_path,
        whisper_explicit_path=whisper_explicit_path,
    )
    targets: list[Path] = []
    if model_id == "funasr_standard":
        targets.append(funasr_model_path(ASR_MODEL_STANDARD))
    elif model_id == "funasr_contextual":
        targets.append(funasr_model_path(ASR_MODEL_CONTEXTUAL))
    elif model_id == "whisper":
        # Only touch managed whisper roots; never delete an arbitrary external model_dir.
        for candidate in (WHISPER_PUBLIC_DIR, WHISPER_PROJECT_DIR):
            if candidate.is_dir():
                targets.append(candidate)
    elif model_id == "qwen":
        for candidate in (QWEN_DOWNLOAD_DIR, QWEN_PROJECT_DIR):
            if candidate.is_dir():
                targets.append(candidate)
    else:
        raise KeyError(model_id)

    for target in targets:
        if not target.exists():
            continue
        if not _is_managed_path(target):
            continue
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)
    return size


def model_id_from_asr(asr: dict | None) -> str:
    """Map asr config section to a MODEL_SPECS id."""
    asr = asr if isinstance(asr, dict) else {}
    engine = str(asr.get("engine", "funasr")).strip().lower()
    if engine == "qwen":
        return "qwen"
    if engine == "whisper":
        return "whisper"
    variant = str(asr.get("model_variant", "standard")).strip().lower()
    if variant in {"contextual", "hotword", "hotwords"}:
        return "funasr_contextual"
    return "funasr_standard"


def apply_model_id_to_asr(asr: dict, model_id: str) -> dict:
    """Write engine / model_variant for the given model id into an asr dict (in place)."""
    if model_id == "qwen":
        asr["engine"] = "qwen"
    elif model_id == "whisper":
        asr["engine"] = "whisper"
    elif model_id == "funasr_contextual":
        asr["engine"] = "funasr"
        asr["model_variant"] = "contextual"
    elif model_id == "funasr_standard":
        asr["engine"] = "funasr"
        asr["model_variant"] = "standard"
    else:
        raise KeyError(model_id)
    return asr


def engine_name_for_model_id(model_id: str) -> str:
    """Engine key used by dictionary tables (funasr / whisper / qwen)."""
    if model_id == "qwen":
        return "qwen"
    if model_id == "whisper":
        return "whisper"
    if model_id in {"funasr_standard", "funasr_contextual"}:
        return "funasr"
    raise KeyError(model_id)

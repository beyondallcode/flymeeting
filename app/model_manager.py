"""Download and install Flymeeting's pinned Qwen3-ASR model bundle."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import urllib.request
import uuid
import zipfile
from pathlib import Path
from typing import Callable


PROJECT_DIR = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_DIR / "models"
QWEN_MODEL_DIR = MODELS_DIR / "Qwen3-ASR"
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

Progress = Callable[[str, str, int, int], None]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def qwen_model_ready(path: Path | None = None) -> bool:
    target = path or QWEN_MODEL_DIR
    return all((target / name).is_file() for name in QWEN_MODEL_MEMBERS.values())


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


def download_qwen(progress: Progress | None = None) -> Path:
    """Download, verify, flatten and atomically install the pinned Qwen bundle."""
    callback = progress or (lambda _stage, _detail, _done, _total: None)
    if qwen_model_ready():
        callback("Qwen 模型", "三文件已存在，无需重复下载", 1, 1)
        return QWEN_MODEL_DIR

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    cache = MODELS_DIR / ".downloads"
    archive = cache / "Flymeeting-Qwen3-ASR-1.7B-q5_k.zip"
    if archive.is_file():
        callback("Qwen 模型", "正在校验已下载文件", archive.stat().st_size, QWEN_MODEL_SIZE)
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

    callback("Qwen 模型", "正在拍平解压并安装", 0, 0)
    try:
        with tempfile.TemporaryDirectory(prefix="flymeeting-qwen-", dir=str(MODELS_DIR)) as temp_name:
            model_stage = Path(temp_name) / "model"
            model_stage.mkdir()
            with zipfile.ZipFile(archive) as bundle:
                names = {info.filename for info in bundle.infolist() if not info.is_dir()}
                if names != set(QWEN_MODEL_MEMBERS):
                    raise RuntimeError("Qwen 模型压缩包文件清单不符，请重新下载固定版本。")
                for source, destination in QWEN_MODEL_MEMBERS.items():
                    with bundle.open(source) as src, (model_stage / destination).open("wb") as dst:
                        shutil.copyfileobj(src, dst)
            _atomic_replace_dir(model_stage, QWEN_MODEL_DIR)
    finally:
        archive.unlink(missing_ok=True)

    if not qwen_model_ready():
        raise RuntimeError("Qwen 模型安装结束，但三文件完整性检查没有通过。")
    callback("Qwen 模型", "安装完成", 1, 1)
    return QWEN_MODEL_DIR

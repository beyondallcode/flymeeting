#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selective command-line model downloader for Flymeeting."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from app.funasr_config import MODEL_REVISION
from app.model_manager import (
    MODEL_SPECS,
    download,
    funasr_model_path,
    installed_path,
    installed_size,
    is_installed,
)
from app.runtime_profile import bind_runtime_profile


logger = logging.getLogger(__name__)
PROJECT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = bind_runtime_profile(PROJECT_DIR).config


def _configured_model_paths(config_path: Path = CONFIG_PATH) -> tuple[str | None, str | None]:
    """Read only model path fields; do not load or merge the private dictionary."""
    if not config_path.is_file():
        return None, None
    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"无法读取模型配置：{config_path}（{exc}）") from exc
    asr = payload.get("asr") if isinstance(payload, dict) else {}
    asr = asr if isinstance(asr, dict) else {}
    qwen = asr.get("qwen") if isinstance(asr.get("qwen"), dict) else {}
    whisper = asr.get("whisper") if isinstance(asr.get("whisper"), dict) else {}
    return qwen.get("model_dir") or None, whisper.get("model_dir") or None


def get_model_cache_path(model_name, revision):
    """Return an existing FunASR cache; model downloads remain explicit CLI actions."""
    _ = revision
    model_dir = funasr_model_path(model_name)
    if (model_dir / "model_quant.onnx").is_file() or (model_dir / "model.onnx").is_file():
        logger.info("使用本地 FunASR 缓存模型: %s", model_dir)
        return str(model_dir)
    raise FileNotFoundError(
        f"未找到本地 FunASR 模型缓存：{_display_path(model_dir)}。"
        "请先运行 .venv\\Scripts\\python.exe -m app.download_models funasr_standard，"
        "或按配置选择 funasr_contextual。"
    )


def _display_path(path: Path) -> str:
    try:
        relative = path.resolve().relative_to(Path.home().resolve())
    except (OSError, ValueError):
        return str(path)
    return str(Path("~") / relative)


def _progress_printer():
    last_message = None
    last_percent = None

    def progress(stage: str, detail: str, done: int, total: int) -> None:
        nonlocal last_message, last_percent
        percent = min(100, int(done * 100 / total)) if total else None
        message = (stage, detail)
        if message == last_message and percent == last_percent:
            return
        last_message = message
        last_percent = percent
        suffix = f" {percent}%" if percent is not None else ""
        print(f"[{stage}] {detail}{suffix}", flush=True)

    return progress


def _print_models(
    qwen_path: str | os.PathLike[str] | None,
    whisper_path: str | os.PathLike[str] | None,
) -> None:
    print("可用模型：")
    for model_id, spec in MODEL_SPECS.items():
        ready = is_installed(
            model_id,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        )
        path = installed_path(
            model_id,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        )
        size = installed_size(
            model_id,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        )
        state = "已安装" if ready else "未安装"
        size_text = f"，占用 {size / (1024 ** 3):.2f}GB" if ready else ""
        print(
            f"  {model_id:<19} {spec.name} · {spec.advantage} · "
            f"下载 {spec.download_size} · {state}{size_text}"
        )
        print(f"    路径：{_display_path(path)}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Flymeeting 四模型按需下载器（一次只下载一个模型）",
        epilog=(
            "示例：.venv\\Scripts\\python.exe -m app.download_models qwen；"
            ".venv\\Scripts\\python.exe -m app.download_models --status"
        ),
    )
    parser.add_argument("model", nargs="?", choices=tuple(MODEL_SPECS), help="要下载的模型 id")
    parser.add_argument("--status", action="store_true", help="只查询四模型安装状态")
    args = parser.parse_args(argv)

    try:
        qwen_path, whisper_path = _configured_model_paths()
        if args.status or not args.model:
            _print_models(qwen_path, whisper_path)
            if not args.model:
                print("\n下载命令：.venv\\Scripts\\python.exe -m app.download_models <模型 id>")
            return 0

        spec = MODEL_SPECS[args.model]
        print(f"准备下载：{spec.name}（{spec.download_size}）")
        target = download(
            args.model,
            _progress_printer(),
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"模型操作失败：{exc}", file=sys.stderr)
        return 1
    print(f"{spec.name} 已就绪，落点：{_display_path(target)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

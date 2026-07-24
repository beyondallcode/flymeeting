#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Command-line downloader for Flymeeting's pinned Qwen3-ASR model."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from app.model_manager import QWEN_MODEL_DIR, QWEN_MODEL_SIZE, QWEN_MODEL_URL, download_qwen


logger = logging.getLogger(__name__)


def get_model_cache_path(model_name, revision):
    """Return an existing FunASR ModelScope cache without downloading anything."""
    _ = revision
    short_name = model_name.split("/")[-1]
    model_dir = Path.home() / ".cache" / "modelscope" / "hub" / "models" / "iic" / short_name
    if (model_dir / "model_quant.onnx").is_file() or (model_dir / "model.onnx").is_file():
        logger.info("使用本地 FunASR 缓存模型: %s", model_dir)
        return str(model_dir)
    raise FileNotFoundError(
        f"未找到本地 FunASR 模型缓存：{model_dir}。"
        "本命令只自动下载默认 Qwen3-ASR；FunASR 请按 README 的高级后端说明手动配置。"
    )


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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="下载、校验并安装 Flymeeting 固定版 Qwen3-ASR 三文件"
    )
    parser.parse_args(argv)
    print(f"下载来源：{QWEN_MODEL_URL}")
    print(f"下载大小：约 {QWEN_MODEL_SIZE / 1_000_000_000:.1f} GB")
    print(f"安装目录：{QWEN_MODEL_DIR}")
    try:
        target = download_qwen(_progress_printer())
    except Exception as exc:  # noqa: BLE001
        print(f"模型下载失败：{exc}", file=sys.stderr)
        return 1
    print(f"Qwen3-ASR 模型已就绪：{target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

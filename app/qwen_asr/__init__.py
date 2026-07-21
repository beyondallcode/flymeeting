# coding=utf-8
"""Qwen3-ASR 推理模块（GGUF + llama.cpp）

代码移植自 CapsWriter-Offline（MIT License, Copyright (c) 2026 Haujet Zhao），
见同目录 LICENSE-CapsWriter-Offline.txt。文件保持原样未改，便于跟上游同步；
只有本 __init__.py 是我们自己的（原版会连带导入对齐器/字幕导出等用不到的模块）。

bin/ 下是 llama.cpp 的运行库（GPU 走 Vulkan，Mac 上同一套代码走 Metal）。
"""
import logging

logger = logging.getLogger("qwen_asr")

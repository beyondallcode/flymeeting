#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FunASR模型配置
统一管理模型名称、版本等配置
"""

import os

# 模型版本，可通过环境变量覆盖
MODEL_REVISION = os.environ.get("FUNASR_MODEL_REVISION", "v2.0.5")
ASR_MODEL_STANDARD = "iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-onnx"
ASR_MODEL_ENGLISH = "iic/speech_paraformer-large_asr_nat-en-16k-common-vocab10020-onnx"
ASR_MODEL_CONTEXTUAL = "iic/speech_paraformer-large-contextual_asr_nat-zh-cn-16k-common-vocab8404-onnx"

# 模型配置（默认使用 ONNX 版本，仍可通过环境变量覆盖）
MODELS = {
    "asr": {
        "name": os.environ.get(
            "FUNASR_ASR_MODEL",
            ASR_MODEL_STANDARD,
        ),
        "type": "asr",
    },
    "vad": {
        "name": os.environ.get(
            "FUNASR_VAD_MODEL",
            "iic/speech_fsmn_vad_zh-cn-16k-common-onnx",
        ),
        "type": "vad",
    },
    "punc": {
        "name": os.environ.get(
            "FUNASR_PUNC_MODEL",
            "iic/punc_ct-transformer_zh-cn-common-vocab272727-onnx",
        ),
        "type": "punc",
    },
}

# 获取模型列表（用于下载脚本）
def resolve_asr_model_name(model_variant=None):
    env_model = os.environ.get("FUNASR_ASR_MODEL")
    if env_model:
        return env_model

    variant = str(model_variant or "standard").strip().lower()
    if variant in {"english", "en", "paraformer-large-en"}:
        return ASR_MODEL_ENGLISH
    if variant in {"contextual", "hotword", "hotwords"}:
        return ASR_MODEL_CONTEXTUAL
    return ASR_MODEL_STANDARD


def get_models_for_download():
    """返回用于下载的模型配置列表"""
    return [
        {
            "name": MODELS["asr"]["name"],
            "type": "asr",
        },
        {
            "name": MODELS["vad"]["name"],
            "type": "vad",
        },
        {
            "name": MODELS["punc"]["name"],
            "type": "punc",
        },
    ]


"""Configuration helpers for the Flymeeting runtime."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

from app.resource_paths import (
    PROJECT_ROOT,
    dictionary_path_candidates,
    resolve_data_root,
    resolve_dictionary_path,
    resolve_runtime_data_dirs,
)
from app.runtime_profile import assert_profile_path, bind_runtime_profile


logger = logging.getLogger(__name__)


DEFAULT_CONFIG: Dict[str, Any] = {
    "hotkeys": {
        "toggle": "f2",
        "continuous_toggle": "f2",
        "continuous_interval": 60,
        "continuous_silence": 1,
    },
    "audio": {
        "sample_rate": 16000,
        "block_ms": 20,
        "device": None,
        # 单次录音的最大大小（字节），默认20MB
        # 达到此限制后将自动停止录音并开始转录
        "max_session_bytes": 20 * 1024 * 1024,
    },
    "vad": {
        "start_threshold": 0.02,
        "stop_threshold": 0.01,
        "min_speech_ms": 300,
        "min_silence_ms": 200,
        "pad_ms": 200,
    },
    "asr": {
        "engine": "qwen",
        "model_variant": "standard",
        "use_vad": False,
        "use_punc": True,
        "language": "zh",
        "hotword": "",
        "batch_size_s": 60.0,
        # Qwen3-ASR 第三引擎（engine: "qwen" 时生效）：
        # model_dir 指向含两个 encoder onnx + 一个 llm gguf 的目录，空=报错提示
        "qwen": {
            "model_dir": "",
            "chunk_size": 80.0,
            "temperature": 0.0,
            "llm_use_gpu": True,
        },
        "whisper": {
            "model_dir": "",
        },
    },
    "output": {
        "dedupe": True,
        "max_history": 5,
        "min_chars": 1,
        "method": "auto",
        "append_newline": False,
    },
    "dictionary": {
        # 私人词库文件路径；空值时查找 ~/FlyVocab，再查项目根目录。
        "path": "",
        # 热词=正确写法，引擎无关，共用一张主表；
        # hotwords_whisper 是给 whisper 的精选子表（224 token 预算内手挑），空则回落主表
        "hotwords": [],
        "hotwords_whisper": [],
        # 音素纠错专用精选表：只放读音独特、不会和日常词撞车的词（三字以上/带别名的
        # 英文词最安全）。不回落主表——空表=音素纠错闲置，主表只管 context 注入
        "hotwords_phoneme": [],
        # 替换表按引擎分开：规则是针对特定模型错法积累的，混用会误伤
        "replacements": [],
        "replacements_whisper": [],
        "replacements_qwen": [],
    },
    "continuous_detection": {
        "rms_threshold": 300,
        "start_confirm_seconds": 0.2,
        "pre_speech_keep_seconds": 2.5,
        # --- 采集端门限（吸收讯飞采集端做法，全本地确定性）---
        # 自适应底噪：起音门限 = max(rms_threshold, 底噪×start倍数)，环境变吵自动抬高；
        # 安静房间退化为固定 rms_threshold，行为与旧版一致
        "adaptive_floor": True,
        "floor_start_multiplier": 4.0,
        # 双阈值滞回：说话开始后改用更低的持音门限判沉默，弱音节不被误切
        "floor_keep_multiplier": 2.0,
        "max_start_threshold": 1200,
        # 人声频带判据（默认关闭）：200–3800Hz 能量占比门限。
        # 合成音频上近场人声≥0.98 分层完美，但真实麦克风实测只有 0.58~0.89
        # （2026-07-07 用户实测，0.93 阈值把真话全拦了）——必须先用日志里
        # "本段人声占比"积累本机数据、校准出个人阈值后再启用。0 = 关闭
        "voice_band_ratio_min": 0,
        # 监听空闲这么多秒完全没说话，自动收起回待机（悬浮窗回到"点击开始"）。
        # 0 = 永不自动收
        "idle_to_ready_seconds": 120,
        # 上屏关口 VAD 判官（fsmn-vad，FunASR 管线自带下载）：开启后
        # "这段值不值得转写"以模型检出的人声时长为准，与设备增益/底噪无关，
        # 取代写死的 RMS<300（低增益麦克风的真话不再被吞，响的环境噪音
        # 也拦得更准）。模型不可用时自动回落 RMS 规则。默认关闭=旧行为
        "vad_commit_check": False,
    },
    # LocalAgreement 流式上屏（仅连续模式）：边说边出字，连续两次解码一致的开头才上屏，
    # 永不退格。false = 整句模式（停顿后一次性上屏）。与流式模块使用同一套参数。
    # 内部测试功能：实测 CER 是整句模式的约两倍（2026-07-08 四格对照），
    # 不对用户开放（GUI 无开关），想试只能手改配置文件
    "streaming": {
        "enabled": False,
        "decode_interval_seconds": 0.7,
        "min_audio_seconds": 1.0,
        "show_draft": False,
        "commit_holdback_chars": 3,
        # 本段首次上屏前的活跃窗口占比闸：0.3s 分窗统计超过 rms_threshold 的窗口占比
        # （从第一个有声窗口起算，跳过预滚静音）。短促噪音只有一两个窗口响，占比过不了；
        # 真说话大部分窗口是响的。0 = 关闭此闸
        "min_active_ratio": 0.3,
        # 首字闸：本段第一次上屏前，稳定文本须达到此字数且通过噪音检查。
        # 噪音幻听短且稳定（"hello"/"来吧"），漏出首字后后续闸门全放行；
        # 对真说话只是首字晚零点几秒。0 = 关闭此闸
        "min_first_commit_chars": 4,
    },
    # 音素纠错：按读音把错字替换为 hotwords_phoneme 精选表的正确写法
    # （引擎无关，字面替换之后跑）。代码缺省关闭；阈值越高越保守。
    # 2026-07-10 实测：0.7 下主表全量词误杀集中在 0.71~0.78，真命中在 0.83+，
    # 故缺省 0.8；读音近乎全同的词（实测一例 0.94）调阈值救不了，靠选词把关
    "phoneme_correction": {
        "enabled": False,
        "threshold": 0.8,
    },
    # Runtime data root for logs / records / transcripts.
    # Empty string → %LOCALAPPDATA%\Flymeeting. Supports %VAR% and ~ expansion.
    # Fixed subdirs under the root: logs, records, transcripts.
    "data_root": "",
    "logging": {"dir": "logs", "level": "INFO"},
}


def _merge_dict(base: Dict[str, Any], overrides: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge_dict(result[key], value)
        else:
            result[key] = value
    return result


def load_config(path: Optional[str] = None) -> Dict[str, Any]:
    """Load configuration from JSON file if provided, otherwise defaults."""

    config = dict(DEFAULT_CONFIG)
    if not path:
        return config

    layout = bind_runtime_profile(PROJECT_ROOT)
    expanded_path = str(assert_profile_path(os.path.expanduser(path), layout, "config"))
    if not os.path.exists(expanded_path):
        raise FileNotFoundError(
            f"Flymeeting 配置文件不存在：{expanded_path}\n"
            "请运行 install.bat（会自动创建），或手动把 config.example.json 复制为 config.json。\n"
            "Config file missing. Run install.bat, or copy config.example.json to config.json."
        )

    try:
        with open(expanded_path, "r", encoding="utf-8") as f:
            overrides = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Flymeeting 配置文件读取失败：{expanded_path}（{exc}）") from exc

    config = _merge_dict(config, overrides)

    # The main configuration contains only the private dictionary path, not terms.
    dictionary_cfg = config.setdefault("dictionary", {})
    project_root = os.path.dirname(os.path.abspath(expanded_path))
    local_path = resolve_dictionary_path(dictionary_cfg.get("path"), project_root)
    if local_path is None:
        searched = "；".join(
            str(item) for item in dictionary_path_candidates(dictionary_cfg.get("path"), project_root)
        )
        logger.warning("未找到私人词库，继续使用空词库。已查找：%s", searched)
        return config

    try:
        with local_path.open("r", encoding="utf-8") as f:
            local_dictionary = json.load(f).get("dictionary", {})
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"私人词库读取失败：{local_path}（{exc}）") from exc

    merged = config.setdefault("dictionary", {})
    merged_fields = 0
    merged_items = 0
    for key in (
        "hotwords",
        "hotwords_whisper",
        "hotwords_phoneme",
        "replacements",
        "replacements_whisper",
        "replacements_qwen",
    ):
        extra = local_dictionary.get(key)
        if extra:
            merged[key] = list(merged.get(key) or []) + list(extra)
            merged_fields += 1
            merged_items += len(extra)
    logger.info(
        "私人词库已合并：%s（字段 %d 个，条目 %d 个；不记录内容）",
        local_path,
        merged_fields,
        merged_items,
    )

    return config


def ensure_logging_dir(config: Dict[str, Any]) -> str:
    """Ensure the logging directory exists and return its absolute path.

    Default layout: ``{data_root}/logs`` where ``data_root`` defaults to
    ``%LOCALAPPDATA%\\Flymeeting``. If ``logging.dir`` is an absolute path
    (after ``%VAR%`` / ``~`` expansion), that absolute path is used instead.
    Relative ``logging.dir`` values are joined under ``data_root`` (not the
    project tree).
    """
    data_root = resolve_data_root(config.get("data_root"))
    log_dir = (config.get("logging") or {}).get("dir", "logs")
    log_dir = os.path.expandvars(os.path.expanduser(str(log_dir)))
    if not os.path.isabs(log_dir):
        log_dir = os.path.join(str(data_root), log_dir)

    try:
        os.makedirs(log_dir, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(
            f"无法创建日志目录：{log_dir}\n"
            f"原因：{exc}\n"
            "请检查 config.json 的 data_root 是否可写；"
            "不要把 data_root 指向 OneDrive 等云同步目录。"
        ) from exc
    return log_dir


def get_runtime_data_dirs(config: Optional[Dict[str, Any]] = None):
    """Return logs/records/transcripts paths for the given (or empty) config."""
    cfg = config or {}
    return resolve_runtime_data_dirs(cfg.get("data_root"))

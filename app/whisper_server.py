#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Whisper 识别服务（faster-whisper 实现）
接口与 FunASRServer 保持一致：initialize() / transcribe_audio()
默认模型为 Belle-whisper-large-v3-zh-punct 的 CTranslate2 转换版（中文增强、带标点）
"""

import logging
import math
import os
import re
import site
import sys
import wave
from pathlib import Path

from app.resource_paths import resolve_model_dir

logger = logging.getLogger(__name__)


def _audio_log_fields(audio_path):
    path = Path(audio_path)
    suffix = path.suffix.lower()
    if not (1 < len(suffix) <= 11 and suffix[1:].isascii() and suffix[1:].isalnum()):
        suffix = "<其他>"
    try:
        exists = path.exists()
        size = path.stat().st_size if exists else None
    except OSError:
        exists = False
        size = None
    return suffix, size if size is not None else "未知", "是" if exists else "否"

# 中文增强模型（faster-whisper 格式，首次使用时从 HuggingFace 下载约 3GB，之后完全离线）
DEFAULT_WHISPER_MODEL = os.environ.get(
    "FLYMEETING_WHISPER_MODEL", "XA9/Belle-faster-whisper-large-v3-zh-punct"
)
DEFAULT_WHISPER_REVISION = os.environ.get(
    "FLYMEETING_WHISPER_REVISION", "97bbbfeeb1da2e469e620da37d56015f8e8c5f6c"
)

# 模型文件统一放在项目目录下，不落到用户全局缓存
# 简体中文引导：让输出保持简体并延续标点习惯
BASE_INITIAL_PROMPT = "以下是普通话内容，请转写为简体中文，并保留标点。"

# initial_prompt 总上限约 224 token，超限时 faster-whisper 只保留末尾、砍掉开头。
# 热词超预算会被截断并写日志；引导语拼在最后，保证永远不被截掉。
MAX_HOTWORD_CHARS = 150

# Whisper 在静音/噪音上的高频幻觉句（训练数据里视频结尾语），确定性黑名单。
# 段内容去标点后恰为某句的 1~N 次重复、且该段置信度不高时整段丢弃；
# 真人清晰说出这些词置信度高，不会被误杀。
HALLUCINATION_PHRASES = (
    "感谢观看", "谢谢观看", "感谢收看", "谢谢收看",
    "感谢大家观看", "谢谢大家观看", "谢谢大家", "感谢大家",
    "请不吝点赞订阅", "点赞订阅", "请点赞订阅", "别忘了点赞订阅",
    "字幕由amara社区提供", "字幕由amaraorg社区提供", "本字幕由",
    "明镜与点点栏目", "优优独播剧场", "中文字幕提供",
    "仅供学习交流", "未经允许不得转载", "我们下期再见", "下期再见",
)

# 段级静音幻觉双阈值：no_speech_prob 高「且」avg_logprob 低才丢，压低误杀
NO_SPEECH_PROB_THRESHOLD = 0.6
AVG_LOGPROB_THRESHOLD = -0.5

_PUNCT_RE = re.compile(r"[\s，。！？；：、,.!?;:~～·…\-—「」『』“”\"'（）()\[\]]+")


def _normalize_for_blacklist(text: str) -> str:
    return _PUNCT_RE.sub("", text or "").lower()


def _is_hallucination_repetition(normalized: str) -> bool:
    """段内容是否由某个黑名单短语重复 1~N 次构成（如"感谢观看感谢观看感谢观看"）"""
    if not normalized:
        return False
    for phrase in HALLUCINATION_PHRASES:
        p = _normalize_for_blacklist(phrase)
        if p and len(normalized) % len(p) == 0 and normalized == p * (len(normalized) // len(p)):
            return True
    return False


def _add_nvidia_dll_dirs() -> None:
    """把 pip 安装的 cuBLAS / cuDNN DLL 目录加入搜索路径（仅 Windows 需要）"""
    if sys.platform != "win32":
        return
    candidates = []
    for base in site.getsitepackages():
        nvidia_dir = Path(base) / "nvidia"
        if nvidia_dir.is_dir():
            candidates.extend(nvidia_dir.glob("*/bin"))
    for bin_dir in candidates:
        try:
            os.add_dll_directory(str(bin_dir))
        except OSError as exc:
            logger.debug("添加 DLL 目录失败 %s: %s", bin_dir, exc)
    # ctranslate2 通过 PATH 搜索 cuBLAS/cuDNN，仅 add_dll_directory 不够
    if candidates:
        os.environ["PATH"] = os.pathsep.join(
            [str(d) for d in candidates] + [os.environ.get("PATH", "")]
        )


class WhisperServer:
    """与 FunASRServer 同契约的 Whisper 封装"""

    def __init__(self, whisper_config=None, model_id=None, revision=None):
        cfg = dict(whisper_config or {})
        self.model_id = model_id or DEFAULT_WHISPER_MODEL
        self.revision = revision or DEFAULT_WHISPER_REVISION
        self.models_dir = resolve_model_dir(
            cfg.get("model_dir"),
            "whisper",
            allow_project_fallback=True,
        )
        self.model = None
        self.device = None
        self.compute_type = None
        self.initialized = False
        self.transcription_count = 0

    def initialize(self):
        if self.initialized:
            return {"success": True, "message": "已初始化"}

        _add_nvidia_dll_dirs()
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            error_msg = f"faster-whisper 未安装: {exc}"
            logger.error(error_msg)
            return {"success": False, "error": error_msg}

        if self.models_dir is None:
            return {
                "success": False,
                "error": "无法确定 Whisper 模型目录，请检查 config.json 的 asr.whisper.model_dir。",
            }
        os.makedirs(self.models_dir, exist_ok=True)
        logger.info("Whisper 模型目录：%s", self.models_dir)

        # 明确路径可直接指向解包后的 CTranslate2 模型；默认目录则作为 HF 下载缓存根目录。
        model_source = str(self.models_dir) if (self.models_dir / "model.bin").is_file() else self.model_id

        # 优先 GPU（int8_float16 约占 3GB 显存），失败自动回落 CPU。
        # 每档先离线加载（local_files_only：不连 huggingface 做版本检查，保护隐私），
        # 本地文件不全时才允许联网下载
        attempts = [
            ("cuda", "int8_float16", True),
            ("cuda", "int8_float16", False),
            ("cpu", "int8", True),
            ("cpu", "int8", False),
        ]
        last_error = None
        for device, compute_type, local_only in attempts:
            try:
                logger.info(
                    "正在加载 Whisper 模型 %s (device=%s, compute_type=%s, %s)...",
                    model_source, device, compute_type,
                    "离线" if local_only else "允许联网下载约3GB",
                )
                self.model = WhisperModel(
                    model_source,
                    device=device,
                    compute_type=compute_type,
                    download_root=str(self.models_dir),
                    local_files_only=local_only,
                    revision=self.revision,
                )
                self.device = device
                self.compute_type = compute_type
                self.initialized = True
                logger.info("Whisper 模型加载完成，运行设备: %s (%s)", device, compute_type)
                self._warmup()
                return {"success": True, "device": device, "compute_type": compute_type}
            except Exception as exc:
                last_error = exc
                logger.warning("Whisper 在 %s 上加载失败: %s", device, exc)

        error_msg = f"Whisper 模型加载失败: {last_error}"
        logger.error(error_msg)
        return {"success": False, "error": error_msg}

    def transcribe_audio(self, audio_path, options=None):
        """转录音频文件，返回结构与 FunASRServer.transcribe_audio 一致"""
        if not self.initialized:
            init_result = self.initialize()
            if not init_result.get("success"):
                return init_result

        if not os.path.exists(audio_path):
            return {"success": False, "error": f"音频文件不存在: {audio_path}"}

        options = options or {}
        # 热词通过 initial_prompt 注入（与 FunASR 的 hotword 选项对齐）
        hotword = str(options.get("hotword", "")).strip()
        if len(hotword) > MAX_HOTWORD_CHARS:
            logger.warning(
                "热词共 %d 字符，超出 %d 上限，超出部分不生效（请精简热词表）",
                len(hotword), MAX_HOTWORD_CHARS,
            )
            hotword = hotword[:MAX_HOTWORD_CHARS]
        initial_prompt = (f"常用词汇：{hotword}。" if hotword else "") + BASE_INITIAL_PROMPT

        try:
            logger.info(
                "开始 Whisper 转录: 扩展名=%s，字节数=%s，存在=%s",
                *_audio_log_fields(audio_path),
            )
            segments, info = self.model.transcribe(
                audio_path,
                language="zh",
                initial_prompt=initial_prompt,
                beam_size=5,
                vad_filter=True,
                # 句尾人声渐弱容易被 VAD 当静音剪掉（末尾丢字主嫌之一），
                # 把语音块尾部保护垫从默认 400ms 加大到 700ms；只延长已检出
                # 语音的边缘，不会把纯噪音段放进来
                vad_parameters={"speech_pad_ms": 700},
                # 不把上一段文本喂给下一段：幻觉句一旦出现会被当上文循环复读（"感谢观看"×N），
                # 听写场景各段独立，关掉无副作用
                condition_on_previous_text=False,
            )

            texts = []
            logprobs = []
            for segment in segments:
                normalized = _normalize_for_blacklist(segment.text)
                if not normalized:
                    continue
                # 静音幻觉段：模型自己都认为大概率没人说话，且解码置信度低
                if (
                    segment.no_speech_prob > NO_SPEECH_PROB_THRESHOLD
                    and segment.avg_logprob < AVG_LOGPROB_THRESHOLD
                ):
                    logger.info(
                        "丢弃疑似静音幻觉段 (no_speech_prob=%.2f, avg_logprob=%.2f, 文本长度=%d)",
                        segment.no_speech_prob, segment.avg_logprob, len(segment.text or ""),
                    )
                    continue
                # 黑名单幻觉句：高置信（几乎确定是用户真说的）才放行
                if _is_hallucination_repetition(normalized) and (
                    segment.no_speech_prob > 0.1 or segment.avg_logprob < -0.3
                ):
                    logger.info(
                        "丢弃黑名单幻觉段 (no_speech_prob=%.2f, avg_logprob=%.2f, 文本长度=%d)",
                        segment.no_speech_prob, segment.avg_logprob, len(segment.text or ""),
                    )
                    continue
                texts.append(segment.text)
                logprobs.append(segment.avg_logprob)
            raw_text = "".join(texts).strip()
            confidence = (
                sum(math.exp(lp) for lp in logprobs) / len(logprobs) if logprobs else 0.0
            )

            self.transcription_count += 1
            logger.info("Whisper 转录完成 [%s 字]", len(raw_text))

            return {
                "success": True,
                "text": raw_text,
                "raw_text": raw_text,
                "confidence": confidence,
                "duration": self._get_audio_duration(audio_path),
                "language": "zh-CN",
                "model_type": "whisper",
                "models": {"asr": self.model_id, "device": self.device},
            }
        except Exception as exc:
            error_msg = f"Whisper 转录失败: {exc}"
            logger.error(error_msg, exc_info=True)
            return {"success": False, "error": error_msg, "type": "transcription_error"}

    def _warmup(self):
        """用一段静音先跑一遍推理，把 CUDA 预热（约20秒）挪到启动阶段"""
        import tempfile

        try:
            fd, path = tempfile.mkstemp(prefix="whisper_warmup_", suffix=".wav")
            os.close(fd)
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(b"\x00\x00" * 16000)
            logger.info("Whisper 预热中...")
            segments, _ = self.model.transcribe(path, language="zh", beam_size=1, vad_filter=False)
            for _ in segments:
                pass
            logger.info("Whisper 预热完成")
        except Exception as exc:
            logger.warning("Whisper 预热失败（不影响使用）: %s", exc)
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    def _get_audio_duration(self, audio_path):
        try:
            with wave.open(audio_path, "rb") as wf:
                return wf.getnframes() / float(wf.getframerate())
        except Exception:
            return 0.0

    def cleanup(self):
        self.model = None
        self.initialized = False

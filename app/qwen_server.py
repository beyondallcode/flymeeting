#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Qwen3-ASR 引擎服务器（第三引擎）

与 FunASRServer / WhisperServer 同接口：initialize() + transcribe_audio(audio_path, options)，
返回结构一致，transcribe.py 按 asr.engine == "qwen" 选用。

引擎结构：ONNX 编码器（CPU）+ Qwen3-1.7B GGUF 解码器（GPU/Vulkan），自带标点。
推理代码在 app/qwen_asr/（移植自 CapsWriter-Offline，MIT）。
"""

import logging
import math
import os
import re
import time
import wave
from difflib import SequenceMatcher

import numpy as np

from app.resource_paths import model_dir_candidates


QWEN_MODEL_NAME = "qwen3-asr-1.7b"
QWEN_LEGACY_MODEL_NAME = "Qwen3-ASR"
QWEN_REQUIRED_FILES = (
    "qwen3_asr_encoder_frontend.onnx",
    "qwen3_asr_encoder_backend.onnx",
    "qwen3_asr_llm.gguf",
)

logger = logging.getLogger(__name__)

# 语言映射：Flymeeting 配置用短代码，Qwen3 的 prompt 用英文全名
LANGUAGE_MAP = {"zh": "Chinese", "en": "English", "ja": "Japanese", "ko": "Korean"}

# 熔断后返回空文本时记一条明显的日志，方便从 logs 里定位（新引擎特有病种：复读循环）
ABORT_MESSAGE = "Qwen3-ASR 熔断：检测到重复生成循环，本段结果已丢弃"

# 生成式 ASR 在极短、低信息量音频上偶尔会复述 system context（其中含热词）。
# 下面几道闸都只记录长度和原因，绝不把 prompt / 热词 / 转写正文写进日志。
# 阈值依据 07-10~07-15 日志回放：正常转写语速中位 2.7 字/s、历史最高 6.3 字/s，
# 回显语速最低 12.9 字/s；此组合对 148 条已知回显拦截 100%、正常转写误杀 0。
MAX_OUTPUT_BASE_CHARS = 80
MAX_OUTPUT_CHARS_PER_SECOND = 12
CONTEXT_ECHO_MIN_CHARS = 20
CONTEXT_ECHO_MIN_RUN = 16
CONTEXT_ECHO_MIN_RATIO = 0.65
ECHO_COVERAGE_MIN_RATE = 7.0   # 字/秒：真人说话到不了；低于此不做覆盖率比对，防误杀口播热词
ECHO_COVERAGE_MIN_RATIO = 0.6  # 输出中能被热词拼出的字符占比


def _compact_for_echo_check(value: str) -> str:
    """去掉分隔符后做 prompt 回显比对；返回值只在内存中使用。"""
    return "".join(re.findall(r"[0-9A-Za-z\u3400-\u9fff]+", value or "")).casefold()


def _suspicious_output_reason(text: str, duration: float, prompt_terms: str) -> str | None:
    """检测不可能的输出长度和热词 prompt 回显，不返回任何敏感正文。"""
    compact_text = _compact_for_echo_check(text)
    if not compact_text:
        return None

    max_chars = max(
        MAX_OUTPUT_BASE_CHARS,
        math.ceil(max(0.0, duration) * MAX_OUTPUT_CHARS_PER_SECOND) + 40,
    )
    if len(compact_text) > max_chars:
        return "output_too_long_for_audio"

    compact_prompt = _compact_for_echo_check(prompt_terms)
    if len(compact_text) < CONTEXT_ECHO_MIN_CHARS or not compact_prompt:
        return None

    match = SequenceMatcher(None, compact_text, compact_prompt, autojunk=False).find_longest_match()
    if match.size >= CONTEXT_ECHO_MIN_RUN and match.size / len(compact_text) >= CONTEXT_ECHO_MIN_RATIO:
        return "context_echo"

    # 乱序/掺话回显：连续匹配抓不到，改看输出被热词覆盖的比例。
    # 只在语速超出真人极限时启用，避免误杀用户本人连续口播热词。
    if duration > 0 and len(compact_text) / duration >= ECHO_COVERAGE_MIN_RATE:
        if _hotword_coverage(compact_text, prompt_terms) >= ECHO_COVERAGE_MIN_RATIO:
            return "context_echo_shuffled"
    return None


def _hotword_coverage(compact_text: str, prompt_terms: str) -> float:
    """compact_text 中能被热词（任意顺序、任意分隔）覆盖的字符比例。"""
    covered = [False] * len(compact_text)
    for term in set(prompt_terms.split()):
        word = _compact_for_echo_check(term)
        if len(word) < 2:  # 单字太容易撞车，不参与覆盖
            continue
        start = compact_text.find(word)
        while start >= 0:
            covered[start:start + len(word)] = [True] * len(word)
            start = compact_text.find(word, start + 1)
    return sum(covered) / len(covered)


class QwenServer:
    def __init__(self, qwen_config=None):
        cfg = dict(qwen_config or {})
        canonical = model_dir_candidates(cfg.get("model_dir"), QWEN_MODEL_NAME)
        legacy = model_dir_candidates(None, QWEN_LEGACY_MODEL_NAME)
        self.model_candidates = list(dict.fromkeys((*canonical, *legacy)))
        resolved_model_dir = next(
            (
                path
                for path in self.model_candidates
                if path.is_dir()
                and all((path / name).is_file() for name in QWEN_REQUIRED_FILES)
            ),
            None,
        )
        self.model_dir = str(resolved_model_dir) if resolved_model_dir else ""
        self.chunk_size = float(cfg.get("chunk_size", 80.0))
        # 0.0=确定性解码（同音频同输出，重复性最好）；配置项保留可调
        self.temperature = float(cfg.get("temperature", 0.0))
        self.llm_use_gpu = bool(cfg.get("llm_use_gpu", True))
        self.engine = None
        self.initialized = False
        self.transcription_count = 0

    def initialize(self):
        if self.initialized:
            return {"success": True, "message": "已初始化"}

        if not self.model_dir or not os.path.isdir(self.model_dir):
            searched = "；".join(str(path) for path in self.model_candidates)
            return {
                "success": False,
                "error": (
                    "缺少 Qwen3-ASR 模型。请下载模型，并放到 "
                    r"C:\Users\Public\FlyModels\qwen3-asr-1.7b（兼容旧目录 Qwen3-ASR），"
                    "也可在 config.json 的 asr.qwen.model_dir 指定路径。"
                    "自动下载命令：.venv\\Scripts\\python.exe -m app.download_models qwen。"
                    f"已查找：{searched}"
                ),
            }

        missing = [name for name in QWEN_REQUIRED_FILES if not os.path.isfile(os.path.join(self.model_dir, name))]
        if missing:
            return {
                "success": False,
                "error": (
                    f"Qwen3-ASR 模型文件不完整，缺少：{', '.join(missing)}；目录：{self.model_dir}。"
                    "请运行：.venv\\Scripts\\python.exe -m app.download_models qwen"
                ),
            }
        logger.info("Qwen3-ASR 模型路径：%s", self.model_dir)

        try:
            from app.qwen_asr.asr import QwenASREngine
            from app.qwen_asr.schema import ASREngineConfig
        except (ImportError, OSError) as exc:
            return {
                "success": False,
                "error": (
                    f"Qwen3-ASR 推理依赖缺失：{exc}。"
                    "请执行：python -m pip install -r requirements.txt"
                ),
            }

        try:
            start = time.time()
            config = ASREngineConfig(
                model_dir=self.model_dir,
                encoder_frontend_fn="qwen3_asr_encoder_frontend.onnx",
                encoder_backend_fn="qwen3_asr_encoder_backend.onnx",
                llm_fn="qwen3_asr_llm.gguf",
                onnx_provider="CPU",
                llm_use_gpu=self.llm_use_gpu,
                chunk_size=self.chunk_size,
                verbose=False,
                enable_aligner=False,
            )
            self.engine = QwenASREngine(config)
            self.initialized = True
            elapsed = time.time() - start
            logger.info("Qwen3-ASR 引擎加载完成，耗时 %.1fs", elapsed)
            self._warm_up()
            return {"success": True, "message": f"加载完成 ({elapsed:.1f}s)"}
        except Exception as exc:  # noqa: BLE001
            logger.error("Qwen3-ASR 初始化失败: %s", exc, exc_info=True)
            return {"success": False, "error": f"Qwen3-ASR 初始化失败: {exc}"}

    def _warm_up(self):
        """启动时跑一遍完整推理链，把一次性成本（Vulkan着色器编译、权重换页）
        在这里消化掉，避免用户第一句话卡顿。首次装机约20秒，之后有驱动缓存只需几秒。"""
        try:
            start = time.time()
            # 短+长各一发：GPU 按输入规模分桶编译计算管线，只热短的话，
            # 第一句长话仍会现场编译卡约10秒（实测）
            for seconds in (2, 15):
                dummy = np.zeros(16000 * seconds, dtype=np.float32)
                self._decode_utterance(dummy, context="", language="Chinese")
            logger.info("Qwen3-ASR 预热完成，耗时 %.1fs", time.time() - start)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Qwen3-ASR 预热失败（不影响使用，首句可能稍慢）: %s", exc)

    # 熔断重试全败时引擎会把该标记拼进文本，绝不能让它上屏
    _ABORT_MARKER = "====解码有误，强制熔断===="

    def _decode_utterance(self, audio, context, language):
        """单段直通推理：编码→拼prompt→解码，不经过批处理管线。

        引擎自带的 asr() 是给长音频文件的：每段填充到 chunk_size（80秒）再算，
        短句也要付80秒的编码+预填充账单（实测每句多花约3秒）。听写的句子远短于
        80秒，走这条不填充的直通路（同 CapsWriter 麦克风模式），2.7秒话全程约0.3秒。
        返回 (text, is_aborted, perf_dict)。
        """
        max_samples = int(self.chunk_size * 16000)
        if len(audio) > max_samples:
            logger.warning("音频超过%.0f秒，截断到上限（连续模式单段不应到此长度）", self.chunk_size)
            audio = audio[:max_samples]

        audio_embd, encode_time = self.engine.encoder.encode(audio)
        full_embd = self.engine._build_prompt_embd(
            audio_embd=audio_embd,
            prefix_text="",
            context=context,
            language=language,
        )
        res = self.engine._safe_decode(
            full_embd,
            prefix_text="",
            rollback_num=5,
            is_last_chunk=True,
            temperature=self.temperature,
            streaming=False,
        )
        text = (res.text or "").replace(self._ABORT_MARKER, "").strip()
        perf = {
            "encode_time": round(encode_time, 3),
            "prefill_time": round(res.t_prefill, 3),
            "decode_time": round(res.t_generate, 3),
            "prefill_tokens": res.n_prefill,
            "decode_tokens": res.n_generate,
        }
        return text, res.is_aborted, perf

    def transcribe_audio(self, audio_path, options=None):
        """转录音频文件，返回结构与 FunASRServer.transcribe_audio 一致"""
        if not self.initialized:
            init_result = self.initialize()
            if not init_result.get("success"):
                return init_result

        if not os.path.exists(audio_path):
            return {"success": False, "error": f"音频文件不存在: {audio_path}"}

        options = options or {}

        try:
            audio, sample_rate = self._load_wav(audio_path)
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "error": f"读取音频失败: {exc}"}

        if sample_rate != 16000:
            return {"success": False, "error": f"采样率应为16000，实际{sample_rate}"}

        duration = len(audio) / 16000.0

        # 热词走 context（system prompt）：Qwen3 生成时会倾向选用这些写法
        hotword = str(options.get("hotword", "")).strip()
        context = f"转写时优先使用以下词汇：{hotword}" if hotword else ""

        language = LANGUAGE_MAP.get(str(options.get("language", "zh")).strip().lower(), "Chinese")

        try:
            start = time.time()
            text, is_aborted, performance = self._decode_utterance(audio, context, language)
            elapsed = time.time() - start
        except Exception as exc:  # noqa: BLE001
            logger.error("Qwen3-ASR 转写失败: %s", exc, exc_info=True)
            return {"success": False, "error": f"Qwen3-ASR 转写失败: {exc}"}

        if is_aborted:
            logger.warning(ABORT_MESSAGE)
            text = ""

        suspicious_reason = _suspicious_output_reason(text, duration, hotword)
        if suspicious_reason:
            logger.warning(
                "Qwen3-ASR 隐私熔断：疑似提示泄漏，结果已丢弃 "
                "(reason=%s, 输出=%d字, 音频=%.1fs)",
                suspicious_reason,
                len(text),
                duration,
            )
            text = ""

        self.transcription_count += 1
        logger.info(
            "Qwen3-ASR 转写完成 [%d 字] 音频%.1fs 耗时%.2fs",
            len(text), duration, elapsed,
        )

        return {
            "success": True,
            "text": text,
            "raw_text": text,   # 引擎自带标点，无独立的"加标点前"文本
            "confidence": 0.0,
            "duration": duration,
            "language": options.get("language", "zh"),
            "model_type": "gguf",
            "models": {"asr": "Qwen3-ASR-1.7B (q5_k)"},
            "performance": performance,
        }

    @staticmethod
    def _load_wav(audio_path):
        """读取 16-bit PCM wav 为 float32（转写管线固定产出这个格式）"""
        with wave.open(audio_path, "rb") as wf:
            if wf.getsampwidth() != 2 or wf.getnchannels() != 1:
                raise ValueError(
                    f"仅支持16bit单声道wav，实际 {wf.getsampwidth() * 8}bit/{wf.getnchannels()}声道"
                )
            frames = wf.readframes(wf.getnframes())
            sample_rate = wf.getframerate()
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        return audio, sample_rate

    def cleanup(self):
        if self.engine is not None:
            try:
                self.engine.shutdown()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Qwen3-ASR 释放资源时出错: %s", exc)
            self.engine = None
        self.initialized = False

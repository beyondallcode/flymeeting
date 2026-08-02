"""Flymeeting: 内录/麦克风会议声音 -> 本地模型转写 -> 文字打到光标位置。

独立版。转写、词库规则和输出模块都随本项目发布，不依赖其他源码仓库。
转写进行中通过不抢焦点的悬浮条控制，避免影响目标窗口的光标。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import importlib.util
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import tkinter as tk
from tkinter import messagebox, ttk

try:
    import numpy as np
    import pyaudiowpatch as pyaudio
except ModuleNotFoundError as exc:
    raise SystemExit(
        f"Flymeeting 运行依赖缺失：{exc.name}。"
        "请执行：python -m pip install -r requirements.txt"
    ) from exc

try:
    import keyboard
except Exception:  # noqa: BLE001
    keyboard = None


APP_DIR = Path(__file__).resolve().parent
TOOLS_DIR = APP_DIR / "tools"
from app.runtime_profile import (
    bind_runtime_profile,
    ensure_profile_bootstrap,
    validate_release_runtime,
    validate_profile_schema,
)

RUNTIME_LAYOUT = bind_runtime_profile(APP_DIR)
APP_CONFIG_PATH = RUNTIME_LAYOUT.config
validate_release_runtime(RUNTIME_LAYOUT)
ensure_profile_bootstrap(RUNTIME_LAYOUT, APP_DIR / "config.example.json")
validate_profile_schema(RUNTIME_LAYOUT, require_present=True)
FFMPEG_PATH = TOOLS_DIR / "ffmpeg.exe"

# Runtime data dirs (logs / records / transcripts) live under data_root, default
# %LOCALAPPDATA%\Flymeeting — not inside the git checkout. Filled by _init_data_dirs().
DATA_ROOT: Path
LOG_DIR: Path
RECORDS_DIR: Path
TRANSCRIPTS_DIR: Path

CAPTURE_SAMPLE_RATE = 48000
ASR_SAMPLE_RATE = 16000
BLOCK_MS = 50
MONITOR_INTERVAL_SECONDS = 0.1
MP3_BITRATE = "64k"
SOURCE_SYSTEM = "system"
SOURCE_MIC = "microphone"


def engine_display_name(asr_config: dict) -> str:
    engine = str(asr_config.get("engine", "funasr")).strip().lower()
    if engine == "qwen":
        return "Qwen3-ASR"
    if engine == "whisper":
        return "Whisper"
    variant = str(asr_config.get("model_variant", "standard")).strip().lower()
    if variant in {"contextual", "hotword", "hotwords"}:
        return "FunASR 热词增强"
    return "FunASR 小巧"


DEFAULT_APP_CONFIG = {
    "hotkeys": {
        # 通用切音源：任何时候按都切（选一个别的软件不用的组合键）
        "switch_source": "ctrl+alt+m",
        # Discord 联动：只在 Discord 是前台窗口时才切音源（和 Discord 的静音键同步）
        "discord_sync": "ctrl+shift+m",
        "toggle_pause": "ctrl+shift+p",
        "stop_all": "",
    },
    "punctuation": {
        # 短停顿句号合并：段尾句号先扣住，下一段在阈值秒数内接上则改逗号，否则补回句号
        "merge_short_pause": False,
        "pause_threshold_seconds": 3.0,
    },
    "seam": {
        # 60 秒强切衔接去重：新段开头与上一段末尾重复的 1~2 个字删掉（只作用于强切段）
        "dedup_forced_cut": False,
    },
}

try:
    from app.config import load_config
    from app.funasr_server import FunASRServer
    from app.gui_dialogs import (
        HOTKEY_FIELDS,
        MODEL_LABEL_ORDER,
        MODEL_LABELS,
        MODEL_VALUES,
        DictionaryEditor,
        HotkeySettings,
        ModelManagerDialog,
    )
    from app.model_manager import (
        apply_model_id_to_asr,
        engine_name_for_model_id,
        is_installed,
        model_id_from_asr,
    )
    from app.output import type_text
    from app.resource_paths import (
        dictionary_path_candidates,
        ensure_runtime_data_dirs,
        resolve_dictionary_path,
    )
    from app.text_rules import apply_text_rules, is_noise_text, remove_repeated_noise_fragments
except ModuleNotFoundError as exc:
    raise SystemExit(
        f"Flymeeting 核心模块或依赖缺失：{exc.name}。"
        "请确认 app 目录完整，并执行：python -m pip install -r requirements.txt"
    ) from exc


def _peek_data_root_setting() -> Optional[str]:
    """Read only the data_root key from config.json (no other private fields used)."""
    try:
        if not APP_CONFIG_PATH.is_file():
            return None
        with open(APP_CONFIG_PATH, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
        value = raw.get("data_root")
        return value if isinstance(value, str) else None
    except (OSError, json.JSONDecodeError, TypeError):
        return None


def _init_data_dirs(data_root_setting: Optional[str] = None) -> None:
    """Resolve and create the log directory; set module-level path globals."""
    global DATA_ROOT, LOG_DIR, RECORDS_DIR, TRANSCRIPTS_DIR
    try:
        dirs = ensure_runtime_data_dirs(data_root_setting, create_logs=True)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc
    DATA_ROOT = dirs.root
    LOG_DIR = dirs.logs
    RECORDS_DIR = dirs.records
    TRANSCRIPTS_DIR = dirs.transcripts


_init_data_dirs(_peek_data_root_setting())
_log_handlers: list[logging.Handler] = [logging.FileHandler(LOG_DIR / "flyping_meeting.log", encoding="utf-8")]
if sys.stderr is not None:  # pythonw 启动时没有控制台
    _log_handlers.append(logging.StreamHandler())
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=_log_handlers,
)
logger = logging.getLogger("flyping_meeting")
logger.info("运行数据目录 data_root=%s", DATA_ROOT)
logger.info("运行 profile=%s", RUNTIME_LAYOUT.profile)


def validate_runtime_dependencies(config: dict) -> None:
    """Fail early with an actionable Chinese message instead of a raw import error."""

    engine = str((config.get("asr") or {}).get("engine", "funasr")).strip().lower()
    required_modules = ["librosa", "keyboard", "pyperclip"]
    if engine == "qwen":
        required_modules.extend(["gguf", "onnxruntime"])
    elif engine == "whisper":
        required_modules.append("faster_whisper")
    else:
        required_modules.extend(["funasr_onnx", "modelscope"])

    missing_modules = [name for name in required_modules if importlib.util.find_spec(name) is None]
    if missing_modules:
        raise RuntimeError(
            f"缺少 Python 依赖：{', '.join(missing_modules)}。"
            "请执行：python -m pip install -r requirements.txt"
        )

    if engine == "qwen":
        qwen_dir = APP_DIR / "app" / "qwen_asr"
        bin_dir = qwen_dir / "bin"
        required_files = [
            qwen_dir / "asr.py",
            qwen_dir / "encoder.py",
            qwen_dir / "llama.py",
            qwen_dir / "schema.py",
            bin_dir / "ggml.dll",
            bin_dir / "ggml-base.dll",
            bin_dir / "llama.dll",
        ]
        missing_files = [str(path) for path in required_files if not path.is_file()]
        if not list(bin_dir.glob("ggml-cpu-*.dll")):
            missing_files.append(str(bin_dir / "ggml-cpu-*.dll"))
        if not (bin_dir / "ggml-vulkan.dll").is_file():
            missing_files.append(str(bin_dir / "ggml-vulkan.dll"))
        if missing_files:
            raise RuntimeError(
                "Qwen3-ASR 推理运行库不完整，缺少：" + "；".join(missing_files)
            )


def load_app_config() -> dict:
    """加载 flyping_meeting 自己的配置（热键等），文件不存在则用默认值创建。"""
    config = json.loads(json.dumps(DEFAULT_APP_CONFIG))
    if APP_CONFIG_PATH.exists():
        try:
            overrides = json.loads(APP_CONFIG_PATH.read_text(encoding="utf-8"))
            for section, values in overrides.items():
                if isinstance(values, dict) and isinstance(config.get(section), dict):
                    config[section].update(values)
                else:
                    config[section] = values
        except Exception as exc:  # noqa: BLE001
            logger.error("读取 config.json 失败，使用默认配置: %s", exc)
    else:
        try:
            APP_CONFIG_PATH.write_text(
                json.dumps(DEFAULT_APP_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("写入默认 config.json 失败: %s", exc)
    return config


def _read_config_payload() -> dict:
    """Read config.json as a dict; empty/missing → defaults shell (no dictionary content)."""
    if APP_CONFIG_PATH.is_file():
        try:
            payload = json.loads(APP_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"无法读取 config.json：{exc}") from exc
    return json.loads(json.dumps(DEFAULT_APP_CONFIG))


def save_hotkeys_to_config(hotkeys: dict) -> None:
    """Merge hotkey values into config.json without dropping other sections."""
    payload = _read_config_payload()
    section = payload.setdefault("hotkeys", {})
    if not isinstance(section, dict):
        section = {}
        payload["hotkeys"] = section
    for key in ("switch_source", "discord_sync", "toggle_pause", "stop_all"):
        if key in hotkeys:
            section[key] = str(hotkeys.get(key) or "")
    APP_CONFIG_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def save_asr_selection_to_config(model_id: str, *, qwen_model_dir: Optional[str] = None) -> None:
    """Persist asr.engine / model_variant (and optional qwen path) without touching dictionary."""
    payload = _read_config_payload()
    asr = payload.setdefault("asr", {})
    if not isinstance(asr, dict):
        asr = {}
        payload["asr"] = asr
    apply_model_id_to_asr(asr, model_id)
    if qwen_model_dir is not None:
        qwen = asr.setdefault("qwen", {})
        if not isinstance(qwen, dict):
            qwen = {}
            asr["qwen"] = qwen
        qwen["model_dir"] = str(qwen_model_dir)
    APP_CONFIG_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def create_asr_server(asr_cfg: dict):
    """Construct the engine object on the main thread (FunASR registers signal handlers)."""
    engine = str(asr_cfg.get("engine", "funasr")).strip().lower()
    if engine == "whisper":
        from app.whisper_server import WhisperServer

        return WhisperServer(whisper_config=asr_cfg.get("whisper"))
    if engine == "qwen":
        from app.qwen_server import QwenServer

        return QwenServer(qwen_config=asr_cfg.get("qwen"))
    return FunASRServer(asr_model_variant=asr_cfg.get("model_variant"))


# 会议转写语气词过滤
_FILLER_PATTERNS = [
    r"[，。、！？\s]*(?:^|(?<=[，。、！？\s]))(?:嗯|呃|啊|哦|噢|唔|额|呢|吧|呀|哈|嘿|喂)[，。、！？\s]*",
    # "呃"几乎不可能是正文用字，任何位置都删（"额"等多义字不放宽，防误杀"金额"）
    r"呃+",
]
_FILLER_REGEX = re.compile("|".join(_FILLER_PATTERNS))


def _remove_fillers(text: str) -> str:
    original = text
    cleaned = _FILLER_REGEX.sub("", text).strip()
    if not cleaned:
        logger.info("全部为语气词，跳过 [%d 字]", len(original))
        return ""
    if cleaned != original:
        logger.info("已去除语气词 [%d 字 -> %d 字]", len(original), len(cleaned))
    return cleaned


@dataclass
class CaptureDevice:
    index: int
    name: str
    hostapi: str
    channels: int
    samplerate: int
    preferred: bool = False

    @property
    def label(self) -> str:
        prefix = "[推荐] " if self.preferred else ""
        return f"{prefix}{self.name} / {self.hostapi} / {self.channels}ch / {self.samplerate}Hz"


def clean_device_name(name: str) -> str:
    return name.replace(" [Loopback]", "").replace("[Loopback]", "").strip()


def list_system_loopback_devices() -> list[CaptureDevice]:
    audio = pyaudio.PyAudio()
    result: list[CaptureDevice] = []
    try:
        try:
            default_loopback = audio.get_default_wasapi_loopback()
            default_index = int(default_loopback.get("index", -1)) if default_loopback else -1
        except Exception:
            default_index = -1
        for index in range(audio.get_device_count()):
            info = audio.get_device_info_by_index(index)
            if not info.get("isLoopbackDevice"):
                continue
            channels = int(info.get("maxInputChannels", 0))
            if channels <= 0:
                continue
            result.append(
                CaptureDevice(
                    index=index,
                    name=clean_device_name(str(info.get("name", "系统声音"))),
                    hostapi="WASAPI 内录",
                    channels=channels,
                    samplerate=int(float(info.get("defaultSampleRate") or CAPTURE_SAMPLE_RATE)),
                    preferred=index == default_index,
                )
            )
    finally:
        audio.terminate()
    result.sort(key=lambda item: (not item.preferred, item.index))
    return result


def list_microphone_devices() -> list[CaptureDevice]:
    audio = pyaudio.PyAudio()
    result: list[CaptureDevice] = []
    try:
        try:
            default_index = int(audio.get_default_input_device_info().get("index", -1))
        except Exception:
            default_index = -1
        candidates: list[CaptureDevice] = []
        for index in range(audio.get_device_count()):
            info = audio.get_device_info_by_index(index)
            if info.get("isLoopbackDevice"):
                continue
            channels = int(info.get("maxInputChannels", 0))
            if channels <= 0:
                continue
            try:
                hostapi = str(audio.get_host_api_info_by_index(int(info.get("hostApi", -1))).get("name", "未知"))
            except Exception:
                hostapi = "未知"
            candidates.append(
                CaptureDevice(
                    index=index,
                    name=clean_device_name(str(info.get("name", "麦克风"))),
                    hostapi=hostapi,
                    channels=channels,
                    samplerate=int(float(info.get("defaultSampleRate") or CAPTURE_SAMPLE_RATE)),
                    preferred=False,
                )
            )
        has_wasapi = any("WASAPI" in device.hostapi for device in candidates)
        for device in candidates:
            if has_wasapi and "WASAPI" not in device.hostapi:
                continue
            device.preferred = ("WASAPI" in device.hostapi and device.samplerate == CAPTURE_SAMPLE_RATE) or (
                not has_wasapi and device.index == default_index
            )
            result.append(device)
    finally:
        audio.terminate()
    result.sort(key=lambda item: (not item.preferred, item.index))
    return result


def _foreground_process_name() -> str:
    """返回前台窗口所属进程的可执行文件名（小写），失败返回空串。"""
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = ctypes.wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name.lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception as exc:  # noqa: BLE001
        logger.debug("获取前台进程名失败: %s", exc)
    return ""


def _rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2)))


def _downsample_to_asr(samples: np.ndarray) -> np.ndarray:
    if CAPTURE_SAMPLE_RATE == ASR_SAMPLE_RATE:
        return samples.astype(np.int16)
    # 必须走带低通滤波的重采样；直接抽点会产生混叠失真，伤高频辅音识别
    import librosa

    data = samples.astype(np.float32) / 32768.0
    resampled = librosa.resample(data, orig_sr=CAPTURE_SAMPLE_RATE, target_sr=ASR_SAMPLE_RATE)
    return np.clip(resampled * 32768.0, -32768, 32767).astype(np.int16)


def find_ffmpeg() -> Optional[str]:
    if FFMPEG_PATH.exists():
        return str(FFMPEG_PATH)
    return shutil.which("ffmpeg")


def convert_wav_to_mp3(wav_path: Path, mp3_path: Path) -> bool:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return False
    command = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(wav_path),
        "-ac",
        "1",
        "-b:a",
        MP3_BITRATE,
        str(mp3_path),
    ]
    result = subprocess.run(command, capture_output=True, text=True)
    return result.returncode == 0 and mp3_path.exists() and mp3_path.stat().st_size > 0


class SourceStream:
    """单路音频流：同一时刻只采集内录或麦克风一路，可切换。

    转写用内部缓冲区；录音用独立队列，切换音源时录音不中断。
    """

    def __init__(self) -> None:
        self.audio: Optional[pyaudio.PyAudio] = None
        self.stream = None
        self.device: Optional[CaptureDevice] = None
        self.source = SOURCE_SYSTEM
        self._buffer: list[np.ndarray] = []
        self._buffer_lock = threading.Lock()
        self.recording = False
        self.record_queue: "queue.Queue[Optional[np.ndarray]]" = queue.Queue(maxsize=2400)

    @property
    def is_open(self) -> bool:
        return self.stream is not None

    def switch(self, device: CaptureDevice, source: str) -> None:
        self._close_stream()
        audio = pyaudio.PyAudio()
        channels = max(1, min(device.channels, 2))
        frames_per_buffer = max(1, int(CAPTURE_SAMPLE_RATE * BLOCK_MS / 1000))
        try:
            stream = audio.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=CAPTURE_SAMPLE_RATE,
                input=True,
                input_device_index=device.index,
                frames_per_buffer=frames_per_buffer,
                stream_callback=self._callback,
            )
        except Exception:
            audio.terminate()
            raise
        self.audio = audio
        self.stream = stream
        self.device = device
        self.source = source
        stream.start_stream()
        logger.info("音源已切换: %s / %s", source, device.name)

    def close(self) -> None:
        self._close_stream()
        self.clear_buffer(0.0)

    def _close_stream(self) -> None:
        if self.stream is not None:
            try:
                self.stream.stop_stream()
                self.stream.close()
            finally:
                self.stream = None
        if self.audio is not None:
            self.audio.terminate()
            self.audio = None

    def _callback(self, in_data, frame_count, time_info, status):  # noqa: ANN001
        arr = np.frombuffer(in_data, dtype=np.int16)
        if arr.size > frame_count:
            arr = arr.reshape(frame_count, -1).mean(axis=1).astype(np.int16)
        else:
            arr = arr.copy()
        with self._buffer_lock:
            self._buffer.append(arr)
        if self.recording:
            try:
                self.record_queue.put_nowait(arr)
            except queue.Full:
                logger.warning("录音队列已满，丢弃音频帧")
        return (None, pyaudio.paContinue)

    def get_recent_rms(self, seconds: float) -> float:
        with self._buffer_lock:
            if not self._buffer:
                return 0.0
            frames_needed = max(1, int(seconds * 1000 / BLOCK_MS))
            recent = self._buffer[-frames_needed:]
            combined = np.concatenate(recent)
        return _rms(combined)

    def clear_buffer(self, keep_seconds: float) -> None:
        with self._buffer_lock:
            if not self._buffer:
                return
            if keep_seconds <= 0:
                self._buffer.clear()
                return
            frames_to_keep = max(1, int(keep_seconds * 1000 / BLOCK_MS))
            if len(self._buffer) > frames_to_keep:
                self._buffer = self._buffer[-frames_to_keep:]

    def grab_buffer(self) -> Optional[np.ndarray]:
        with self._buffer_lock:
            if not self._buffer:
                return None
            combined = np.concatenate(self._buffer)
            self._buffer.clear()
        return combined


class RecordingWriter:
    """边录边写 WAV，48kHz 单声道，跨音源切换连续录。"""

    def __init__(self, stream: SourceStream) -> None:
        self.stream = stream
        self.wav_path: Optional[Path] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def is_recording(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, wav_path: Path) -> None:
        if self.is_recording:
            return
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        while not self.stream.record_queue.empty():
            try:
                self.stream.record_queue.get_nowait()
            except queue.Empty:
                break
        self.wav_path = wav_path
        self.stream.recording = True
        self._thread = threading.Thread(target=self._writer, args=(wav_path,), daemon=True, name="RecordingWriter")
        self._thread.start()
        logger.info("录音已开始: %s", wav_path)

    def stop(self) -> Optional[Path]:
        if not self.is_recording:
            return None
        self.stream.recording = False
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                self.stream.record_queue.put(None, timeout=0.5)
                break
            except queue.Full:
                continue
        if self._thread:
            self._thread.join(timeout=15.0)
        self._thread = None
        logger.info("录音已停止: %s", self.wav_path)
        return self.wav_path

    def _writer(self, wav_path: Path) -> None:
        with wave.open(str(wav_path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(CAPTURE_SAMPLE_RATE)
            while True:
                item = self.stream.record_queue.get()
                if item is None:
                    break
                handle.writeframes(item.astype(np.int16).tobytes())


class Transcriber:
    """后台转写：音频段 -> 本地 ASR -> 文字规则 -> 打到光标 + 本地备份。"""

    def __init__(self, config: dict, server: FunASRServer, on_status, app_config: Optional[dict] = None) -> None:
        self.config = config
        self.server = server
        self.on_status = on_status
        self.backup_path: Optional[Path] = None  # 当前场次的文本文件，会话开始时设置
        self.save_transcript = True  # 会话开始时从主窗口开关读取一次
        self._queue: "queue.Queue[Optional[tuple[np.ndarray, dict]]]" = queue.Queue(maxsize=10)
        self._thread: Optional[threading.Thread] = None
        self._running = threading.Event()
        output_cfg = config.get("output", {})
        self.output_method = output_cfg.get("method", "auto")
        self.append_newline = bool(output_cfg.get("append_newline", False))

        app_config = app_config or {}
        punct_cfg = app_config.get("punctuation", {})
        self.merge_short_pause = bool(punct_cfg.get("merge_short_pause", False))
        self.pause_threshold = float(punct_cfg.get("pause_threshold_seconds", 3.0))
        if self.merge_short_pause and self.append_newline:
            # 每段换行时扣留的句号会落到单独一行，无意义；自动停用
            logger.info("append_newline 开启，短停顿句号合并自动停用")
            self.merge_short_pause = False
        seam_cfg = app_config.get("seam", {})
        self.dedup_forced_cut = bool(seam_cfg.get("dedup_forced_cut", False))

        # 短停顿句号合并 / 强切去重的跨段状态（_punct_lock 保护，监控线程会碰）
        self._punct_lock = threading.Lock()
        self._pending_period = False           # 上一段段尾句号被扣住
        self._pending_decision: Optional[str] = None  # "，"=已定接续改逗号 / "。"=已定补回 / None=未定
        self._prev_speech_end: Optional[float] = None  # 上一段语音结束时刻（monotonic）
        self._prev_forced = False              # 上一段是否 60 秒强切
        self._prev_tail = ""                   # 上一段末尾已上屏字（去尾标点），供强切去重

    def start(self) -> None:
        if self._running.is_set():
            return
        self._running.set()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="Transcriber")
        self._thread.start()

    def stop(self) -> None:
        if not self._running.is_set():
            return
        self._running.clear()
        try:
            self._queue.put(None, timeout=0.5)
        except queue.Full:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5.0)
        self._thread = None

    def submit(
        self,
        samples: np.ndarray,
        speech_start: Optional[float] = None,
        speech_end: Optional[float] = None,
        forced: bool = False,
    ) -> None:
        meta = {"speech_start": speech_start, "speech_end": speech_end, "forced": forced}
        try:
            self._queue.put_nowait((samples, meta))
        except queue.Full:
            logger.error("转写队列已满，丢弃音频段")
            self.on_status("转写队列已满，丢弃了一段音频")

    def notify_speech_start(self, speech_start: float) -> None:
        """监控线程在检测到新一轮说话时调用：为扣住的句号定夺逗号/句号。"""
        if not self.merge_short_pause:
            return
        with self._punct_lock:
            if not self._pending_period or self._pending_decision is not None:
                return
            if self._prev_speech_end is None:
                self._pending_decision = "。"
            elif speech_start - self._prev_speech_end <= self.pause_threshold:
                self._pending_decision = "，"
            else:
                self._pending_decision = "。"

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    def _loop(self) -> None:
        while self._running.is_set():
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                self._flush_pending_period_if_due()
                continue
            if item is None:
                self._flush_pending_period(force=True)
                break
            try:
                samples, meta = item
                self._transcribe_once(samples, meta)
            except Exception as exc:  # noqa: BLE001
                logger.error("转写出错: %s", exc, exc_info=True)
            finally:
                self._queue.task_done()
        self._flush_pending_period(force=True)

    def _flush_pending_period_if_due(self) -> None:
        """空闲心跳：句号已定夺补回、或停顿超阈值且再无来话时，把扣住的句号打出去。"""
        if not self.merge_short_pause:
            return
        with self._punct_lock:
            if not self._pending_period:
                return
            if self._pending_decision == "，":
                return  # 已定接续，等下一段带着逗号一起上屏
            if self._pending_decision is None:
                if self._prev_speech_end is None:
                    return
                # 留 1 秒余量，避免和监控线程的定夺赛跑
                if time.monotonic() - self._prev_speech_end < self.pause_threshold + 1.0:
                    return
            self._pending_period = False
            self._pending_decision = None
        self._type_period()

    def _flush_pending_period(self, force: bool = False) -> None:
        """收尾（停止转写）：扣住的句号原样补回。"""
        with self._punct_lock:
            if not self._pending_period:
                return
            if not force:
                return
            self._pending_period = False
            self._pending_decision = None
        self._type_period()

    def _type_period(self) -> None:
        try:
            type_text("。", append_newline=False, method=self.output_method)
            self._backup("。")
            logger.info("停顿超阈值，补回句号")
        except Exception as exc:  # noqa: BLE001
            logger.error("补回句号失败: %s", exc)

    def _transcribe_once(self, samples: np.ndarray, meta: Optional[dict] = None) -> None:
        meta = meta or {}
        duration = samples.size / CAPTURE_SAMPLE_RATE
        if duration < 0.5:
            logger.info("音频过短 (%.2fs)，跳过", duration)
            return

        asr_samples = _downsample_to_asr(samples)
        fd, tmp_name = tempfile.mkstemp(prefix="flyping_meeting_asr_", suffix=".wav")
        os.close(fd)
        try:
            with wave.open(tmp_name, "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(ASR_SAMPLE_RATE)
                handle.writeframes(asr_samples.tobytes())

            asr_options = dict(self.config.get("asr") or {})
            hotwords = self.config.get("dictionary", {}).get("hotwords", [])
            if hotwords:
                existing = str(asr_options.get("hotword", "")).strip()
                joined = " ".join(str(item).strip() for item in hotwords if str(item).strip())
                asr_options["hotword"] = " ".join(item for item in (existing, joined) if item)

            start = time.time()
            asr_result = self.server.transcribe_audio(tmp_name, options=asr_options)
            latency = time.time() - start
        finally:
            try:
                os.remove(tmp_name)
            except OSError:
                pass

        if not asr_result.get("success"):
            logger.error("转写失败: %s", asr_result.get("error", "unknown"))
            self.on_status(f"转写失败: {asr_result.get('error', 'unknown')}")
            return

        # Flymeeting 本地文字处理链路
        text = str(asr_result.get("text", "")).strip()
        if not text:
            return
        text = _remove_fillers(text)
        if not text:
            return
        text = apply_text_rules(text, self.config).strip()
        if not text:
            return
        if is_noise_text(text, self.config):
            logger.info("疑似噪音识别结果，跳过上屏: [%d 字]", len(text))
            return
        text = remove_repeated_noise_fragments(text, self.config).strip()
        if not text:
            return
        if is_noise_text(text, self.config):
            logger.info("疑似噪音识别结果，跳过上屏: [%d 字]", len(text))
            return

        # ③ 强切衔接去重：上一段是 60 秒强切时，新段开头与上一段末尾重复的字删掉
        if self.dedup_forced_cut and self._prev_forced and self._prev_tail:
            for k in (2, 1):
                if len(text) > k and len(self._prev_tail) >= k and text[:k] == self._prev_tail[-k:]:
                    logger.info("强切衔接去重: 删除段首重复 %d 字", k)
                    text = text[k:]
                    break

        # ① 短停顿句号合并：先定夺上一段扣住的句号，再决定本段段尾句号是否扣住
        prefix = ""
        hold_period = False
        if self.merge_short_pause:
            with self._punct_lock:
                if self._pending_period:
                    decision = self._pending_decision
                    if decision is None:
                        gap = None
                        if meta.get("speech_start") is not None and self._prev_speech_end is not None:
                            gap = meta["speech_start"] - self._prev_speech_end
                        decision = "，" if (gap is not None and gap <= self.pause_threshold) else "。"
                    prefix = decision
                    self._pending_period = False
                    self._pending_decision = None
            if text.endswith("。"):
                text = text[:-1]
                hold_period = True
            if prefix == "，":
                logger.info("短停顿接续，句号改逗号")

        out_text = prefix + text

        # 跨段状态更新（去重用的末尾字取去尾标点后的正文字）
        self._prev_forced = bool(meta.get("forced"))
        if meta.get("speech_end") is not None:
            self._prev_speech_end = float(meta["speech_end"])
        tail_src = text.rstrip("，。、！？：；")
        if tail_src:
            self._prev_tail = tail_src[-2:]

        if not out_text:
            # 本段只剩一个被扣住的句号（或去重后为空），无字可上屏
            if hold_period:
                with self._punct_lock:
                    self._pending_period = True
                    self._pending_decision = None
            return

        self._backup(out_text)

        try:
            success = type_text(out_text, append_newline=self.append_newline, method=self.output_method)
        except Exception as exc:  # noqa: BLE001
            logger.error("输出失败: %s", exc)
            success = False

        if hold_period:
            with self._punct_lock:
                self._pending_period = True
                self._pending_decision = None

        text = out_text

        state = "已上屏" if success else "上屏失败，已留在剪贴板"
        logger.info("%s: [%d 字] (推理 %.2fs)", state, len(text), latency)
        self.on_status(f"{state}: {len(text)} 字")

    def _backup(self, text: str) -> None:
        if not self.save_transcript:
            return
        path = self.backup_path
        if path is None:
            try:
                TRANSCRIPTS_DIR.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                logger.error("无法创建转写稿目录 %s: %s", TRANSCRIPTS_DIR, exc)
                return
            path = TRANSCRIPTS_DIR / f"{datetime.now().strftime('%Y-%m-%d')}.md"
        else:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                logger.error("无法创建转写稿目录 %s: %s", path.parent, exc)
                return
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"[{datetime.now().strftime('%H:%M:%S')}] {text}\n")


def _round_rect_points(x1: int, y1: int, x2: int, y2: int, r: int) -> list[int]:
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def _round_rect(canvas: tk.Canvas, x1: int, y1: int, x2: int, y2: int, r: int, **kwargs) -> int:
    """绘制悬浮窗使用的平滑圆角矩形。"""
    return canvas.create_polygon(_round_rect_points(x1, y1, x2, y2, r), smooth=True, **kwargs)


class FloatingBar:
    """不抢焦点的悬浮控制条；Windows 下额外应用 WS_EX_NOACTIVATE。"""

    BG = "#1c1c1e"
    BORDER = "#3a3a3c"
    FG = "#f5f5f7"
    MUTED = "#a1a1a6"
    BTN_BG = "#3a3a3c"
    BTN_ACTIVE_HOVER = "#48484a"
    SRC_ACTIVE = "#2e7d46"
    START_BG = "#2e7d46"
    REC_ON = "#8e2a2a"
    STOP_BG = "#5c1f1f"
    DISABLED_BG = "#2a2a2c"
    DISABLED_FG = "#707074"
    DOT_IDLE = "#636366"
    DOT_SPEECH = "#ff453a"

    TRANSPARENT_KEY = "#ff00ff"
    ALPHA = 0.94
    W = 440
    H = 40
    R = 20
    MARGIN = 24  # 默认停靠右下角时距屏幕边缘的间距
    CLICK_SLOP = 12  # 按下到松开移动不超过这个像素算点击，超过算拖动

    def __init__(
        self, parent: tk.Tk, on_start, on_select_source, on_toggle_pause, on_toggle_record, on_stop, on_open_dir
    ) -> None:
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_select_source = on_select_source
        self.current_source = SOURCE_SYSTEM
        self.active = False
        self.win = tk.Toplevel(parent)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", self.ALPHA)
        self.win.attributes("-transparentcolor", self.TRANSPARENT_KEY)
        self.win.configure(bg=self.TRANSPARENT_KEY)

        self.canvas = tk.Canvas(
            self.win, width=self.W, height=self.H,
            bg=self.TRANSPARENT_KEY, highlightthickness=0, bd=0,
        )
        self.canvas.pack()
        self.surface_id = _round_rect(
            self.canvas, 1, 1, self.W - 2, self.H - 2, self.R, fill=self.BG, outline=self.BORDER
        )

        cy = self.H // 2
        self.dot_id = self.canvas.create_oval(17, cy - 4, 26, cy + 5, fill=self.DOT_IDLE, outline="")
        self.text_id = self.canvas.create_text(
            36, cy, text="空闲", anchor="w",
            font=("Microsoft YaHei UI", 9), fill=self.MUTED,
        )

        frame = tk.Frame(self.canvas, bg=self.BG)

        def make_btn(text: str, command, bg: str, width: int) -> tk.Button:
            return tk.Button(
                frame, text=text, command=command, width=width,
                bg=bg, fg=self.FG, activebackground=self.BTN_ACTIVE_HOVER, activeforeground=self.FG,
                disabledforeground=self.DISABLED_FG,
                relief=tk.FLAT, font=("Microsoft YaHei UI", 9), padx=6, pady=2,
                takefocus=0, bd=0, highlightthickness=0, cursor="hand2",
            )

        self.dir_btn = make_btn("目录", on_open_dir, self.BTN_BG, 5)
        self.dir_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.src_mic_btn = make_btn("麦克风", self._toggle_mic, self.BTN_BG, 6)
        self.src_mic_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.pause_btn = make_btn("停转写", on_toggle_pause, self.BTN_BG, 6)
        self.pause_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.record_btn = make_btn("停录音", on_toggle_record, self.REC_ON, 6)
        self.record_btn.pack(side=tk.LEFT, padx=(0, 4))
        self.stop_btn = make_btn("全停", on_stop, self.STOP_BG, 5)
        self.stop_btn.pack(side=tk.LEFT)
        self.canvas.create_window(self.W - 14, cy, window=frame, anchor="e")

        self._base_text = "空闲"
        self._flash_token = 0
        self._drag_origin: Optional[tuple[int, int]] = None
        self._press_origin: Optional[tuple[int, int]] = None
        self.canvas.bind("<ButtonPress-1>", self._start_drag)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        self.set_active(False)

    def show(self) -> None:
        screen_w = self.win.winfo_screenwidth()
        screen_h = self.win.winfo_screenheight()
        x = screen_w - self.W - self.MARGIN
        y = screen_h - self.H - 72
        geometry = f"{self.W}x{self.H}+{x}+{y}"
        # overrideredirect 窗口首次贴图可能忽略坐标（跑到左上角），显示前后各设一次
        self.win.geometry(geometry)
        self.win.deiconify()
        self.win.update_idletasks()
        self.win.geometry(geometry)
        self.win.attributes("-topmost", True)
        self._apply_noactivate()

    def hide(self) -> None:
        self.win.withdraw()

    def _set_base(self, text: str) -> None:
        """常驻文字（安静态），并取消未完成的闪现。"""
        self._base_text = text
        self._flash_token += 1
        self.canvas.itemconfig(self.text_id, text=self._base_text, fill=self.MUTED)

    def flash(self, text: str, seconds: float = 2.5) -> None:
        """事件文字短暂亮起，之后回到常驻文字。"""
        self._flash_token += 1
        token = self._flash_token
        self.canvas.itemconfig(self.text_id, text=text[:12], fill=self.FG)

        def revert() -> None:
            if token == self._flash_token:
                self.canvas.itemconfig(self.text_id, text=self._base_text, fill=self.MUTED)

        self.win.after(int(seconds * 1000), revert)

    def set_level(self, speaking: bool) -> None:
        self.canvas.itemconfig(self.dot_id, fill=self.DOT_SPEECH if speaking else self.DOT_IDLE)

    def set_active(self, active: bool) -> None:
        """尺寸按键都不动：空闲时 [全停] 原地变绿色 [开始]，其余按钮变暗。"""
        self.active = active
        controls = (self.src_mic_btn, self.pause_btn, self.record_btn)
        if active:
            for button in controls:
                button.configure(state=tk.NORMAL, cursor="hand2")
            self.stop_btn.configure(text="全停", bg=self.STOP_BG, command=self.on_stop, cursor="hand2")
            self._set_base("转写中")
            self.set_source(self.current_source)
            return
        for button in controls:
            button.configure(state=tk.DISABLED, bg=self.DISABLED_BG, cursor="arrow")
        self.stop_btn.configure(text="开始", bg=self.START_BG, command=self.on_start, cursor="hand2")
        self.canvas.itemconfig(self.dot_id, fill=self.DOT_IDLE)
        self._set_base("空闲")

    def set_source(self, source: str) -> None:
        self.current_source = source
        if not self.active:
            return
        self.src_mic_btn.configure(bg=self.SRC_ACTIVE if source == SOURCE_MIC else self.BTN_BG)

    def set_paused(self, paused: bool) -> None:
        if not self.active:
            return
        if paused:
            self.pause_btn.configure(text="续转写", bg=self.SRC_ACTIVE)
            self.canvas.itemconfig(self.dot_id, fill=self.DOT_IDLE)
            self._set_base("已暂停")
        else:
            self.pause_btn.configure(text="停转写", bg=self.BTN_BG)
            self._set_base("转写中")

    def set_recording(self, recording: bool) -> None:
        if not self.active:
            return
        if recording:
            self.record_btn.configure(text="停录音", bg=self.REC_ON)
        else:
            self.record_btn.configure(text="开录音", bg=self.BTN_BG)

    def _toggle_mic(self) -> None:
        if not self.active:
            return
        target = SOURCE_SYSTEM if self.current_source == SOURCE_MIC else SOURCE_MIC
        self.on_select_source(target)


    def _apply_noactivate(self) -> None:
        """在 Windows 上设置悬浮条为置顶且点击时不激活窗口。"""
        try:
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOPMOST = 0x00000008
            user32 = ctypes.windll.user32
            hwnd = user32.GetAncestor(self.win.winfo_id(), 2)  # GA_ROOT
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
        except Exception as exc:  # noqa: BLE001
            logger.warning("悬浮条不抢焦点样式应用失败: %s", exc)

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_origin = (event.x_root - self.win.winfo_x(), event.y_root - self.win.winfo_y())
        self._press_origin = (event.x_root, event.y_root)

    def _drag(self, event: tk.Event) -> None:
        if self._drag_origin is None:
            return
        dx, dy = self._drag_origin
        self.win.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")

    def _release(self, event: tk.Event) -> None:
        press = self._press_origin
        self._drag_origin = None
        self._press_origin = None
        if press is None:
            return
        moved = abs(event.x_root - press[0]) + abs(event.y_root - press[1])
        if moved <= self.CLICK_SLOP and not self.active:
            self.on_start()


class FlymeetingApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Flymeeting")
        self.geometry("920x260")
        self.minsize(800, 240)
        self._dictionary_window: Optional[tk.Toplevel] = None
        self._hotkey_window: Optional[tk.Toplevel] = None
        self._model_manager_window: Optional[tk.Toplevel] = None

        self.config_data = load_config(str(APP_CONFIG_PATH))
        validate_runtime_dependencies(self.config_data)
        import app as app_package

        logger.info("Flymeeting app 包路径：%s", Path(app_package.__file__).resolve())
        self.app_config = load_app_config()
        hotkeys_cfg = self.config_data.get("hotkeys", {})
        detection_cfg = self.config_data.get("continuous_detection", {})
        self.max_interval = float(hotkeys_cfg.get("continuous_interval", 60))
        self.silence_seconds = float(hotkeys_cfg.get("continuous_silence", 1))
        self.rms_threshold = float(detection_cfg.get("rms_threshold", 300))
        self.start_confirm_seconds = float(detection_cfg.get("start_confirm_seconds", 0.2))
        self.pre_speech_keep_seconds = float(detection_cfg.get("pre_speech_keep_seconds", 2.5))

        self.stream = SourceStream()
        self.recorder = RecordingWriter(self.stream)
        # 按 config 的 asr.engine 选择本仓库内的转写后端
        # 服务器构造必须在主线程（FunASR 内部注册 signal 处理器），耗时的模型加载放后台线程
        asr_cfg = self.config_data.get("asr") or {}
        self.current_model_id = model_id_from_asr(asr_cfg)
        self.engine_label = engine_display_name(asr_cfg)
        self.server = create_asr_server(asr_cfg if isinstance(asr_cfg, dict) else {})
        logger.info("识别引擎: %s (%s)", self.current_model_id, self.engine_label)
        self.transcriber: Optional[Transcriber] = None
        self.active = False
        self.paused = False
        self._model_ready = False
        self._engine_switching = False
        self.current_source = SOURCE_SYSTEM
        self._monitor_thread: Optional[threading.Thread] = None
        self.session_day_dir: Optional[Path] = None
        self.session_wavs: list[Path] = []
        self._registered_hotkeys: list = []
        self._last_model_selection = MODEL_LABELS.get(
            self.current_model_id, MODEL_LABELS["funasr_standard"]
        )

        self.system_devices: list[CaptureDevice] = []
        self.mic_devices: list[CaptureDevice] = []

        self._build_ui()
        self.bar = FloatingBar(
            self,
            on_start=self._start,
            on_select_source=self.select_source,
            on_toggle_pause=self.toggle_pause,
            on_toggle_record=self.toggle_record,
            on_stop=self.stop_all,
            on_open_dir=self.open_records_dir,
        )
        self.refresh_devices()
        self._register_hotkeys()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        threading.Thread(target=self._init_model, daemon=True, name="InitModel").start()

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.pack(fill=tk.BOTH, expand=True)
        root.columnconfigure(1, weight=1)
        root.columnconfigure(3, weight=1)

        ttk.Label(root, text="内录").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.system_combo = ttk.Combobox(root, state="readonly")
        self.system_combo.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        ttk.Label(root, text="麦克风").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.mic_combo = ttk.Combobox(root, state="readonly")
        self.mic_combo.grid(row=0, column=3, sticky="ew", padx=(0, 10))
        ttk.Button(root, text="刷新", command=self.refresh_devices, width=6).grid(row=0, column=4)

        model_row = ttk.Frame(root)
        model_row.grid(row=1, column=0, columnspan=5, sticky="ew", pady=(10, 0))
        model_row.columnconfigure(1, weight=1)
        ttk.Label(model_row, text="识别模型").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.model_variant_var = tk.StringVar(value=self._last_model_selection)
        self.model_combo = ttk.Combobox(
            model_row,
            textvariable=self.model_variant_var,
            values=[MODEL_LABELS[key] for key in MODEL_LABEL_ORDER],
            state="readonly",
            width=42,
        )
        self.model_combo.grid(row=0, column=1, sticky="ew", padx=(0, 10))
        self.model_combo.bind("<<ComboboxSelected>>", self._on_model_changed)
        ttk.Button(model_row, text="模型管理…", command=self.open_model_manager).grid(
            row=0, column=2, sticky="e"
        )

        bar = ttk.Frame(root)
        bar.grid(row=2, column=0, columnspan=5, sticky="ew", pady=(12, 0))
        self.start_btn = ttk.Button(bar, text="开始转写", command=self.toggle_active, state=tk.DISABLED)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 8))
        self.record_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="开始时录音 (WAV)", variable=self.record_var).pack(side=tk.LEFT, padx=(0, 8))
        self.transcript_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="保存转写文稿 (MD)", variable=self.transcript_var).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        self.mp3_btn = ttk.Button(bar, text="导出MP3", command=self.export_mp3, state=tk.DISABLED)
        self.mp3_btn.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(bar, text="打开保存目录", command=self.open_records_dir).pack(side=tk.LEFT, padx=(0, 8))
        # 按钮名跟着面板走：面板里既能切模型也能编词库，只写「词库」会让用户
        # 不知道模型下拉在哪
        ttk.Button(bar, text="模型 · 词库", command=self.open_dictionary).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(bar, text="快捷键", command=self.open_hotkey_settings).pack(side=tk.LEFT)
        self.source_var = tk.StringVar(value="音源: 内录")
        ttk.Label(bar, textvariable=self.source_var).pack(side=tk.RIGHT)

        self.status_var = tk.StringVar(value="正在加载识别模型…")
        status = ttk.Label(root, textvariable=self.status_var, anchor="w")
        status.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(12, 0))
        self.engine_status_label = ttk.Label(
            root,
            text=f"当前引擎：{self.engine_label}",
            foreground="#666666",
        )
        self.engine_status_label.grid(row=3, column=4, sticky="e", pady=(12, 0))

        self.hint_var = tk.StringVar()
        self._refresh_hotkey_hint()
        hint = ttk.Label(
            root,
            textvariable=self.hint_var,
            foreground="#666666",
            justify="left",
        )
        hint.grid(row=4, column=0, columnspan=5, sticky="ew", pady=(6, 0))

    def _refresh_hotkey_hint(self) -> None:
        hk = self.app_config.get("hotkeys", {})
        sw = hk.get("switch_source", "")
        ds = hk.get("discord_sync", "")
        pa = hk.get("toggle_pause", "")
        st = hk.get("stop_all", "")
        stop_part = f" / {st} 全停" if st else ""
        self.hint_var.set(
            "模型就绪后右下角出现常驻悬浮条（不抢焦点，可拖动），点绿色 [开始] 或点空白处即可开始。\n"
            f"热键: {sw or '无'} 切音源 / {ds or '无'} Discord 前台时联动切 / {pa or '无'} 停·续转写"
            f"{stop_part}（点「快捷键」可改，立即生效）。"
            "勾选 WAV 或 MD 后，按场次存到数据目录 records\\日期\\ 下"
            "（默认 %LOCALAPPDATA%\\Flymeeting）。"
        )

    # ---------- 热键 ----------

    def _register_hotkeys(self, *, report_to_user: bool = False) -> list[str]:
        """Register hotkeys from app_config. Returns human-readable failure lines."""
        failures: list[str] = []
        if keyboard is None:
            msg = "keyboard 模块不可用，热键未注册"
            logger.warning(msg)
            failures.append(msg)
            if report_to_user:
                messagebox.showwarning("快捷键", msg)
            return failures
        hotkeys_cfg = self.app_config.get("hotkeys", {})
        # 失败提示会直接进 messagebox，所以用界面上的中文标签而不是内部字段名
        labels = {key: label for key, label, _help in HOTKEY_FIELDS}
        bindings = [
            (labels["switch_source"], hotkeys_cfg.get("switch_source", ""), self._hotkey_switch_source),
            (labels["discord_sync"], hotkeys_cfg.get("discord_sync", ""), self._hotkey_discord_sync),
            (labels["toggle_pause"], hotkeys_cfg.get("toggle_pause", ""), self._hotkey_toggle_pause),
            (labels["stop_all"], hotkeys_cfg.get("stop_all", ""), self._hotkey_stop_all),
        ]
        seen: dict[str, str] = {}
        for name, combo, callback in bindings:
            combo = str(combo or "").strip().lower()
            if not combo:
                continue
            if combo in seen:
                failures.append(f"{name} 与 {seen[combo]} 重复（{combo}），已跳过后者")
                logger.warning("热键重复，跳过 %s=%s（已占用：%s）", name, combo, seen[combo])
                continue
            try:
                handle = keyboard.add_hotkey(combo, callback, suppress=False)
                self._registered_hotkeys.append(handle)
                seen[combo] = name
                logger.info("热键已注册: %s=%s", name, combo)
            except Exception as exc:  # noqa: BLE001
                failures.append(f"{name}（{combo}）注册失败：{exc}")
                logger.error("注册热键 %s=%s 失败: %s", name, combo, exc)
        if report_to_user and failures:
            messagebox.showwarning(
                "部分快捷键未生效",
                "以下快捷键未能注册（可能与其它软件冲突，或写法不被支持）：\n\n"
                + "\n".join(failures)
                + "\n\n可换一组组合键后重试。",
            )
        return failures

    def _cleanup_hotkeys(self) -> None:
        if keyboard is None:
            return
        for handle in self._registered_hotkeys:
            try:
                keyboard.remove_hotkey(handle)
            except Exception:  # noqa: BLE001
                pass
        self._registered_hotkeys.clear()

    def _hotkey_switch_source(self) -> None:
        # 热键回调在 keyboard 线程，转到 Tk 主线程执行
        self.after(0, self._switch_source_from_hotkey)

    def _switch_source_from_hotkey(self) -> None:
        if not self.active:
            return
        target = SOURCE_MIC if self.current_source == SOURCE_SYSTEM else SOURCE_SYSTEM
        self.select_source(target)

    def _hotkey_discord_sync(self) -> None:
        # 只在 Discord 是前台窗口时联动切音源；在其他软件里按这个键不动作
        if not _foreground_process_name().startswith("discord"):
            return
        self.after(0, self._switch_source_from_hotkey)

    def _hotkey_toggle_pause(self) -> None:
        self.after(0, self.toggle_pause)

    def _hotkey_stop_all(self) -> None:
        self.after(0, self.stop_all)

    # ---------- 模型 ----------

    def _explicit_model_paths(self) -> tuple[Optional[str], Optional[str]]:
        asr = self.config_data.get("asr") or {}
        qwen = asr.get("qwen") if isinstance(asr.get("qwen"), dict) else {}
        whisper = asr.get("whisper") if isinstance(asr.get("whisper"), dict) else {}
        qwen_path = str(qwen.get("model_dir") or "").strip() or None
        whisper_path = str(whisper.get("model_dir") or "").strip() or None
        return qwen_path, whisper_path

    def _model_is_installed(self, model_id: str) -> bool:
        qwen_path, whisper_path = self._explicit_model_paths()
        return is_installed(
            model_id,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        )

    def _selected_model_id(self) -> str:
        return MODEL_VALUES.get(
            self.model_variant_var.get(),
            self.current_model_id or "funasr_standard",
        )

    def _set_model_combo(self, model_id: str) -> None:
        label = MODEL_LABELS.get(model_id, MODEL_LABELS["funasr_standard"])
        self.model_variant_var.set(label)
        self._last_model_selection = label

    def _sync_engine_status_label(self) -> None:
        asr = self.config_data.get("asr") or {}
        self.engine_label = engine_display_name(asr if isinstance(asr, dict) else {})
        self.engine_status_label.configure(text=f"当前引擎：{self.engine_label}")

    def _notify_dictionary_engine(self) -> None:
        window = self._dictionary_window
        if window is None or not window.winfo_exists():
            return
        engine = engine_name_for_model_id(self.current_model_id)
        apply = getattr(window, "apply_engine", None)
        if callable(apply):
            apply(engine)
        # 词库面板自己也有一个模型下拉，两边显示必须一致——包括切换被拦下后
        # 主窗口把选择弹回原值的情况，否则那边会停在一个并未生效的模型上。
        sync = getattr(window, "sync_model_label", None)
        if callable(sync):
            sync(self.model_variant_var.get())

    def _on_dictionary_model_change(self, label: str) -> None:
        """词库面板的模型下拉转交过来的切换请求。

        直接复用主窗口那条路径：设值后调 _on_model_changed，拦截规则（转写中、
        正在切换、未安装）与失败回退全都只有一份实现。
        """
        self.model_variant_var.set(label)
        self._on_model_changed()
        # 无论切成功还是被拦回，都把词库面板的下拉同步到主窗口的最终值。
        window = self._dictionary_window
        if window is not None and window.winfo_exists():
            sync = getattr(window, "sync_model_label", None)
            if callable(sync):
                sync(self.model_variant_var.get())

    def _release_server(self) -> None:
        if self.transcriber is not None:
            try:
                self.transcriber.stop()
            except Exception as exc:  # noqa: BLE001
                logger.debug("停止转写线程时出错: %s", exc)
            self.transcriber = None
        server = getattr(self, "server", None)
        if server is not None and hasattr(server, "cleanup"):
            try:
                server.cleanup()
            except Exception as exc:  # noqa: BLE001
                logger.debug("释放引擎资源时出错: %s", exc)

    def _init_model(self) -> None:
        try:
            init_result = self.server.initialize()
            if not init_result or not init_result.get("success"):
                # 只取 error 正文：整个 dict 进状态栏，用户看到的是一串大括号
                raise RuntimeError((init_result or {}).get("error") or str(init_result))
            self.transcriber = Transcriber(
                self.config_data, self.server, self._on_transcriber_status, app_config=self.app_config
            )
            self.transcriber.start()
            self.after(0, self._on_model_ready)
        except Exception as exc:  # noqa: BLE001
            logger.error("模型初始化失败: %s", exc, exc_info=True)
            self.after(0, lambda: self._on_model_failed(str(exc)))

    def _on_model_ready(self) -> None:
        self._model_ready = True
        self._engine_switching = False
        self.start_btn.configure(state=tk.NORMAL)
        self.model_combo.configure(state="readonly")
        self._sync_engine_status_label()
        self.bar.show()
        self._set_status("就绪。选择设备后点“开始转写”。")

    def _on_model_failed(self, error: str) -> None:
        self._model_ready = False
        self._engine_switching = False
        self.start_btn.configure(state=tk.DISABLED)
        self.model_combo.configure(state="readonly")
        self._set_status(f"模型初始化失败: {error}")

    def _on_model_changed(self, _event=None) -> None:
        """Handle combobox selection: install gate + hot engine switch."""
        from app.model_manager import MODEL_SPECS

        selection = self.model_variant_var.get()
        model_id = MODEL_VALUES.get(selection)
        if not model_id:
            return
        if model_id == self.current_model_id and self._model_ready:
            self._last_model_selection = selection
            return
        if self.active:
            messagebox.showwarning(
                "请先停止转写",
                "转写进行中不能切换识别模型。请先点「停止转写」或热键全停，再切换。",
            )
            self.model_variant_var.set(self._last_model_selection)
            return
        if self._engine_switching:
            messagebox.showinfo("正在切换", "上一次模型切换尚未完成，请稍候。")
            self.model_variant_var.set(self._last_model_selection)
            return
        if not self._model_is_installed(model_id):
            spec = MODEL_SPECS[model_id]
            want = messagebox.askyesno(
                "模型尚未安装",
                f"{spec.name} 尚未安装。\n\n"
                f"最大优势：{spec.advantage}\n预计下载：{spec.download_size}\n\n"
                "本程序不会在后台偷偷下载。现在只下载这个模型吗？",
            )
            self.model_variant_var.set(self._last_model_selection)
            if want:
                self.open_model_manager(download_model_id=model_id)
            return
        self._begin_engine_switch(model_id)

    def _begin_engine_switch(self, model_id: str) -> None:
        """Stop old engine, write config, construct new server, re-init in background.

        Failure policy: restore previous engine (and rewrite config). Rationale —
        the user already had a working setup; leaving them with a dead engine and
        a sticky config is worse than one extra load of the known-good model.
        """
        previous_id = self.current_model_id
        previous_asr = json.loads(json.dumps(self.config_data.get("asr") or {}))
        was_ready = self._model_ready
        self._engine_switching = True
        self._model_ready = False
        self.start_btn.configure(state=tk.DISABLED)
        self.model_combo.configure(state=tk.DISABLED)
        label = MODEL_LABELS.get(model_id, model_id)
        self._set_status(f"正在切换到 {label}…（释放旧引擎并加载新模型）")

        try:
            save_asr_selection_to_config(model_id)
        except Exception as exc:  # noqa: BLE001
            logger.error("写入 asr 配置失败: %s", exc)
            self._engine_switching = False
            self.model_combo.configure(state="readonly")
            self.model_variant_var.set(self._last_model_selection)
            if was_ready:
                self._model_ready = True
                self.start_btn.configure(state=tk.NORMAL)
            messagebox.showerror("切换失败", f"无法写入 config.json：\n{exc}")
            return

        asr = self.config_data.setdefault("asr", {})
        if not isinstance(asr, dict):
            asr = {}
            self.config_data["asr"] = asr
        apply_model_id_to_asr(asr, model_id)
        self.current_model_id = model_id
        self._last_model_selection = MODEL_LABELS.get(model_id, model_id)
        self._notify_dictionary_engine()
        self._sync_engine_status_label()

        # Validate deps for the *new* engine before tearing down the old one.
        try:
            validate_runtime_dependencies(self.config_data)
        except Exception as exc:  # noqa: BLE001
            logger.error("新引擎依赖检查失败: %s", exc)
            self._restore_engine_after_failure(previous_id, previous_asr, str(exc))
            return

        self._release_server()
        try:
            self.server = create_asr_server(asr)
        except Exception as exc:  # noqa: BLE001
            logger.error("构造新引擎失败: %s", exc)
            self._restore_engine_after_failure(previous_id, previous_asr, str(exc))
            return

        logger.info("切换识别引擎 → %s", model_id)
        threading.Thread(
            target=self._init_model_after_switch,
            args=(previous_id, previous_asr),
            daemon=True,
            name=f"SwitchModel-{model_id}",
        ).start()

    def _init_model_after_switch(self, previous_id: str, previous_asr: dict) -> None:
        try:
            init_result = self.server.initialize()
            if not init_result or not init_result.get("success"):
                raise RuntimeError((init_result or {}).get("error") or str(init_result))
            self.transcriber = Transcriber(
                self.config_data, self.server, self._on_transcriber_status, app_config=self.app_config
            )
            self.transcriber.start()
            self.after(0, self._on_model_ready)
            self.after(
                0,
                lambda: self._set_status(
                    f"已切换到 {MODEL_LABELS.get(self.current_model_id, self.current_model_id)}。就绪。"
                ),
            )
        except Exception as exc:  # noqa: BLE001
            logger.error("切换后初始化失败: %s", exc, exc_info=True)
            self.after(
                0,
                lambda err=str(exc): self._restore_engine_after_failure(
                    previous_id, previous_asr, err
                ),
            )

    def _restore_engine_after_failure(
        self, previous_id: str, previous_asr: dict, error: str
    ) -> None:
        """Reload the previous engine; if that also fails, leave start disabled."""
        self._set_status(f"切换失败，正在回退到原引擎…（{error}）")
        self._release_server()
        self.config_data["asr"] = json.loads(json.dumps(previous_asr))
        self.current_model_id = previous_id
        self._set_model_combo(previous_id)
        self._notify_dictionary_engine()
        self._sync_engine_status_label()
        try:
            save_asr_selection_to_config(previous_id)
        except Exception as exc:  # noqa: BLE001
            logger.error("回写原 asr 配置失败: %s", exc)
        try:
            self.server = create_asr_server(self.config_data.get("asr") or {})
        except Exception as exc:  # noqa: BLE001
            self._on_model_failed(f"切换失败且无法回退：{error}；回退构造失败：{exc}")
            messagebox.showerror(
                "切换失败",
                f"新模型加载失败：\n{error}\n\n回退原引擎也失败：\n{exc}\n\n"
                "请检查依赖与模型文件后重启程序。",
            )
            return

        def worker() -> None:
            try:
                init_result = self.server.initialize()
                if not init_result or not init_result.get("success"):
                    raise RuntimeError((init_result or {}).get("error") or str(init_result))
                self.transcriber = Transcriber(
                    self.config_data,
                    self.server,
                    self._on_transcriber_status,
                    app_config=self.app_config,
                )
                self.transcriber.start()

                def ok() -> None:
                    self._on_model_ready()
                    self._set_status(
                        f"切换失败已回退。新模型错误：{error}。当前仍为 "
                        f"{MODEL_LABELS.get(previous_id, previous_id)}。"
                    )
                    messagebox.showerror(
                        "切换失败（已回退）",
                        f"新模型加载失败：\n{error}\n\n已恢复为原来的识别模型。",
                    )

                self.after(0, ok)
            except Exception as restore_exc:  # noqa: BLE001
                logger.error("回退引擎初始化失败: %s", restore_exc, exc_info=True)

                def fail() -> None:
                    self._on_model_failed(
                        f"切换失败：{error}；回退也失败：{restore_exc}"
                    )
                    messagebox.showerror(
                        "切换失败",
                        f"新模型加载失败：\n{error}\n\n回退原引擎也失败：\n{restore_exc}\n\n"
                        "请检查依赖与模型文件后重启程序。",
                    )

                self.after(0, fail)

        threading.Thread(target=worker, daemon=True, name="RestoreModel").start()

    def open_model_manager(self, download_model_id: Optional[str] = None) -> None:
        if self._model_manager_window is not None and self._model_manager_window.winfo_exists():
            self._model_manager_window.lift()
            self._model_manager_window.focus_set()
            if download_model_id and hasattr(self._model_manager_window, "_download_model"):
                self._model_manager_window._download_model(download_model_id)
            return
        qwen_path, whisper_path = self._explicit_model_paths()

        def on_qwen_installed(path: Path) -> None:
            asr = self.config_data.setdefault("asr", {})
            if not isinstance(asr, dict):
                asr = {}
                self.config_data["asr"] = asr
            qwen = asr.setdefault("qwen", {})
            if not isinstance(qwen, dict):
                qwen = {}
                asr["qwen"] = qwen
            qwen["model_dir"] = str(path)
            try:
                save_asr_selection_to_config(self.current_model_id, qwen_model_dir=str(path))
            except Exception as exc:  # noqa: BLE001
                logger.warning("写入 qwen.model_dir 失败: %s", exc)

        self._model_manager_window = ModelManagerDialog(
            self,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
            current_model_id=lambda: self.current_model_id,
            is_busy=lambda: self.active or self._engine_switching,
            on_qwen_installed=on_qwen_installed,
            download_model_id=download_model_id,
        )

    # ---------- 设备 ----------

    def refresh_devices(self) -> None:
        if self.active:
            messagebox.showwarning("正在转写", "请先停止转写再刷新设备。")
            return
        self.system_devices = list_system_loopback_devices()
        self.mic_devices = list_microphone_devices()
        self.system_combo["values"] = [d.label for d in self.system_devices]
        self.mic_combo["values"] = [d.label for d in self.mic_devices]
        if self.system_devices:
            self.system_combo.current(0)
        if self.mic_devices:
            self.mic_combo.current(0)
        logger.info("设备已刷新: 内录 %d 个, 麦克风 %d 个", len(self.system_devices), len(self.mic_devices))

    def _selected_device(self, source: str) -> Optional[CaptureDevice]:
        devices = self.system_devices if source == SOURCE_SYSTEM else self.mic_devices
        combo = self.system_combo if source == SOURCE_SYSTEM else self.mic_combo
        index = combo.current()
        if index < 0 or index >= len(devices):
            return None
        return devices[index]

    # ---------- 会话 ----------

    def toggle_active(self) -> None:
        if self.active:
            self.stop_all()
        else:
            self._start()

    def _start(self) -> None:
        if self._engine_switching or not self._model_ready:
            messagebox.showwarning("模型未就绪", "识别模型仍在加载或切换中，请稍候。")
            return
        if not self._model_is_installed(self.current_model_id):
            from app.model_manager import MODEL_SPECS

            spec = MODEL_SPECS[self.current_model_id]
            messagebox.showinfo(
                "请先安装模型",
                f"{spec.name} 尚未完整安装。本程序不会在后台偷偷下载其它模型。\n\n"
                "请在「模型管理…」中完成这个模型的下载后再开始转写。",
            )
            self.open_model_manager(download_model_id=self.current_model_id)
            return
        device = self._selected_device(self.current_source)
        if device is None:
            messagebox.showwarning("缺少设备", "没有可用的音源设备。")
            return
        try:
            refreshed = load_config(str(APP_CONFIG_PATH))
            self.config_data["dictionary"] = refreshed["dictionary"]
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("词库加载失败", f"无法为本场加载词库:\n{exc}")
            return
        try:
            self.stream.switch(device, self.current_source)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("启动失败", f"无法打开音频设备:\n{exc}")
            return

        stamp = datetime.now()
        try:
            RECORDS_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(
                "无法创建录音目录",
                f"无法创建录音目录：\n{RECORDS_DIR}\n\n原因：{exc}\n\n"
                "请检查 config.json 的 data_root 是否可写；"
                "不要把 data_root 指向 OneDrive 等云同步目录。",
            )
            return
        self.session_day_dir = RECORDS_DIR / stamp.strftime("%Y-%m-%d")
        self.session_wavs = []
        if self.transcriber is not None:
            self.transcriber.save_transcript = bool(self.transcript_var.get())
            self.transcriber.backup_path = (
                self.session_day_dir / f"{stamp.strftime('%H-%M-%S')}-transcript.md"
                if self.transcriber.save_transcript
                else None
            )

        self.active = True
        self.paused = False
        self.bar.set_active(True)
        self.bar.set_paused(False)
        if self.record_var.get():
            self._start_recording()
        else:
            self.bar.set_recording(False)

        self._monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor_thread.start()
        self.start_btn.configure(text="停止转写")
        self._refresh_source_ui()
        self.iconify()
        self._set_status("转写中…")

    def stop_all(self) -> None:
        if not self.active:
            self.bar.set_active(False)
            return
        self.active = False
        if self._monitor_thread and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=2.0)
        self._monitor_thread = None
        # 停止前把剩余的说话内容提交转写
        if not self.paused:
            self._commit_segment(final=True)
        self.paused = False
        self._stop_recording()
        self.stream.close()
        self.bar.set_paused(False)
        self.bar.set_recording(False)
        self.bar.set_active(False)
        self.start_btn.configure(text="开始转写")
        if self.session_wavs:
            self.mp3_btn.configure(state=tk.NORMAL)
        pending = self.transcriber.pending if self.transcriber else 0
        parts = ["已停止。"]
        if self.session_wavs:
            parts.append(f"本场录音 {len(self.session_wavs)} 段。")
        if pending:
            parts.append(f"还有 {pending} 段在转写队列中。")
        self._set_status(" ".join(parts))

    # ---------- 录音 ----------

    def _start_recording(self) -> None:
        if self.recorder.is_recording or self.session_day_dir is None:
            return
        wav_path = self.session_day_dir / f"{datetime.now().strftime('%H-%M-%S')}-audio.wav"
        self.recorder.start(wav_path)
        self.session_wavs.append(wav_path)
        self.bar.set_recording(True)

    def _stop_recording(self) -> None:
        if not self.recorder.is_recording:
            return
        self.recorder.stop()
        self.bar.set_recording(False)

    def toggle_record(self) -> None:
        if not self.active:
            return
        if self.recorder.is_recording:
            self._stop_recording()
            self._set_status("录音已停，转写继续。")
        else:
            self._start_recording()
            self._set_status("录音已开。")

    # ---------- 转写暂停 ----------

    def toggle_pause(self) -> None:
        if not self.active:
            return
        if not self.paused:
            self._commit_segment(final=True)
            self.paused = True
            self.bar.set_paused(True)
            self._set_status("转写已暂停" + ("，录音继续。" if self.recorder.is_recording else "。"))
        else:
            self.paused = False
            self.bar.set_paused(False)
            self._set_status("转写已恢复。")

    # ---------- 音源 ----------

    def select_source(self, target: str) -> None:
        if not self.active or target == self.current_source:
            return
        device = self._selected_device(target)
        if device is None:
            messagebox.showwarning("缺少设备", "没有可用的目标音源设备。")
            return
        # 切换前先把当前音源已说的话提交转写
        if not self.paused:
            self._commit_segment(final=True)
        try:
            self.stream.switch(device, target)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("切换失败", str(exc))
            return
        self.current_source = target
        self._refresh_source_ui()

    def _refresh_source_ui(self) -> None:
        label = "麦克风" if self.current_source == SOURCE_MIC else "内录"
        self.source_var.set(f"音源: {label}")
        self.bar.set_source(self.current_source)

    # ---------- MP3 ----------

    def export_mp3(self) -> None:
        wavs = [p for p in self.session_wavs if p.exists()]
        if not wavs:
            messagebox.showwarning("没有录音", "没有可导出的录音文件。")
            return
        self.mp3_btn.configure(state=tk.DISABLED)
        self._set_status(f"正在导出 {len(wavs)} 个 MP3…")
        threading.Thread(target=self._export_mp3_worker, args=(wavs,), daemon=True).start()

    def _export_mp3_worker(self, wavs: list[Path]) -> None:
        error: Optional[str] = None
        exported: list[str] = []
        try:
            if not find_ffmpeg():
                raise RuntimeError(
                    f"未找到 ffmpeg，无法导出 MP3。请将 ffmpeg.exe 放到：{FFMPEG_PATH}"
                )
            for wav_path in wavs:
                mp3_path = wav_path.with_suffix(".mp3")
                if not convert_wav_to_mp3(wav_path, mp3_path):
                    raise RuntimeError(f"导出失败: {wav_path.name}")
                exported.append(mp3_path.name)
        except Exception as exc:  # noqa: BLE001
            logger.exception("导出 MP3 失败")
            error = str(exc)

        def finish() -> None:
            self.mp3_btn.configure(state=tk.NORMAL)
            if error is not None:
                messagebox.showerror("导出 MP3 失败", error)
                self._set_status(f"导出 MP3 失败: {error}")
            else:
                self._set_status(f"MP3 已导出: {', '.join(exported)}")

        self.after(0, finish)

    # ---------- 分段与监控 ----------

    def _commit_segment(
        self,
        final: bool = False,
        speech_start: Optional[float] = None,
        speech_end: Optional[float] = None,
        forced: bool = False,
    ) -> None:
        samples = self.stream.grab_buffer()
        if samples is None or self.transcriber is None:
            return
        rms = _rms(samples)
        if rms < self.rms_threshold:
            if final:
                logger.info("音量过低 (RMS=%.1f)，跳过", rms)
            return
        self.transcriber.submit(samples, speech_start=speech_start, speech_end=speech_end, forced=forced)

    def _monitor_loop(self) -> None:
        speech_detected = False
        speech_start_time = 0.0
        silence_start_time = 0.0
        speech_candidate_time = 0.0
        last_level_status_at = 0.0
        last_dot_state: Optional[bool] = None

        while self.active:
            time.sleep(MONITOR_INTERVAL_SECONDS)
            if not self.active or not self.stream.is_open:
                continue

            if speech_detected != last_dot_state:
                last_dot_state = speech_detected
                self.after(0, lambda s=speech_detected: self.bar.set_level(s))

            if self.paused:
                # 暂停转写：不积累缓冲、不分段；录音走独立队列不受影响
                speech_detected = False
                speech_candidate_time = 0.0
                silence_start_time = 0.0
                self.stream.clear_buffer(0.0)
                continue

            rms = self.stream.get_recent_rms(0.3)
            now = time.monotonic()
            if now - last_level_status_at >= 1.0:
                last_level_status_at = now
                pending = self.transcriber.pending if self.transcriber else 0
                suffix = f"（队列 {pending}）" if pending else ""
                rec = "● " if self.recorder.is_recording else ""
                if speech_detected:
                    self._set_status(f"{rec}正在收音: RMS {int(rms)}{suffix}")
                else:
                    self._set_status(f"{rec}等待声音: RMS {int(rms)}/{int(self.rms_threshold)}{suffix}")

            if rms >= self.rms_threshold:
                if not speech_detected:
                    if speech_candidate_time == 0.0:
                        speech_candidate_time = now
                        continue
                    if now - speech_candidate_time < self.start_confirm_seconds:
                        continue
                    speech_detected = True
                    speech_start_time = speech_candidate_time
                    logger.info("检测到声音，开始计段")
                    if self.transcriber:
                        self.transcriber.notify_speech_start(speech_start_time)
                silence_start_time = 0.0
            else:
                if not speech_detected:
                    speech_candidate_time = 0.0
                    self.stream.clear_buffer(self.pre_speech_keep_seconds)
                    continue
                if silence_start_time == 0.0:
                    silence_start_time = now
                if now - silence_start_time >= self.silence_seconds:
                    self._commit_segment(speech_start=speech_start_time, speech_end=silence_start_time)
                    speech_detected = False
                    speech_candidate_time = 0.0
                    silence_start_time = 0.0
                    continue

            if speech_detected and now - speech_start_time >= self.max_interval:
                self._commit_segment(speech_start=speech_start_time, speech_end=now, forced=True)
                speech_detected = False
                speech_candidate_time = 0.0
                silence_start_time = 0.0

    # ---------- 其他 ----------

    def open_records_dir(self) -> None:
        target = self.session_day_dir if self.session_day_dir and self.session_day_dir.exists() else RECORDS_DIR
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(
                "无法打开保存目录",
                f"无法创建目录：\n{target}\n\n原因：{exc}\n\n"
                "请检查 config.json 的 data_root 是否可写。",
            )
            return
        os.startfile(str(target))

    def _resolve_vocab_path(self) -> Path:
        """Return the private dictionary path; create a template file if missing."""
        dictionary_cfg = self.config_data.get("dictionary") or {}
        target = resolve_dictionary_path(dictionary_cfg.get("path"), APP_DIR)
        if target is None:
            configured = str(dictionary_cfg.get("path") or "").strip()
            if configured:
                target = Path(os.path.expandvars(os.path.expanduser(configured)))
            else:
                target = dictionary_path_candidates(None, APP_DIR)[0]
            target.parent.mkdir(parents=True, exist_ok=True)
            example = APP_DIR / "dictionary_local.example.json"
            if example.is_file() and not target.is_file():
                shutil.copy2(example, target)
        return target

    def open_dictionary(self) -> None:
        """Open in-app dictionary editor (no longer dumps raw JSON for the user)."""
        if self._dictionary_window is not None and self._dictionary_window.winfo_exists():
            self._dictionary_window.lift()
            self._dictionary_window.focus_set()
            return
        try:
            target = self._resolve_vocab_path()
        except OSError as exc:
            messagebox.showerror("打开词库失败", f"无法定位或创建词库文件:\n{exc}")
            return
        self._dictionary_window = DictionaryEditor(
            self,
            target,
            on_saved=self._on_dictionary_saved,
            example_path=APP_DIR / "dictionary_local.example.json",
            # 跟着「识别模型」下拉，而不是让用户手选引擎
            engine=engine_name_for_model_id(self.current_model_id),
            # 面板里也放一个模型下拉：这个窗口会把主窗口挡住，只在主窗口放的话
            # 用户在词库界面里够不着，看到的就是「不能切换模型」
            model_label=self.model_variant_var.get(),
            model_labels=tuple(MODEL_LABELS[key] for key in MODEL_LABEL_ORDER),
            on_model_change=self._on_dictionary_model_change,
        )
        self._set_status(f"词库：{target}。在面板中保存后，下一场转写生效。")

    def _on_dictionary_saved(self, path: Path) -> None:
        """Keep memory dictionary in sync after editor save; next session uses it."""
        try:
            refreshed = load_config(str(APP_CONFIG_PATH))
            self.config_data["dictionary"] = refreshed["dictionary"]
        except Exception as exc:  # noqa: BLE001
            logger.error("保存后重载词库失败: %s", exc)
            messagebox.showwarning(
                "词库已写入文件",
                f"文件已保存到：\n{path}\n\n但重载进内存失败：{exc}\n"
                "请在下一场「开始转写」前确认 config / 词库路径正确。",
            )
            return
        self._set_status(f"词库已保存：{path}。下一场转写生效。")

    def open_hotkey_settings(self) -> None:
        if self._hotkey_window is not None and self._hotkey_window.winfo_exists():
            self._hotkey_window.lift()
            self._hotkey_window.focus_set()
            return
        current = dict(self.app_config.get("hotkeys") or {})
        self._hotkey_window = HotkeySettings(
            self,
            current,
            on_apply=self._apply_hotkeys,
        )

    def _apply_hotkeys(self, hotkeys: dict) -> tuple[bool, str]:
        """Persist hotkeys, re-register immediately. Returns (ok, message)."""
        try:
            save_hotkeys_to_config(hotkeys)
        except Exception as exc:  # noqa: BLE001
            logger.error("写入快捷键失败: %s", exc)
            return False, f"无法写入 config.json：{exc}"

        self.app_config.setdefault("hotkeys", {}).update(
            {key: str(hotkeys.get(key) or "") for key in ("switch_source", "discord_sync", "toggle_pause", "stop_all")}
        )
        self._cleanup_hotkeys()
        failures = self._register_hotkeys(report_to_user=False)
        self._refresh_hotkey_hint()
        if failures:
            return False, (
                "配置已保存，但部分快捷键注册失败：\n\n"
                + "\n".join(failures)
                + "\n\n已注册的键仍可用；请换一组未占用的组合键。"
            )
        self._set_status("快捷键已更新并立即生效。")
        return True, "快捷键已保存并立即生效（无需重启）。"

    def _set_status(self, text: str) -> None:
        """只更新主窗口状态栏；悬浮条保持安静，事件走 _on_transcriber_status。"""
        self.after(0, lambda: self.status_var.set(text))

    def _on_transcriber_status(self, text: str) -> None:
        """转写事件（已上屏/失败等）：主窗口常规显示，悬浮条短暂闪现。"""
        def apply() -> None:
            self.status_var.set(text)
            self.bar.flash(text)

        self.after(0, apply)

    def _on_close(self) -> None:
        try:
            if self.active:
                self.stop_all()
            self._cleanup_hotkeys()
            self._release_server()
            self.recorder.stop()
            self.stream.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("退出清理时出错: %s", exc)
        self.destroy()


if __name__ == "__main__":
    try:
        FlymeetingApp().mainloop()
    except Exception as exc:  # noqa: BLE001
        logger.exception("Flymeeting 启动失败")
        try:
            messagebox.showerror("Flymeeting 启动失败", f"{exc}\n\n请查看日志：{LOG_DIR / 'flyping_meeting.log'}")
        except Exception:  # noqa: BLE001
            pass
        raise SystemExit(f"Flymeeting 启动失败：{exc}") from exc

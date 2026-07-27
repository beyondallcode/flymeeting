"""Local text post-processing rules for Flymeeting."""

from __future__ import annotations

import logging
import re
from collections import Counter
from typing import Any


logger = logging.getLogger(__name__)


_PUNCTUATION_RE = re.compile(r"[\s，。！？；：、,.!?;:“”\"'‘’（）()\[\]【】《》<>]+")
_CHINESE_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_LONG_REPEATED_ASCII_RE = re.compile(r"([A-Za-z])\1{4,}")


def apply_text_rules(text: str, config: dict[str, Any] | None, engine: str | None = None) -> str:
    """Apply local dictionary replacement rules after ASR has produced text.

    替换表按引擎分开：规则是针对特定模型错法积累的，混用会误伤。
    engine 不传时从 config 的 asr.engine 推断（调用方引擎与配置一致的场景）；
    精转等固定引擎的工具应显式传入。
    """
    if not text or not config:
        return text

    if engine is None:
        engine = str((config.get("asr") or {}).get("engine", "funasr")).strip().lower()
    if engine == "whisper":
        key = "replacements_whisper"
    elif engine == "qwen":
        key = "replacements_qwen"
    else:
        key = "replacements"
    dictionary = config.get("dictionary", {})
    replacements = dictionary.get(key, [])

    updated = text
    applied = 0
    invalid_regex_failures = 0
    for rule in replacements:
        source, target, use_regex = _read_rule(rule)
        if not source:
            continue

        before = updated
        if use_regex:
            try:
                updated = re.sub(source, target, updated)
            except re.error as exc:
                invalid_regex_failures += 1
                logger.warning(
                    "跳过无效替换正则: %d 字规则；本次累计 %d 条；错误类型=%s",
                    len(source),
                    invalid_regex_failures,
                    type(exc).__name__,
                )
                continue
        else:
            updated = updated.replace(source, target)

        if updated != before:
            applied += 1

    if applied:
        logger.info("Applied %s text replacement rule(s)", applied)

    # 字面替换之后跑音素纠错：字面规则治"这个引擎的固定错法"，
    # 音素层治"读音像热词的任何错法"，两层互补、引擎无关
    return apply_phoneme_correction(updated, config)


# 音素纠错器缓存：热词表/阈值不变就复用（索引构建只做一次）
_phoneme_corrector = None
_phoneme_corrector_key: tuple | None = None
_phoneme_init_failures = 0
_phoneme_execution_failures = 0


def apply_phoneme_correction(text: str, config: dict[str, Any] | None) -> str:
    """按读音把"听清了音、选错了字"的片段替换为热词的正确写法。

    只用 hotwords_phoneme 精选表（不回落主表：主表是给 context 注入的全量词，
    直接拿来做替换会误杀日常词——2026-07-10 实测两例）。config 的
    phoneme_correction.enabled 控制开关，代码缺省关闭（安全值进代码的老规矩）。
    """
    global _phoneme_corrector, _phoneme_corrector_key
    global _phoneme_init_failures, _phoneme_execution_failures

    if not text or not config:
        return text
    pc_cfg = config.get("phoneme_correction") or {}
    if not pc_cfg.get("enabled", False):
        return text

    hotwords = [
        str(item).strip()
        for item in (config.get("dictionary", {}).get("hotwords_phoneme") or [])
        if str(item).strip()
    ]
    if not hotwords:
        return text

    threshold = float(pc_cfg.get("threshold", 0.7))
    cache_key = (threshold, tuple(hotwords))
    if _phoneme_corrector_key != cache_key:
        try:
            from app.phoneme_fix.hot_phoneme import PhonemeCorrector

            corrector = PhonemeCorrector(threshold=threshold)
            corrector.update_hotwords("\n".join(hotwords))
        except Exception as exc:  # noqa: BLE001
            _phoneme_init_failures += 1
            logger.warning(
                "音素纠错器初始化失败，本次配置内不再重试: 累计 %d 次；"
                "热词 %d 条、共 %d 字；错误类型=%s",
                _phoneme_init_failures,
                len(hotwords),
                sum(len(item) for item in hotwords),
                type(exc).__name__,
            )
            corrector = None
        _phoneme_corrector = corrector
        _phoneme_corrector_key = cache_key

    if _phoneme_corrector is None:
        return text

    try:
        result = _phoneme_corrector.correct(text)
    except Exception as exc:  # noqa: BLE001
        _phoneme_execution_failures += 1
        logger.warning(
            "音素纠错执行出错，返回原文: 累计 %d 次；输入 %d 字；错误类型=%s",
            _phoneme_execution_failures,
            len(text),
            type(exc).__name__,
        )
        return text

    for source, hotword, score in result.matchs:
        # 只记字数与分数，不写原文或热词正文
        logger.info(
            "音素纠错命中: %d 字 → %d 字 (%.2f)",
            len(source),
            len(hotword),
            score,
        )
    return result.text


def remove_repeated_noise_fragments(text: str, config: dict[str, Any] | None = None) -> str:
    noise_cfg = (config or {}).get("noise_filter", {})
    if noise_cfg.get("enabled", True) is False:
        return text

    parts = re.split(r"([，。！？；：、,.!?;]+)", text or "")
    cleaned_parts: list[str] = []
    for part in parts:
        if not part:
            continue
        normalized = _PUNCTUATION_RE.sub("", part)
        if normalized and _is_repeated_noise(normalized, noise_cfg):
            logger.info("Removed repeated noise fragment: [%d chars]", len(part))
            continue
        cleaned_parts.append(part)

    cleaned = "".join(cleaned_parts)
    cleaned = re.sub(r"^[，。！？；：、,.!?;]+", "", cleaned)
    cleaned = re.sub(r"([，。！？；：、,.!?;]){2,}", r"\1", cleaned)
    return cleaned.strip()


def is_noise_text(text: str, config: dict[str, Any] | None = None) -> bool:
    return noise_text_reason(text, config) is not None


def noise_text_reason(text: str, config: dict[str, Any] | None = None) -> str | None:
    """返回命中的噪音规则名，未命中返回 None。日志记录规则名便于排查误杀。"""
    noise_cfg = (config or {}).get("noise_filter", {})
    if noise_cfg.get("enabled", True) is False:
        return None

    normalized = _PUNCTUATION_RE.sub("", text or "")
    if not normalized:
        return "empty"

    min_chars = int(noise_cfg.get("min_chars", 2))
    if len(normalized) < min_chars:
        return "min_chars"

    blocklist = noise_cfg.get("blocklist", [])
    if normalized in {str(item).strip() for item in blocklist if str(item).strip()}:
        return "blocklist"

    # 保险丝：足够长且字符多样的文本不可能是噪音，下面的启发式规则不适用。
    # 否则口语碎片多的真话会整段被吞（2026-07-07 日志实锤：21 字结果被拦）
    trust_chars = int(noise_cfg.get("trust_min_chars", 12))
    trust_unique = int(noise_cfg.get("trust_min_unique_chars", 6))
    if len(normalized) >= trust_chars and len(set(normalized)) >= trust_unique:
        return None

    if _is_repeated_noise(normalized, noise_cfg):
        return "repeated"

    if _is_ascii_gibberish_noise(text, noise_cfg):
        return "ascii_gibberish"

    if _is_fragmented_noise(text, noise_cfg):
        return "fragmented"

    return None


def _is_repeated_noise(normalized: str, noise_cfg: dict[str, Any]) -> bool:
    min_repeat_chars = int(noise_cfg.get("repeat_min_chars", 3))
    dominance = float(noise_cfg.get("repeat_dominance", 0.7))
    max_unique = int(noise_cfg.get("repeat_max_unique_chars", 3))
    if len(normalized) < min_repeat_chars:
        return False

    counts = Counter(normalized)
    most_common = counts.most_common(max_unique)
    most_common_count = most_common[0][1]
    if len(counts) <= max_unique and most_common_count / len(normalized) >= dominance:
        return True

    top_ratio = sum(count for _char, count in most_common) / len(normalized)
    return len(normalized) >= int(noise_cfg.get("repeat_top_min_chars", 8)) and top_ratio >= float(
        noise_cfg.get("repeat_top_ratio", 0.85)
    )


def _is_fragmented_noise(text: str, noise_cfg: dict[str, Any]) -> bool:
    fragments = [item for item in re.split(r"[，。！？；：、,.!?;]+", text) if item.strip()]
    min_fragments = int(noise_cfg.get("fragment_min_count", 5))
    if len(fragments) < min_fragments:
        return False

    short_limit = int(noise_cfg.get("fragment_short_chars", 3))
    short_fragments = 0
    repeated_fragments = 0
    for fragment in fragments:
        normalized = _PUNCTUATION_RE.sub("", fragment)
        chinese_chars = _CHINESE_RE.findall(normalized)
        if 0 < len(chinese_chars) <= short_limit:
            short_fragments += 1
        if _is_repeated_noise(normalized, noise_cfg):
            repeated_fragments += 1

    short_ratio = short_fragments / len(fragments)
    repeated_ratio = repeated_fragments / len(fragments)
    if repeated_fragments >= int(noise_cfg.get("fragment_repeat_min_count", 2)):
        return short_ratio >= float(noise_cfg.get("fragment_short_ratio", 0.5))
    return repeated_ratio >= float(noise_cfg.get("fragment_repeat_ratio", 0.3))


def _is_ascii_gibberish_noise(text: str, noise_cfg: dict[str, Any]) -> bool:
    if noise_cfg.get("ascii_gibberish_enabled", True) is False:
        return False

    if _CHINESE_RE.search(text or ""):
        return False

    letters = _ASCII_LETTER_RE.findall(text or "")
    if len(letters) < int(noise_cfg.get("ascii_gibberish_min_letters", 10)):
        return False

    compact = "".join(letters)
    longest_run = max(
        (len(match.group(0)) for match in _LONG_REPEATED_ASCII_RE.finditer(compact)),
        default=0,
    )
    if longest_run >= int(noise_cfg.get("ascii_gibberish_longest_run", 6)):
        return True

    counts = Counter(compact.lower())
    top_ratio = sum(count for _char, count in counts.most_common(3)) / len(compact)
    return top_ratio >= float(noise_cfg.get("ascii_gibberish_top_ratio", 0.88))


def _read_rule(rule: Any) -> tuple[str, str, bool]:
    if isinstance(rule, dict):
        source = str(rule.get("from", "")).strip()
        target = str(rule.get("to", ""))
        use_regex = bool(rule.get("regex", False))
        return source, target, use_regex

    if isinstance(rule, (list, tuple)) and len(rule) >= 2:
        return str(rule[0]).strip(), str(rule[1]), False

    return "", "", False

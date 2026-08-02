"""In-app dictionary, hotkey, and model-manager dialogs for Flymeeting (patterns from Flyping)."""

from __future__ import annotations

import json
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import tkinter as tk
from tkinter import filedialog, messagebox, ttk


VOCAB_KEYS = (
    "hotwords",
    "hotwords_whisper",
    "hotwords_phoneme",
    "replacements",
    "replacements_whisper",
    "replacements_qwen",
)

# 模型名带体积和适用场景（体积为 2026-07 实测；与 Flyping v0.1.0 对齐）。
MODEL_LABELS = {
    "funasr_standard": "FunASR 小巧快速（推荐·约230MB·低配也流畅）",
    "funasr_contextual": "FunASR 热词增强（约900MB·专有词更准）",
    "whisper": "Whisper 多语言（约3GB·中英混说更稳）",
    "qwen": "Qwen3-ASR 准确率优先（约2GB·中文识别最强）",
}
MODEL_LABEL_ORDER = (
    "funasr_standard",
    "funasr_contextual",
    "whisper",
    "qwen",
)
MODEL_VALUES = {MODEL_LABELS[key]: key for key in MODEL_LABEL_ORDER}

# 区域标题上的引擎名（用户不选表；当前表由主窗口「识别模型」决定）
HOTWORD_KEY_LABELS = {
    "hotwords": "全部引擎共用",
    "hotwords_whisper": "Whisper 专用",
}
REPLACEMENT_KEY_LABELS = {
    "replacements": "FunASR",
    "replacements_whisper": "Whisper",
    "replacements_qwen": "Qwen3-ASR",
}
ENGINE_DISPLAY_NAMES = {
    "qwen": "Qwen3-ASR",
    "whisper": "Whisper",
    "funasr": "FunASR",
}

# 不同引擎认错的词不一样，所以每个引擎各有一张表。面板默认落在
# config.json 里 asr.engine 实际配置的那个引擎——否则用户会在不生效的表里加词条。
ENGINE_TO_REPLACEMENT = {
    "qwen": "replacements_qwen",
    "whisper": "replacements_whisper",
    "funasr": "replacements",
}
ENGINE_TO_HOTWORD = {
    "qwen": "hotwords",
    "whisper": "hotwords_whisper",
    "funasr": "hotwords",
}


def keys_for_engine(engine: Optional[str]) -> tuple[str, str]:
    """返回 (热词表, 替换表)。未知引擎回落到共用表 + FunASR 表。"""
    name = str(engine or "").strip().lower()
    return (
        ENGINE_TO_HOTWORD.get(name, "hotwords"),
        ENGINE_TO_REPLACEMENT.get(name, "replacements"),
    )

HOTKEY_FIELDS = (
    ("switch_source", "切音源", "内录 / 麦克风切换"),
    ("discord_sync", "Discord 联动切", "仅 Discord 在前台时切音源"),
    ("toggle_pause", "停 / 续转写", "暂停或恢复识别"),
    ("stop_all", "全停", "结束整场；可留空表示不注册"),
)


def _empty_vocab() -> dict:
    return {key: [] for key in VOCAB_KEYS}


def _normalize_replacements(raw) -> list[dict]:
    """Accept list[{from,to}] or legacy dict {from: to}."""
    if not raw:
        return []
    if isinstance(raw, dict):
        return [
            {"from": str(k), "to": str(v), "regex": False}
            for k, v in raw.items()
            if str(k).strip()
        ]
    out: list[dict] = []
    if isinstance(raw, list):
        for rule in raw:
            if not isinstance(rule, dict):
                continue
            source = str(rule.get("from") or rule.get("source") or "").strip()
            target = str(rule.get("to") or rule.get("target") or "")
            if source:
                out.append(
                    {
                        "from": source,
                        "to": target,
                        "regex": bool(rule.get("regex", False)),
                    }
                )
    return out


def _normalize_hotwords(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, dict):
        # unexpected shape; ignore keys, use values if strings
        raw = list(raw.values())
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        text = str(item).strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def load_vocab_file(path: Path) -> dict:
    """Load dictionary payload from a vocab JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    dictionary = data.get("dictionary", data) if isinstance(data, dict) else {}
    if not isinstance(dictionary, dict):
        dictionary = {}
    result = _empty_vocab()
    result["hotwords"] = _normalize_hotwords(dictionary.get("hotwords"))
    result["hotwords_whisper"] = _normalize_hotwords(dictionary.get("hotwords_whisper"))
    result["hotwords_phoneme"] = _normalize_hotwords(dictionary.get("hotwords_phoneme"))
    result["replacements"] = _normalize_replacements(dictionary.get("replacements"))
    result["replacements_whisper"] = _normalize_replacements(
        dictionary.get("replacements_whisper")
    )
    result["replacements_qwen"] = _normalize_replacements(
        dictionary.get("replacements_qwen")
    )
    return result


def save_vocab_file(path: Path, dictionary: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "dictionary": {key: list(dictionary.get(key) or []) for key in VOCAB_KEYS},
        "_说明": {
            "hotwords": "全部引擎共用的正确词形。",
            "hotwords_whisper": "Whisper 专用的精简热词列表。",
            "hotwords_phoneme": "音素纠错专用的精选热词列表。",
            "replacements": "FunASR 转写后的替换规则。",
            "replacements_whisper": "Whisper 转写后的替换规则。",
            "replacements_qwen": "Qwen 转写后的替换规则。",
            "替换规则格式": '每项可使用 {"from": "错词", "to": "正确词", "regex": false}。',
            "生效": "保存后下一场转写生效（无需重启程序）。",
        },
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


class DictionaryEditor(tk.Toplevel):
    """词库编辑：热词 / 音素纠错 / 替换 三区同屏（照 Flyping 摊平，无标签页、无选表下拉）。"""

    def __init__(
        self,
        master: tk.Tk,
        vocab_path: Path,
        *,
        on_saved: Optional[Callable[[Path], None]] = None,
        example_path: Optional[Path] = None,
        engine: Optional[str] = None,
        model_label: Optional[str] = None,
        model_labels: Optional[tuple[str, ...]] = None,
        on_model_change: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(master)
        # 面板里现在既能切模型也能编词库，标题如实反映——叫「词库」会让用户
        # 找不到模型下拉，而那正是这个窗口最常用的操作之一。
        self.title("模型切换 & 词库")
        # 三区同屏：默认打开时不必滚动；窗口可缩，minsize 防塌陷
        self.geometry("720x820")
        self.minsize(640, 700)
        self.transient(master)
        self.vocab_path = Path(vocab_path)
        self.example_path = example_path
        self.on_saved = on_saved
        self._vocab = _empty_vocab()
        self._vocab_load_failed = False
        self.engine = str(engine or "").strip().lower()
        self._hotword_key, self._replacement_key = keys_for_engine(self.engine)
        self._dirty = False

        # 模型下拉：Flyping 把模型选择和词库放在同一个窗口，选完模型眼睛不用离开
        # 就能改对应的词库。会议版的词库是独立窗口，一打开就把主窗口挡住了——
        # 功能上能切，实际却够不着，用户看到的就是"不能切换模型"。
        self.model_labels = tuple(model_labels or ())
        self.on_model_change = on_model_change
        self.model_var = tk.StringVar(value=model_label or "")

        # 三区各自独立的输入状态，禁止共用 entry_var（否则热词与音素会串）
        self.hotword_entry_var = tk.StringVar()
        self.phoneme_entry_var = tk.StringVar()
        self.rule_from_var = tk.StringVar()
        self.rule_to_var = tk.StringVar()
        self.hint_var = tk.StringVar(value="")
        self.path_var = tk.StringVar(value=str(self.vocab_path))
        self.hotword_title_var = tk.StringVar()
        self.replacement_title_var = tk.StringVar()
        self.hotword_help_var = tk.StringVar()

        self._build_ui()
        self._load()
        self._update_section_titles()
        self._update_engine_hint()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # 刻意不 grab_set：Flyping 把模型下拉和词库放在同一个窗口里，切模型时词库
        # 当场跟着变。会议版拆成了主窗口 + 词库窗口，如果再设成模态，用户就得
        # 「关词库 → 切模型 → 重开词库」才能看另一个引擎的表，比 Flyping 退了一步。
        # 非模态后两窗并排，主窗口一切模型，apply_engine 立刻把这边的表跟过去。
        self.focus_set()

    def _on_model_combo(self, _event=None) -> None:
        """本面板的模型下拉：把切换请求转交主窗口，走同一套引擎切换流程。

        不在这里自己切引擎——停旧引擎、写 config、失败回退那套逻辑只应该有一份。
        主窗口切换成功后会回调 apply_engine，届时本面板的表和标题一起跟上；
        若被拦下（转写中、正在切换等），主窗口会把选择弹回去，这里也要同步复位。
        """
        if not self.on_model_change:
            return
        label = self.model_var.get()
        self.on_model_change(label)

    def sync_model_label(self, label: str) -> None:
        """主窗口的模型选择变化时同步本面板的下拉（含被拦截后的复位）。"""
        if label and label != self.model_var.get():
            self.model_var.set(label)

    def apply_engine(self, engine: Optional[str]) -> None:
        """Follow the main-window model dropdown: switch hotword/replacement tables.

        Phoneme correction is engine-independent: its list stays put; only the
        hotword and replacement section titles/contents follow the new engine.
        """
        new_engine = str(engine or "").strip().lower()
        if new_engine == self.engine:
            return
        # Persist in-memory edits for the tables currently shown before switching keys.
        self._flush_hotwords_from_ui()
        self._flush_phoneme_from_ui()
        self._flush_replacements_from_ui()
        self.engine = new_engine
        self._hotword_key, self._replacement_key = keys_for_engine(self.engine)
        self._refresh_hotword_list()
        self._refresh_replacement_table()
        # 音素表字段固定，不随引擎换内容；仍刷新标题外的 hint
        self._update_section_titles()
        self._update_engine_hint()
        self.hotword_entry_var.set("")
        self.rule_from_var.set("")
        self.rule_to_var.set("")

    def _update_section_titles(self) -> None:
        hot_label = HOTWORD_KEY_LABELS.get(self._hotword_key, "全部引擎共用")
        rep_label = REPLACEMENT_KEY_LABELS.get(self._replacement_key, "FunASR")
        self.hotword_title_var.set(f"热词词库（{hot_label}）")
        self.replacement_title_var.set(f"替换规则（{rep_label}）")
        if self._hotword_key == "hotwords_whisper":
            self.hotword_help_var.set(
                "Whisper 精选热词预算约 150 字；可留空以回落共用表。点「复制共用表」可先拷再删。"
            )
        else:
            self.hotword_help_var.set(
                "人名、产品名、专有词。Qwen / FunASR 用共用表；切到 Whisper 时显示其专用表。"
            )
        if hasattr(self, "hotword_frame"):
            self.hotword_frame.configure(text=self.hotword_title_var.get())
        if hasattr(self, "replacement_frame"):
            self.replacement_frame.configure(text=self.replacement_title_var.get())

    def _update_engine_hint(self) -> None:
        engine_label = ENGINE_DISPLAY_NAMES.get(self.engine, self.engine or "未知")
        hot_label = HOTWORD_KEY_LABELS.get(self._hotword_key, "")
        rep_label = REPLACEMENT_KEY_LABELS.get(self._replacement_key, "")
        self.hint_var.set(
            f"跟着主窗口的「识别模型」：当前引擎「{engine_label}」。"
            f"热词表「{hot_label}」、替换表「{rep_label}」随模型切换；"
            "音素纠错与引擎无关，不会随模型切换。"
            "保存后下一场转写生效，无需重启。"
        )

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.pack(fill=tk.BOTH, expand=True)
        root.columnconfigure(0, weight=1)
        # 三区可随窗口纵向伸展，但不抢彼此最小高度
        root.rowconfigure(2, weight=2)
        root.rowconfigure(3, weight=1)
        root.rowconfigure(4, weight=2)

        top = ttk.Frame(root)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        top.columnconfigure(1, weight=1)

        ttk.Label(top, text="识别模型").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.model_combo = ttk.Combobox(
            top,
            textvariable=self.model_var,
            values=list(self.model_labels),
            state="readonly" if (self.model_labels and self.on_model_change) else "disabled",
        )
        self.model_combo.grid(row=0, column=1, sticky="ew")
        self.model_combo.bind("<<ComboboxSelected>>", self._on_model_combo)

        ttk.Label(top, text="文件").grid(
            row=1, column=0, sticky="w", padx=(0, 6), pady=(6, 0)
        )
        ttk.Entry(top, textvariable=self.path_var, state="readonly").grid(
            row=1, column=1, sticky="ew", pady=(6, 0)
        )
        ttk.Label(
            root,
            textvariable=self.hint_var,
            foreground="#555555",
            wraplength=680,
            justify=tk.LEFT,
        ).grid(row=1, column=0, sticky="ew", pady=(0, 8))

        self._build_hotword_section(root)
        self._build_phoneme_section(root)
        self._build_replacement_section(root)

        buttons = ttk.Frame(root)
        buttons.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="导入…", command=self._import).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="导出…", command=self._export).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="用模板重建空表", command=self._reset_from_example).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(buttons, text="保存", command=self._save).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(buttons, text="关闭", command=self._on_close).pack(side=tk.RIGHT)

    def _build_hotword_section(self, parent: ttk.Frame) -> None:
        self.hotword_frame = ttk.LabelFrame(
            parent, text=self.hotword_title_var.get() or "热词词库", padding=8
        )
        self.hotword_frame.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
        self.hotword_frame.columnconfigure(0, weight=1)
        self.hotword_frame.rowconfigure(0, weight=1)

        body = ttk.Frame(self.hotword_frame)
        body.grid(row=0, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.hotword_list = tk.Listbox(body, height=6, exportselection=False)
        self.hotword_list.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.hotword_list.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.hotword_list.configure(yscrollcommand=scroll.set)
        self.hotword_list.bind("<<ListboxSelect>>", self._on_hotword_select)

        editor = ttk.Frame(self.hotword_frame)
        editor.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        editor.columnconfigure(0, weight=1)
        ttk.Entry(editor, textvariable=self.hotword_entry_var).grid(
            row=0, column=0, sticky="ew", padx=(0, 8)
        )
        ttk.Button(editor, text="添加/更新", command=self._upsert_hotword).grid(
            row=0, column=1, padx=(0, 6)
        )
        ttk.Button(editor, text="删除选中", command=self._delete_hotword).grid(
            row=0, column=2, padx=(0, 6)
        )
        ttk.Button(editor, text="复制共用表", command=self._copy_shared_hotwords).grid(
            row=0, column=3
        )
        ttk.Label(
            self.hotword_frame,
            textvariable=self.hotword_help_var,
            foreground="#666666",
            wraplength=660,
            justify=tk.LEFT,
        ).grid(row=2, column=0, sticky="ew", pady=(6, 0))

    def _build_phoneme_section(self, parent: ttk.Frame) -> None:
        # 音素纠错引擎无关，标题固定，不带引擎名
        phoneme_frame = ttk.LabelFrame(parent, text="音素纠错词", padding=8)
        phoneme_frame.grid(row=3, column=0, sticky="nsew", pady=(0, 8))
        phoneme_frame.columnconfigure(0, weight=1)
        phoneme_frame.rowconfigure(1, weight=1)

        ttk.Label(
            phoneme_frame,
            text="按读音纠正专有词错字，建议添加三字以上词语。英文可写：Qwen|科文（竖线后填中文谐音）。",
            foreground="#666666",
            wraplength=660,
            justify=tk.LEFT,
        ).grid(row=0, column=0, sticky="ew", pady=(0, 6))

        body = ttk.Frame(phoneme_frame)
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        self.phoneme_list = tk.Listbox(body, height=4, exportselection=False)
        self.phoneme_list.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.phoneme_list.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.phoneme_list.configure(yscrollcommand=scroll.set)
        self.phoneme_list.bind("<<ListboxSelect>>", self._on_phoneme_select)

        editor = ttk.Frame(phoneme_frame)
        editor.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        editor.columnconfigure(0, weight=1)
        ttk.Entry(editor, textvariable=self.phoneme_entry_var).grid(
            row=0, column=0, sticky="ew", padx=(0, 8)
        )
        ttk.Button(editor, text="添加/更新", command=self._upsert_phoneme).grid(
            row=0, column=1, padx=(0, 6)
        )
        ttk.Button(editor, text="删除选中", command=self._delete_phoneme).grid(
            row=0, column=2
        )

    def _build_replacement_section(self, parent: ttk.Frame) -> None:
        self.replacement_frame = ttk.LabelFrame(
            parent, text=self.replacement_title_var.get() or "替换规则", padding=8
        )
        self.replacement_frame.grid(row=4, column=0, sticky="nsew", pady=(0, 0))
        self.replacement_frame.columnconfigure(0, weight=1)
        self.replacement_frame.rowconfigure(0, weight=1)

        table_frame = ttk.Frame(self.replacement_frame)
        table_frame.grid(row=0, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        columns = ("from", "to")
        self.replacement_table = ttk.Treeview(
            table_frame, columns=columns, show="headings", height=6
        )
        self.replacement_table.heading("from", text="识别成")
        self.replacement_table.heading("to", text="替换为")
        self.replacement_table.column("from", width=260, anchor="w")
        self.replacement_table.column("to", width=260, anchor="w")
        self.replacement_table.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(
            table_frame, orient=tk.VERTICAL, command=self.replacement_table.yview
        )
        scroll.grid(row=0, column=1, sticky="ns")
        self.replacement_table.configure(yscrollcommand=scroll.set)
        self.replacement_table.bind("<<TreeviewSelect>>", self._on_rule_select)

        editor = ttk.Frame(self.replacement_frame)
        editor.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        editor.columnconfigure(1, weight=1)
        editor.columnconfigure(3, weight=1)
        ttk.Label(editor, text="识别成").grid(row=0, column=0, padx=(0, 6))
        ttk.Entry(editor, textvariable=self.rule_from_var).grid(
            row=0, column=1, sticky="ew", padx=(0, 10)
        )
        ttk.Label(editor, text="替换为").grid(row=0, column=2, padx=(0, 6))
        ttk.Entry(editor, textvariable=self.rule_to_var).grid(
            row=0, column=3, sticky="ew", padx=(0, 8)
        )
        ttk.Button(editor, text="添加/更新", command=self._upsert_rule).grid(
            row=0, column=4, padx=(0, 6)
        )
        ttk.Button(editor, text="删除选中", command=self._delete_rule).grid(row=0, column=5)

    # ----- load / flush UI -----

    def _load(self) -> None:
        self._vocab_load_failed = False
        try:
            if not self.vocab_path.is_file():
                if self.example_path and self.example_path.is_file():
                    self.vocab_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(self.example_path, self.vocab_path)
                else:
                    save_vocab_file(self.vocab_path, _empty_vocab())
            self._vocab = load_vocab_file(self.vocab_path)
        except (OSError, json.JSONDecodeError, TypeError) as exc:
            self._vocab_load_failed = True
            self._vocab = _empty_vocab()
            messagebox.showerror(
                "词库读取失败",
                f"无法读取：\n{self.vocab_path}\n\n{exc}\n\n"
                "为防止覆盖，本次不会写入该文件，请先手工修复。",
                parent=self,
            )
        self._refresh_hotword_list()
        self._refresh_phoneme_list()
        self._refresh_replacement_table()
        self._dirty = False

    def _flush_hotwords_from_ui(self) -> None:
        items: list[str] = []
        seen: set[str] = set()
        for index in range(self.hotword_list.size()):
            text = str(self.hotword_list.get(index)).strip()
            if text and text not in seen:
                seen.add(text)
                items.append(text)
        self._vocab[self._hotword_key] = items

    def _flush_phoneme_from_ui(self) -> None:
        items: list[str] = []
        seen: set[str] = set()
        for index in range(self.phoneme_list.size()):
            text = str(self.phoneme_list.get(index)).strip()
            if text and text not in seen:
                seen.add(text)
                items.append(text)
        self._vocab["hotwords_phoneme"] = items

    def _flush_replacements_from_ui(self) -> None:
        rules: list[dict] = []
        for item_id in self.replacement_table.get_children():
            source, target = self.replacement_table.item(item_id, "values")
            source = str(source).strip()
            if source:
                rules.append({"from": source, "to": str(target), "regex": False})
        self._vocab[self._replacement_key] = rules

    def _refresh_hotword_list(self) -> None:
        self.hotword_list.delete(0, tk.END)
        for text in self._vocab.get(self._hotword_key) or []:
            self.hotword_list.insert(tk.END, str(text))

    def _refresh_phoneme_list(self) -> None:
        self.phoneme_list.delete(0, tk.END)
        for text in self._vocab.get("hotwords_phoneme") or []:
            self.phoneme_list.insert(tk.END, str(text))

    def _refresh_replacement_table(self) -> None:
        self.replacement_table.delete(*self.replacement_table.get_children())
        for rule in self._vocab.get(self._replacement_key) or []:
            if isinstance(rule, dict):
                self.replacement_table.insert(
                    "",
                    tk.END,
                    values=(rule.get("from", ""), rule.get("to", "")),
                )

    def _on_hotword_select(self, _event=None) -> None:
        selected = self.hotword_list.curselection()
        if selected:
            self.hotword_entry_var.set(self.hotword_list.get(selected[0]))

    def _on_phoneme_select(self, _event=None) -> None:
        selected = self.phoneme_list.curselection()
        if selected:
            self.phoneme_entry_var.set(self.phoneme_list.get(selected[0]))

    def _on_rule_select(self, _event=None) -> None:
        selected = self.replacement_table.selection()
        if not selected:
            return
        source, target = self.replacement_table.item(selected[0], "values")
        self.rule_from_var.set(source)
        self.rule_to_var.set(target)

    def _upsert_hotword(self) -> None:
        text = self.hotword_entry_var.get().strip()
        if not text:
            messagebox.showwarning("缺少内容", "请填写热词。", parent=self)
            return
        for index in range(self.hotword_list.size()):
            if self.hotword_list.get(index) == text:
                self.hotword_list.selection_clear(0, tk.END)
                self.hotword_list.selection_set(index)
                self.hotword_entry_var.set("")
                self._dirty = True
                return
        self.hotword_list.insert(tk.END, text)
        self.hotword_entry_var.set("")
        self._dirty = True

    def _delete_hotword(self) -> None:
        for index in reversed(self.hotword_list.curselection()):
            self.hotword_list.delete(index)
        self.hotword_entry_var.set("")
        self._dirty = True

    def _upsert_phoneme(self) -> None:
        text = self.phoneme_entry_var.get().strip()
        if not text:
            messagebox.showwarning("缺少内容", "请填写音素纠错词。", parent=self)
            return
        main_part = text.split("|")[0].strip()
        if (
            len(main_part) <= 2
            and main_part
            and all("\u4e00" <= ch <= "\u9fff" for ch in main_part)
        ):
            if not messagebox.askyesno(
                "两字词风险",
                f"“{main_part}”只有两个字，读音容易和日常词撞车造成误替换。\n"
                "确定要加入音素纠错表吗？",
                parent=self,
            ):
                return
        for index in range(self.phoneme_list.size()):
            if self.phoneme_list.get(index) == text:
                self.phoneme_list.selection_clear(0, tk.END)
                self.phoneme_list.selection_set(index)
                self.phoneme_entry_var.set("")
                self._dirty = True
                return
        self.phoneme_list.insert(tk.END, text)
        self.phoneme_entry_var.set("")
        self._dirty = True

    def _delete_phoneme(self) -> None:
        for index in reversed(self.phoneme_list.curselection()):
            self.phoneme_list.delete(index)
        self.phoneme_entry_var.set("")
        self._dirty = True

    def _copy_shared_hotwords(self) -> None:
        """把共用热词表追加进当前列表（主要给 Whisper 精选子表用，与 Flyping 一致）。"""
        if self._hotword_key != "hotwords_whisper":
            messagebox.showinfo(
                "提示",
                "请先在主窗口把识别模型切到 Whisper，再复制共用热词到精选表。",
                parent=self,
            )
            return
        self._flush_hotwords_from_ui()
        existing = {
            str(self.hotword_list.get(i)).strip() for i in range(self.hotword_list.size())
        }
        added = 0
        for item in self._vocab.get("hotwords") or []:
            text = str(item).strip()
            if text and text not in existing:
                self.hotword_list.insert(tk.END, text)
                existing.add(text)
                added += 1
        self._dirty = True
        self.hint_var.set(f"已从共用表复制 {added} 条到 Whisper 精选表。")

    def _upsert_rule(self) -> None:
        source = self.rule_from_var.get().strip()
        target = self.rule_to_var.get()
        if not source:
            messagebox.showwarning("缺少内容", "请填写「识别成」。", parent=self)
            return
        for item_id in self.replacement_table.get_children():
            old_source, _old = self.replacement_table.item(item_id, "values")
            if old_source == source:
                self.replacement_table.item(item_id, values=(source, target))
                self.rule_from_var.set("")
                self.rule_to_var.set("")
                self._dirty = True
                return
        self.replacement_table.insert("", tk.END, values=(source, target))
        self.rule_from_var.set("")
        self.rule_to_var.set("")
        self._dirty = True

    def _delete_rule(self) -> None:
        for item_id in self.replacement_table.selection():
            self.replacement_table.delete(item_id)
        self.rule_from_var.set("")
        self.rule_to_var.set("")
        self._dirty = True

    def _collect_all(self) -> dict:
        self._flush_hotwords_from_ui()
        self._flush_phoneme_from_ui()
        self._flush_replacements_from_ui()
        return {key: list(self._vocab.get(key) or []) for key in VOCAB_KEYS}

    def _save(self) -> None:
        if self._vocab_load_failed:
            messagebox.showwarning(
                "词库未保存",
                f"启动时词库读取失败，本次不写入\n{self.vocab_path}\n以免覆盖原文件。",
                parent=self,
            )
            return
        dictionary = self._collect_all()
        try:
            save_vocab_file(self.vocab_path, dictionary)
        except OSError as exc:
            messagebox.showerror("保存失败", f"无法写入词库：\n{exc}", parent=self)
            return
        self._dirty = False
        self._update_engine_hint()
        self.hint_var.set(f"已保存。下一场转写生效。\n{self.vocab_path}")
        if self.on_saved:
            try:
                self.on_saved(self.vocab_path)
            except Exception as exc:  # noqa: BLE001
                messagebox.showwarning(
                    "已写入文件",
                    f"词库文件已保存，但通知主窗口刷新时出错：\n{exc}",
                    parent=self,
                )

    def _import(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="导入词库",
            filetypes=[("JSON", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            imported = load_vocab_file(Path(path))
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("导入失败", f"无法读取：\n{exc}", parent=self)
            return
        # merge into memory (all six fields)
        self._flush_hotwords_from_ui()
        self._flush_phoneme_from_ui()
        self._flush_replacements_from_ui()
        for key in ("hotwords", "hotwords_whisper", "hotwords_phoneme"):
            existing = list(self._vocab.get(key) or [])
            seen = set(existing)
            for item in imported.get(key) or []:
                text = str(item).strip()
                if text and text not in seen:
                    existing.append(text)
                    seen.add(text)
            self._vocab[key] = existing
        for key in ("replacements", "replacements_whisper", "replacements_qwen"):
            existing_list = list(self._vocab.get(key) or [])
            by_from = {
                str(r.get("from", "")).strip(): r
                for r in existing_list
                if isinstance(r, dict) and str(r.get("from", "")).strip()
            }
            for rule in imported.get(key) or []:
                if not isinstance(rule, dict):
                    continue
                source = str(rule.get("from", "")).strip()
                if not source:
                    continue
                by_from[source] = {
                    "from": source,
                    "to": str(rule.get("to", "")),
                    "regex": bool(rule.get("regex", False)),
                }
            self._vocab[key] = list(by_from.values())
        self._refresh_hotword_list()
        self._refresh_phoneme_list()
        self._refresh_replacement_table()
        self._dirty = True
        self.hint_var.set(f"已合并导入：{path}（记得点保存）")

    def _export(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="导出词库",
            defaultextension=".json",
            initialfile="flymeeting_lexicon.json",
            filetypes=[("JSON", "*.json")],
        )
        if not path:
            return
        dictionary = self._collect_all()
        target = Path(path)
        try:
            if target.exists():
                backup = target.with_suffix(
                    target.suffix + f".bak_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
                )
                shutil.copy2(target, backup)
            save_vocab_file(target, dictionary)
        except OSError as exc:
            messagebox.showerror("导出失败", f"无法写入：\n{exc}", parent=self)
            return
        self.hint_var.set(f"已导出：{path}")

    def _reset_from_example(self) -> None:
        if not messagebox.askyesno(
            "用模板重建",
            "将当前内存中的六张表清空为空列表（不会立刻写盘，需再点保存）。\n继续？",
            parent=self,
        ):
            return
        self._vocab = _empty_vocab()
        self._refresh_hotword_list()
        self._refresh_phoneme_list()
        self._refresh_replacement_table()
        self.hotword_entry_var.set("")
        self.phoneme_entry_var.set("")
        self.rule_from_var.set("")
        self.rule_to_var.set("")
        self._dirty = True

    def _on_close(self) -> None:
        if self._dirty:
            answer = messagebox.askyesnocancel(
                "未保存的修改",
                "词库有未保存的修改。是否先保存？",
                parent=self,
            )
            if answer is None:
                return
            if answer:
                self._save()
                if self._dirty:
                    return
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()


class HotkeySettings(tk.Toplevel):
    """四快捷键设置；保存后由主窗口重新注册。"""

    def __init__(
        self,
        master: tk.Tk,
        hotkeys: dict,
        *,
        on_apply: Callable[[dict], tuple[bool, str]],
    ) -> None:
        super().__init__(master)
        self.title("快捷键")
        self.geometry("480x320")
        self.minsize(420, 280)
        self.transient(master)
        self.on_apply = on_apply
        self.vars: dict[str, tk.StringVar] = {}
        for key, _label, _help in HOTKEY_FIELDS:
            self.vars[key] = tk.StringVar(value=str(hotkeys.get(key, "") or ""))

        root = ttk.Frame(self, padding=14)
        root.pack(fill=tk.BOTH, expand=True)
        root.columnconfigure(1, weight=1)

        ttk.Label(
            root,
            text="写法与 keyboard 库一致，例如 ctrl+alt+m、ctrl+shift+p。留空表示不注册。",
            foreground="#555555",
            wraplength=440,
            justify=tk.LEFT,
        ).grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))

        for row, (key, label, help_text) in enumerate(HOTKEY_FIELDS, start=1):
            ttk.Label(root, text=label).grid(row=row, column=0, sticky="w", pady=6, padx=(0, 10))
            cell = ttk.Frame(root)
            cell.grid(row=row, column=1, sticky="ew", pady=6)
            cell.columnconfigure(0, weight=1)
            ttk.Entry(cell, textvariable=self.vars[key]).grid(row=0, column=0, sticky="ew")
            ttk.Label(cell, text=help_text, foreground="#777777").grid(
                row=1, column=0, sticky="w"
            )

        ttk.Label(
            root,
            text="四个键之间不能重复。与其它软件冲突时，注册失败会弹窗说明。",
            foreground="#666666",
            wraplength=440,
            justify=tk.LEFT,
        ).grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 0))

        buttons = ttk.Frame(root)
        buttons.grid(row=7, column=0, columnspan=2, sticky="e", pady=(16, 0))
        ttk.Button(buttons, text="应用并立即生效", command=self._apply).pack(
            side=tk.LEFT, padx=(0, 8)
        )
        ttk.Button(buttons, text="取消", command=self.destroy).pack(side=tk.LEFT)

        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.grab_set()
        self.focus_set()

    def _apply(self) -> None:
        values = {key: var.get().strip() for key, var in self.vars.items()}
        # internal duplicates among non-empty
        normalized = {
            key: (value.lower() if value else "") for key, value in values.items()
        }
        # 提示里用界面上的中文标签，不用内部字段名——否则用户对不上是哪一行
        labels = {key: label for key, label, _help in HOTKEY_FIELDS}
        seen: dict[str, str] = {}
        conflicts: list[str] = []
        for key, combo in normalized.items():
            if not combo:
                continue
            if combo in seen:
                conflicts.append(
                    f"「{labels.get(key, key)}」与「{labels.get(seen[combo], seen[combo])}」都是 {combo}"
                )
            else:
                seen[combo] = key
        if conflicts:
            messagebox.showerror(
                "快捷键冲突",
                "四个快捷键之间不能重复：\n\n" + "\n".join(conflicts),
                parent=self,
            )
            return
        ok, message = self.on_apply(values)
        if ok:
            messagebox.showinfo("快捷键", message or "已应用。", parent=self)
            try:
                self.grab_release()
            except tk.TclError:
                pass
            self.destroy()
        else:
            messagebox.showerror("快捷键", message or "应用失败。", parent=self)


class ModelManagerDialog(tk.Toplevel):
    """按需下载 / 进度 / 删除。外部目录只脱管不删文件（与 Flyping 对齐）。"""

    def __init__(
        self,
        master: tk.Tk,
        *,
        qwen_explicit_path: Optional[str] = None,
        whisper_explicit_path: Optional[str] = None,
        current_model_id: Optional[Callable[[], str]] = None,
        is_busy: Optional[Callable[[], bool]] = None,
        on_qwen_installed: Optional[Callable[[Path], None]] = None,
        download_model_id: Optional[str] = None,
    ) -> None:
        super().__init__(master)
        self.title("模型管理")
        self.geometry("800x360")
        self.minsize(650, 320)
        self.transient(master)
        self.qwen_explicit_path = qwen_explicit_path
        self.whisper_explicit_path = whisper_explicit_path
        self.current_model_id = current_model_id or (lambda: "")
        self.is_busy = is_busy or (lambda: False)
        self.on_qwen_installed = on_qwen_installed
        self._status_vars: dict[str, tk.StringVar] = {}
        self._action_buttons: list[ttk.Button] = []
        self._busy = False

        root = ttk.Frame(self, padding=16)
        root.pack(fill=tk.BOTH, expand=True)
        root.columnconfigure(0, weight=1)
        ttk.Label(
            root,
            text="模型按需下载：只安装你选择的模型，之后可随时切换或删除。"
            "不会在后台偷偷下载其它模型。",
            foreground="#555555",
            wraplength=760,
            justify=tk.LEFT,
        ).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 12))

        from app.model_manager import MODEL_SPECS

        for row, (model_id, spec) in enumerate(MODEL_SPECS.items(), start=1):
            ttk.Label(root, text=spec.name, font=("Segoe UI", 10, "bold")).grid(
                row=row, column=0, sticky="w", pady=7
            )
            ttk.Label(
                root,
                text=f"{spec.advantage} · {spec.download_size}",
                foreground="#555555",
            ).grid(row=row, column=1, sticky="w", padx=(8, 12))
            status_var = tk.StringVar()
            self._status_vars[model_id] = status_var
            ttk.Label(root, textvariable=status_var, width=18).grid(
                row=row, column=2, sticky="w"
            )
            actions = ttk.Frame(root)
            actions.grid(row=row, column=3, sticky="e")
            download_btn = ttk.Button(
                actions,
                text="下载",
                command=lambda item=model_id: self._download_model(item),
            )
            download_btn.pack(side=tk.LEFT, padx=(0, 6))
            remove_btn = ttk.Button(
                actions,
                text="删除",
                command=lambda item=model_id: self._remove_model(item),
            )
            remove_btn.pack(side=tk.LEFT)
            self._action_buttons.extend((download_btn, remove_btn))

        self._progress_var = tk.StringVar(value="")
        ttk.Label(root, textvariable=self._progress_var, wraplength=760).grid(
            row=6, column=0, columnspan=4, sticky="ew", pady=(18, 4)
        )
        self._progress = ttk.Progressbar(root, mode="determinate", maximum=100)
        self._progress.grid(row=7, column=0, columnspan=4, sticky="ew")

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.refresh()
        if download_model_id:
            self.after(100, lambda: self._download_model(download_model_id))

    def _paths(self) -> tuple[Optional[str], Optional[str]]:
        return self.qwen_explicit_path, self.whisper_explicit_path

    def _install_kind(self, model_id: str) -> str:
        """Return 'managed', 'external', or 'none'."""
        from app.model_manager import (
            _is_managed_path,
            installed_path,
            is_installed,
        )

        qwen_path, whisper_path = self._paths()
        if not is_installed(
            model_id,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        ):
            return "none"
        # FunASR lives in the ModelScope user cache (managed by definition).
        if model_id.startswith("funasr"):
            return "managed"
        path = installed_path(
            model_id,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        )
        return "managed" if _is_managed_path(path) else "external"

    def refresh(self) -> None:
        from app.model_manager import installed_size

        if not self.winfo_exists():
            return
        qwen_path, whisper_path = self._paths()
        for model_id, variable in self._status_vars.items():
            kind = self._install_kind(model_id)
            if kind == "managed":
                size_gb = installed_size(
                    model_id,
                    qwen_explicit_path=qwen_path,
                    whisper_explicit_path=whisper_path,
                ) / (1024**3)
                variable.set(f"已安装 · {size_gb:.2f}GB")
            elif kind == "external":
                variable.set("已配置 · 外部目录")
            else:
                variable.set("未安装")

    def _set_actions_enabled(self, enabled: bool) -> None:
        state = tk.NORMAL if enabled else tk.DISABLED
        for button in self._action_buttons:
            button.configure(state=state)

    def _download_model(self, model_id: str) -> None:
        from app.model_manager import MODEL_SPECS, download

        if self._busy:
            return
        if self._install_kind(model_id) != "none":
            self._progress_var.set("该模型已经安装完成。")
            return
        if self.is_busy():
            messagebox.showwarning(
                "请先停止转写",
                "安装模型时需要校验和移动大文件，请先停止转写。",
                parent=self,
            )
            return
        spec = MODEL_SPECS[model_id]
        self._busy = True
        self._set_actions_enabled(False)
        self._progress.configure(value=0, mode="determinate")
        self._progress_var.set(f"准备下载 {spec.name}…")

        def progress(stage: str, detail: str, done: int, total: int) -> None:
            def update() -> None:
                if not self.winfo_exists():
                    return
                if total > 0:
                    percent = min(100, done * 100 / total)
                    self._progress.configure(mode="determinate", value=percent)
                    self._progress_var.set(f"{stage}：{detail} {percent:.0f}%")
                else:
                    self._progress.configure(mode="indeterminate")
                    self._progress.start(10)
                    self._progress_var.set(f"{stage}：{detail}")

            self.after(0, update)

        qwen_path, whisper_path = self._paths()

        def worker() -> None:
            try:
                download(
                    model_id,
                    progress,
                    qwen_explicit_path=qwen_path,
                    whisper_explicit_path=whisper_path,
                )
            except Exception as exc:  # noqa: BLE001
                self.after(0, lambda err=str(exc): self._download_finished(model_id, err))
            else:
                self.after(0, lambda: self._download_finished(model_id, None))

        threading.Thread(
            target=worker, daemon=True, name=f"ModelDownload-{model_id}"
        ).start()

    def _download_finished(self, model_id: str, error: Optional[str]) -> None:
        from app.model_manager import MODEL_SPECS, QWEN_DOWNLOAD_DIR, installed_path

        self._busy = False
        if not self.winfo_exists():
            return
        try:
            self._progress.stop()
        except tk.TclError:
            pass
        self._progress.configure(mode="determinate", value=0 if error else 100)
        self._set_actions_enabled(True)
        if error:
            self._progress_var.set(f"下载失败：{error}")
            messagebox.showerror("模型下载失败", error, parent=self)
        else:
            self._progress_var.set(
                f"{MODEL_SPECS[model_id].name} 已安装，可以直接选择使用。"
            )
            if model_id == "qwen" and self.on_qwen_installed is not None:
                try:
                    path = installed_path(
                        "qwen", qwen_explicit_path=self.qwen_explicit_path
                    )
                except Exception:  # noqa: BLE001
                    path = QWEN_DOWNLOAD_DIR
                try:
                    self.on_qwen_installed(path)
                except Exception:  # noqa: BLE001
                    pass
        self.refresh()

    def _remove_model(self, model_id: str) -> None:
        from app.model_manager import MODEL_SPECS, installed_size, remove

        if self._busy:
            return
        kind = self._install_kind(model_id)
        if kind == "external":
            messagebox.showinfo(
                "外部模型不由本程序删除",
                "该模型来自已有的外部目录。为保护原有文件，本程序不会删除它；"
                "只有通过模型管理下载到公共/项目目录的模型才可在此删除。",
                parent=self,
            )
            return
        if kind == "none":
            self._progress_var.set("该模型尚未安装。")
            return
        if model_id == self.current_model_id():
            messagebox.showwarning(
                "不能删除",
                "这是当前选中的模型。请先切换到另一个模型，再删除。",
                parent=self,
            )
            return
        if self.is_busy():
            messagebox.showwarning(
                "请先停止转写",
                "转写进行中不删除模型，请先停止转写。",
                parent=self,
            )
            return
        qwen_path, whisper_path = self._paths()
        reclaim = installed_size(
            model_id,
            qwen_explicit_path=qwen_path,
            whisper_explicit_path=whisper_path,
        ) / (1024**3)
        # 公共目录是机器级共享的：同机的 Flyping 等产品可能指向同一份模型，
        # 删掉这里等于连别的软件一起断掉。README 把共享写成推荐做法，
        # 所以这个后果必须在确认框里讲明，不能让用户事后才发现。
        shared_note = ""
        try:
            from app.model_manager import PUBLIC_MODEL_ROOT, installed_path

            installed_at = installed_path(
                model_id,
                qwen_explicit_path=qwen_path,
                whisper_explicit_path=whisper_path,
            )
            if installed_at is not None:
                # relative_to 不抛异常 = 确实位于公共目录之下
                Path(installed_at).resolve().relative_to(PUBLIC_MODEL_ROOT.resolve())
                shared_note = (
                    "\n\n注意：这份模型装在机器级共享目录\n"
                    f"{PUBLIC_MODEL_ROOT}\n"
                    "同一台电脑上的其他产品（例如 Flyping）可能正指向同一份文件，"
                    "删除后它们也会失去这个模型，需要重新下载。"
                )
        except (ValueError, OSError, ImportError, TypeError):
            pass  # 不在公共目录下，或路径不可解析——不加提示即可
        if not messagebox.askyesno(
            "删除模型",
            f"删除 {MODEL_SPECS[model_id].name}？\n预计释放 {reclaim:.2f}GB。\n"
            "词库和配置不会删除。" + shared_note,
            parent=self,
        ):
            return
        try:
            remove(
                model_id,
                qwen_explicit_path=qwen_path,
                whisper_explicit_path=whisper_path,
            )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("删除失败", str(exc), parent=self)
            return
        self._progress_var.set("模型已删除；词库和配置已保留。")
        self.refresh()

    def _on_close(self) -> None:
        if self._busy:
            messagebox.showwarning(
                "下载进行中",
                "模型仍在下载，请等待完成后再关闭此窗口。",
                parent=self,
            )
            return
        self.destroy()

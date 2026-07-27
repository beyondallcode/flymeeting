"""In-app dictionary and hotkey dialogs for Flymeeting (ported patterns from Flyping)."""

from __future__ import annotations

import json
import shutil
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

# 热词：按用途分三组（新用户先懂「热词 vs 替换」，再选用途）
HOTWORD_GROUPS = (
    ("hotwords", "全部引擎共用", "人名、产品名、专有词。Qwen / FunASR 默认用这张表。"),
    ("hotwords_whisper", "Whisper 专用", "Whisper 预算约 150 字；可留空以回落共用表。"),
    (
        "hotwords_phoneme",
        "音素纠错",
        "按读音纠正错字。建议三字以上；英文可写：Qwen|科文。",
    ),
)

# 替换：按引擎分三组
REPLACEMENT_GROUPS = (
    ("replacements", "FunASR", "FunASR 转写后的「识别成 → 替换为」。"),
    ("replacements_whisper", "Whisper", "Whisper 转写后的替换规则。"),
    ("replacements_qwen", "Qwen3-ASR", "Qwen 转写后的替换规则。"),
)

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
    """词库编辑：热词 / 替换 两大类，类下再选具体表。"""

    def __init__(
        self,
        master: tk.Tk,
        vocab_path: Path,
        *,
        on_saved: Optional[Callable[[Path], None]] = None,
        example_path: Optional[Path] = None,
        engine: Optional[str] = None,
    ) -> None:
        super().__init__(master)
        self.title("词库")
        self.geometry("720x520")
        self.minsize(640, 440)
        self.transient(master)
        self.vocab_path = Path(vocab_path)
        self.example_path = example_path
        self.on_saved = on_saved
        self._vocab = _empty_vocab()
        self._vocab_load_failed = False
        self.engine = str(engine or "").strip().lower()
        self._hotword_key, self._replacement_key = keys_for_engine(self.engine)
        self._dirty = False

        self.hotword_group_var = tk.StringVar()
        self.hotword_entry_var = tk.StringVar()
        self.replacement_group_var = tk.StringVar()
        self.rule_from_var = tk.StringVar()
        self.rule_to_var = tk.StringVar()
        engine_label = {k: l for k, l, _h in REPLACEMENT_GROUPS}.get(self._replacement_key, "")
        hotword_label = {k: l for k, l, _h in HOTWORD_GROUPS}.get(self._hotword_key, "")
        self.hint_var = tk.StringVar(
            value=(
                f"当前引擎：{engine_label or '未知'}。不同引擎认错的词不一样，"
                f"改它就够了——已为你选中「热词·{hotword_label}」和「替换·{engine_label}」。"
                "保存后下一场转写生效，无需重启。"
            )
        )
        self.path_var = tk.StringVar(value=str(self.vocab_path))

        self._build_ui()
        self._load()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.grab_set()
        self.focus_set()

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=12)
        root.pack(fill=tk.BOTH, expand=True)
        root.rowconfigure(1, weight=1)
        root.columnconfigure(0, weight=1)

        top = ttk.Frame(root)
        top.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text="文件").grid(row=0, column=0, sticky="w", padx=(0, 6))
        ttk.Entry(top, textvariable=self.path_var, state="readonly").grid(
            row=0, column=1, sticky="ew", padx=(0, 8)
        )
        ttk.Label(
            root,
            textvariable=self.hint_var,
            foreground="#555555",
            wraplength=680,
            justify=tk.LEFT,
        ).grid(row=2, column=0, sticky="ew", pady=(8, 0))

        notebook = ttk.Notebook(root)
        notebook.grid(row=1, column=0, sticky="nsew")

        hot_tab = ttk.Frame(notebook, padding=10)
        rep_tab = ttk.Frame(notebook, padding=10)
        notebook.add(hot_tab, text="热词")
        notebook.add(rep_tab, text="替换规则")
        self._build_hotword_tab(hot_tab)
        self._build_replacement_tab(rep_tab)

        buttons = ttk.Frame(root)
        buttons.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="导入…", command=self._import).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="导出…", command=self._export).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(buttons, text="用模板重建空表", command=self._reset_from_example).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(buttons, text="保存", command=self._save).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(buttons, text="关闭", command=self._on_close).pack(side=tk.RIGHT)

    def _build_hotword_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        # 音素纠错表引擎无关，不标记；其余按当前引擎标出哪张在用
        def _mark(key: str, label: str) -> str:
            if key == self._hotword_key and key != "hotwords_phoneme":
                return f"{label}（当前使用中）"
            return label

        labels = [_mark(key, label) for key, label, _help in HOTWORD_GROUPS]
        self._hotword_label_to_key = {
            _mark(key, label): key for key, label, _help in HOTWORD_GROUPS
        }
        row0 = ttk.Frame(parent)
        row0.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(row0, text="用途").pack(side=tk.LEFT, padx=(0, 6))
        self.hotword_combo = ttk.Combobox(
            row0,
            textvariable=self.hotword_group_var,
            values=labels,
            state="readonly",
            width=22,
        )
        self.hotword_combo.pack(side=tk.LEFT)
        self.hotword_combo.bind("<<ComboboxSelected>>", self._on_hotword_group_changed)
        hot_idx = next(
            (i for i, (key, _l, _h) in enumerate(HOTWORD_GROUPS) if key == self._hotword_key),
            0,
        )
        self.hotword_group_var.set(labels[hot_idx])
        self.hotword_help_var = tk.StringVar(value=HOTWORD_GROUPS[hot_idx][2])
        ttk.Label(
            parent,
            textvariable=self.hotword_help_var,
            foreground="#666666",
            wraplength=640,
            justify=tk.LEFT,
        ).grid(row=1, column=0, sticky="ew", pady=(0, 8))

        list_frame = ttk.Frame(parent)
        list_frame.grid(row=2, column=0, sticky="nsew")
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)
        self.hotword_list = tk.Listbox(list_frame, exportselection=False, height=14)
        self.hotword_list.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.hotword_list.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.hotword_list.configure(yscrollcommand=scroll.set)
        self.hotword_list.bind("<<ListboxSelect>>", self._on_hotword_select)

        editor = ttk.Frame(parent)
        editor.grid(row=3, column=0, sticky="ew", pady=(8, 0))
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
        ttk.Button(editor, text="复制共用→当前", command=self._copy_shared_hotwords).grid(
            row=0, column=3
        )

    def _build_replacement_tab(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)

        # 当前引擎那一项标出来，用户一眼看到改哪张才生效
        labels = [
            f"{label}（当前使用中）" if key == self._replacement_key else label
            for key, label, _help in REPLACEMENT_GROUPS
        ]
        self._replacement_label_to_key = {
            (f"{label}（当前使用中）" if key == self._replacement_key else label): key
            for key, label, _help in REPLACEMENT_GROUPS
        }
        row0 = ttk.Frame(parent)
        row0.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(row0, text="引擎").pack(side=tk.LEFT, padx=(0, 6))
        self.replacement_combo = ttk.Combobox(
            row0,
            textvariable=self.replacement_group_var,
            values=labels,
            state="readonly",
            width=22,
        )
        self.replacement_combo.pack(side=tk.LEFT)
        self.replacement_combo.bind(
            "<<ComboboxSelected>>", self._on_replacement_group_changed
        )
        # 默认落在 config.json 的 asr.engine 实际配置的那张表
        default_idx = next(
            (i for i, (key, _l, _h) in enumerate(REPLACEMENT_GROUPS) if key == self._replacement_key),
            0,
        )
        self.replacement_group_var.set(labels[default_idx])
        self.replacement_help_var = tk.StringVar(value=REPLACEMENT_GROUPS[default_idx][2])
        ttk.Label(
            parent,
            textvariable=self.replacement_help_var,
            foreground="#666666",
            wraplength=640,
            justify=tk.LEFT,
        ).grid(row=1, column=0, sticky="ew", pady=(0, 8))

        table_frame = ttk.Frame(parent)
        table_frame.grid(row=2, column=0, sticky="nsew")
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        columns = ("from", "to")
        self.replacement_table = ttk.Treeview(
            table_frame, columns=columns, show="headings", height=12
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

        editor = ttk.Frame(parent)
        editor.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        editor.columnconfigure(1, weight=1)
        editor.columnconfigure(3, weight=1)
        ttk.Label(editor, text="识别成").grid(row=0, column=0, padx=(0, 6))
        ttk.Entry(editor, textvariable=self.rule_from_var).grid(
            row=0, column=1, sticky="ew", padx=(0, 10)
        )
        ttk.Label(editor, text="替换为").grid(row=0, column=2, padx=(0, 6))
        ttk.Entry(editor, textvariable=self.rule_to_var).grid(row=0, column=3, sticky="ew")
        actions = ttk.Frame(parent)
        actions.grid(row=4, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(actions, text="添加/更新", command=self._upsert_rule).pack(
            side=tk.LEFT, padx=(0, 6)
        )
        ttk.Button(actions, text="删除选中", command=self._delete_rule).pack(side=tk.LEFT)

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

    def _refresh_replacement_table(self) -> None:
        self.replacement_table.delete(*self.replacement_table.get_children())
        for rule in self._vocab.get(self._replacement_key) or []:
            if isinstance(rule, dict):
                self.replacement_table.insert(
                    "",
                    tk.END,
                    values=(rule.get("from", ""), rule.get("to", "")),
                )

    def _on_hotword_group_changed(self, _event=None) -> None:
        self._flush_hotwords_from_ui()
        label = self.hotword_group_var.get()
        key = self._hotword_label_to_key.get(label, self._hotword_key)
        self._hotword_key = key
        for k, lab, help_text in HOTWORD_GROUPS:
            if k == key:
                self.hotword_help_var.set(help_text)
                break
        self._refresh_hotword_list()
        self.hotword_entry_var.set("")

    def _on_replacement_group_changed(self, _event=None) -> None:
        self._flush_replacements_from_ui()
        label = self.replacement_group_var.get()
        key = self._replacement_label_to_key.get(label, self._replacement_key)
        self._replacement_key = key
        for k, lab, help_text in REPLACEMENT_GROUPS:
            if k == key:
                self.replacement_help_var.set(help_text)
                break
        self._refresh_replacement_table()
        self.rule_from_var.set("")
        self.rule_to_var.set("")

    def _on_hotword_select(self, _event=None) -> None:
        selected = self.hotword_list.curselection()
        if selected:
            self.hotword_entry_var.set(self.hotword_list.get(selected[0]))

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
        if self._hotword_key == "hotwords_phoneme":
            main_part = text.split("|")[0].strip()
            if len(main_part) <= 2 and main_part and all("\u4e00" <= ch <= "\u9fff" for ch in main_part):
                if not messagebox.askyesno(
                    "两字词风险",
                    f"“{main_part}”只有两个字，读音容易和日常词撞车造成误替换。\n确定要加入音素纠错表吗？",
                    parent=self,
                ):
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

    def _copy_shared_hotwords(self) -> None:
        if self._hotword_key == "hotwords":
            messagebox.showinfo(
                "提示",
                "当前已是「全部引擎共用」表。请先切换到 Whisper 专用或音素纠错再复制。",
                parent=self,
            )
            return
        self._flush_hotwords_from_ui()
        existing = {str(self.hotword_list.get(i)).strip() for i in range(self.hotword_list.size())}
        added = 0
        for item in self._vocab.get("hotwords") or []:
            text = str(item).strip()
            if text and text not in existing:
                self.hotword_list.insert(tk.END, text)
                existing.add(text)
                added += 1
        self._dirty = True
        self.hint_var.set(f"已从共用表复制 {added} 条到当前列表。")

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
        self._refresh_replacement_table()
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

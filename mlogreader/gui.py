"""Standalone desktop GUI for MLogReader (Tkinter, Nuxt Split-Pane UI)."""

import gzip
import os
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext
from typing import Dict, List, Optional

from .ai_client import chat_with_ai, ensure_api_key_file, get_ai_configuration
from .launcher_paths import discover_launcher_logs
from .models import AnalysisResult
from .parser import analyze_log

# Nuxt DESIGN.md color tokens
BG = "#0a0a0a"              # canvas
SURFACE_BAND = "#0f0f0f"    # surface-band
SURFACE = "#111111"         # surface-card
SURFACE_2 = "#171717"       # surface-raised
CODE_BG = "#0a0a0a"         # code block surface
HAIRLINE = "#262626"        # hairline border
HAIRLINE_STRONG = "#404040" # hairline-strong
TEXT_COLOR = "#e5e5e5"      # ink
INK_STRONG = "#ffffff"      # ink-strong
MUTED = "#a1a1a1"           # ink-muted
SUBTLE = "#737373"          # ink-subtle
ACCENT = "#00dc82"          # primary (Nuxt mint green)
ON_PRIMARY = "#171717"      # on-primary
PRIMARY_LIGHT = "#75edae"   # primary-light
PRIMARY_TINT = "#091f16"    # primary-tint
PRIMARY_RING = "#083e28"    # primary-ring
VIOLET = "#a684ff"          # violet
VIOLET_TINT = "#201c29"     # violet-tint
VIOLET_RING = "#372d4c"     # violet-ring
SUCCESS = "#00dc82"         # success
WARNING = "#fdc700"         # warning
DANGER = "#ff6467"          # error

RE_INLINE_MD = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\*[^*\n]+\*)")


def _insert_markdown_line(widget: tk.Text, line: str) -> None:
    """Render a single non-code-block Markdown line into a tk.Text widget."""
    stripped = line.lstrip()
    if stripped.startswith("### "):
        widget.insert(tk.END, stripped[4:] + "\n", "md_h3")
        return
    if stripped.startswith("## "):
        widget.insert(tk.END, stripped[3:] + "\n", "md_h2")
        return
    if stripped.startswith("# "):
        widget.insert(tk.END, stripped[2:] + "\n", "md_h1")
        return

    if stripped.startswith(("- ", "* ")):
        indent = "  " * ((len(line) - len(stripped)) // 2)
        widget.insert(tk.END, f"{indent}• ", "md_body")
        line = stripped[2:]

    pos = 0
    for match in RE_INLINE_MD.finditer(line):
        if match.start() > pos:
            widget.insert(tk.END, line[pos : match.start()], "md_body")
        token = match.group(0)
        if token.startswith("`") and token.endswith("`"):
            widget.insert(tk.END, token[1:-1], "md_code")
        elif (token.startswith("**") and token.endswith("**")) or (token.startswith("__") and token.endswith("__")):
            widget.insert(tk.END, token[2:-2], "md_bold")
        elif token.startswith("*") and token.endswith("*"):
            widget.insert(tk.END, token[1:-1], "md_italic")
        pos = match.end()

    if pos < len(line):
        widget.insert(tk.END, line[pos:], "md_body")
    widget.insert(tk.END, "\n", "md_body")


def append_markdown(widget: tk.Text, markdown_text: str) -> None:
    """Append Markdown-formatted text into a tk.Text widget."""
    in_code_block = False
    for raw_line in markdown_text.splitlines():
        if raw_line.strip().startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block:
            widget.insert(tk.END, raw_line + "\n", "md_codeblock")
        else:
            _insert_markdown_line(widget, raw_line)


class MLogReaderApp(tk.Tk):
    """Main desktop application window matching the Nuxt Slide 3 Split-Pane UI."""

    def __init__(self) -> None:
        super().__init__()
        self.title("MLogReader — Minecraft Java Edition Log Analyzer")
        self.geometry("1380x840")
        self.minsize(1040, 660)
        self.configure(bg=BG)

        self.current_filename: str = ""
        self.current_result: Optional[AnalysisResult] = None
        self.api_key_path: Path = ensure_api_key_file()
        self.chat_history: List[Dict[str, str]] = []
        self.chat_busy: bool = False
        self.active_tab_key: str = "overview"
        self.tab_buttons: Dict[str, tuple] = {}
        self.tab_frames: Dict[str, tk.Frame] = {}
        self.paste_visible: bool = False

        self._build_ui()
        self._refresh_ai_status()
        self._init_welcome_chat()

    def _build_ui(self) -> None:
        # Top window bar (Nuxt minimal header)
        topbar = tk.Frame(self, bg=SURFACE_BAND, padx=16, pady=10, highlightbackground=HAIRLINE, highlightthickness=1)
        topbar.pack(fill=tk.X, padx=14, pady=(10, 8))

        brand_frame = tk.Frame(topbar, bg=SURFACE_BAND)
        brand_frame.pack(side=tk.LEFT)

        tk.Label(
            brand_frame,
            text="ML",
            font=("Segoe UI", 10, "bold"),
            bg=ACCENT,
            fg=ON_PRIMARY,
            padx=7,
            pady=3,
        ).pack(side=tk.LEFT, padx=(0, 10))

        tk.Label(brand_frame, text="MLogReader", font=("Segoe UI", 12, "bold"), bg=SURFACE_BAND, fg=INK_STRONG).pack(side=tk.LEFT)
        tk.Label(
            brand_frame,
            text="  Minecraft Java Edition Log Analyzer",
            font=("Segoe UI", 9),
            bg=SURFACE_BAND,
            fg=SUBTLE,
        ).pack(side=tk.LEFT, pady=(1, 0))

        right_top = tk.Frame(topbar, bg=SURFACE_BAND)
        right_top.pack(side=tk.RIGHT)

        self.ai_status_label = tk.Label(
            right_top,
            text="Офлайн-режим",
            font=("Segoe UI", 9, "bold"),
            bg=SURFACE_2,
            fg=MUTED,
            padx=10,
            pady=4,
            highlightbackground=HAIRLINE,
            highlightthickness=1,
        )
        self.ai_status_label.pack(side=tk.LEFT, padx=(0, 8))
        self._make_btn(right_top, "Файл API-ключа", self._open_api_key_file, bg=SURFACE_2).pack(side=tk.LEFT)

        # Main Split-Pane Container
        shell = tk.Frame(self, bg=SURFACE, highlightbackground=HAIRLINE, highlightthickness=1)
        shell.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 12))

        paned = tk.PanedWindow(shell, orient=tk.HORIZONTAL, bg=HAIRLINE, sashwidth=2, sashrelief=tk.FLAT)
        paned.pack(fill=tk.BOTH, expand=True)

        left_pane = tk.Frame(paned, bg=SURFACE, padx=14, pady=12)
        right_pane = tk.Frame(paned, bg=SURFACE, padx=14, pady=12)

        paned.add(left_pane, minsize=560, stretch="always")
        paned.add(right_pane, minsize=380, stretch="always")
        self.after(50, lambda: paned.sash_place(0, 820, 0))

        # ==================== LEFT PANE (Slide 3 layout) ====================
        tk.Label(left_pane, text="Загрузка лога", font=("Segoe UI", 10, "bold"), bg=SURFACE, fg=INK_STRONG).pack(anchor="w", pady=(0, 8))

        # Dashed-style dropzone card with mint-green "Выбрать файл" button
        drop_box = tk.Frame(left_pane, bg=SURFACE_BAND, padx=12, pady=10, highlightbackground=HAIRLINE_STRONG, highlightthickness=1)
        drop_box.pack(fill=tk.X, pady=(0, 8))

        self.file_info_label = tk.Label(
            drop_box,
            text="Выберите файл лога или отчёта (.log, .txt, .log.gz)",
            font=("Segoe UI", 9),
            bg=SURFACE_BAND,
            fg=MUTED,
            anchor="w",
        )
        self.file_info_label.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 10))
        self._make_btn(drop_box, "Выбрать файл", self._open_file_dialog, bg=ACCENT, fg=ON_PRIMARY).pack(side=tk.RIGHT)

        # Compact action bar
        action_row = tk.Frame(left_pane, bg=SURFACE)
        action_row.pack(fill=tk.X, pady=(0, 8))
        self._make_btn(action_row, "Найти в лаунчерах", self._open_discover_dialog, bg=SURFACE_2).pack(side=tk.LEFT, padx=(0, 6))
        self.toggle_paste_btn = self._make_btn(action_row, "Вставить текст ▾", self._toggle_paste_area, bg=SURFACE_2)
        self.toggle_paste_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._make_btn(action_row, "Очистить", self._clear_all, bg=SURFACE_2).pack(side=tk.LEFT)

        # Collapsible paste area (hidden by default to match clean Slide 3 layout)
        self.paste_container = tk.Frame(left_pane, bg=SURFACE)
        self.input_text = scrolledtext.ScrolledText(
            self.paste_container,
            height=6,
            bg=BG,
            fg=TEXT_COLOR,
            insertbackground=ACCENT,
            font=("Consolas", 9),
            relief=tk.FLAT,
            padx=8,
            pady=6,
            highlightbackground=HAIRLINE,
            highlightthickness=1,
        )
        self.input_text.pack(fill=tk.X, pady=(0, 6))
        self._make_btn(self.paste_container, "Анализировать вставленный текст", self._analyze_current_text, bg=ACCENT, fg=ON_PRIMARY).pack(anchor="e", pady=(0, 6))

        # Underline Tab Bar (Slide 3 style: Обзор | Полная сводка | Фрагмент для ИИ | Детали)
        tab_bar = tk.Frame(left_pane, bg=SURFACE)
        tab_bar.pack(fill=tk.X, pady=(4, 0))

        for key, label in (
            ("overview", "Обзор"),
            ("summary", "Полная сводка"),
            ("snippet", "Фрагмент для ИИ"),
            ("details", "Детали"),
        ):
            tab_wrap = tk.Frame(tab_bar, bg=SURFACE, cursor="hand2")
            tab_wrap.pack(side=tk.LEFT, padx=(0, 18))

            lbl = tk.Label(
                tab_wrap,
                text=label,
                font=("Segoe UI", 10, "bold"),
                bg=SURFACE,
                fg=MUTED,
                pady=6,
                cursor="hand2",
            )
            lbl.pack()
            underline = tk.Frame(tab_wrap, bg=SURFACE, height=2)
            underline.pack(fill=tk.X)

            for w in (tab_wrap, lbl, underline):
                w.bind("<Button-1>", lambda _e, k=key: self._select_tab(k))

            self.tab_buttons[key] = (lbl, underline)

        # Hairline divider under tabs
        tk.Frame(left_pane, bg=HAIRLINE, height=1).pack(fill=tk.X, pady=(0, 10))

        # Tab content container
        self.tab_content_host = tk.Frame(left_pane, bg=SURFACE)
        self.tab_content_host.pack(fill=tk.BOTH, expand=True)

        # --- Tab 1: Overview (Slide 3: Краткий обзор card + Ключевые строки card) ---
        f_overview = tk.Frame(self.tab_content_host, bg=SURFACE)
        self.tab_frames["overview"] = f_overview

        # Краткий обзор card
        summary_card = tk.Frame(f_overview, bg=SURFACE_BAND, padx=12, pady=10, highlightbackground=HAIRLINE, highlightthickness=1)
        summary_card.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        ov_hdr = tk.Frame(summary_card, bg=SURFACE_BAND)
        ov_hdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(ov_hdr, text="Краткий обзор", font=("Segoe UI", 10, "bold"), bg=SURFACE_BAND, fg=INK_STRONG).pack(side=tk.LEFT)
        self.meta_bar = tk.Label(ov_hdr, text="", font=("Segoe UI", 8, "bold"), bg=SURFACE_BAND, fg=ACCENT)
        self.meta_bar.pack(side=tk.RIGHT)

        self.overview_text = scrolledtext.ScrolledText(
            summary_card,
            bg=SURFACE_BAND,
            fg=TEXT_COLOR,
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            wrap=tk.WORD,
            padx=4,
            pady=4,
            state=tk.DISABLED,
        )
        self.overview_text.pack(fill=tk.BOTH, expand=True)
        self._configure_overview_tags()

        # Ключевые строки card
        lines_card = tk.Frame(f_overview, bg=CODE_BG, padx=12, pady=10, highlightbackground=HAIRLINE, highlightthickness=1)
        lines_card.pack(fill=tk.BOTH, expand=False)
        tk.Label(lines_card, text="Ключевые строки", font=("Segoe UI", 9, "bold"), bg=CODE_BG, fg=INK_STRONG).pack(anchor="w", pady=(0, 6))

        self.key_lines_text = scrolledtext.ScrolledText(
            lines_card,
            height=7,
            bg=CODE_BG,
            fg=MUTED,
            font=("Consolas", 9),
            relief=tk.FLAT,
            wrap=tk.NONE,
            padx=4,
            pady=2,
            state=tk.DISABLED,
        )
        self.key_lines_text.pack(fill=tk.BOTH, expand=True)
        self.key_lines_text.tag_configure("err_line", foreground=DANGER)

        # --- Tab 2: Full Summary ---
        f_summary = tk.Frame(self.tab_content_host, bg=SURFACE)
        self.tab_frames["summary"] = f_summary

        sum_bar = tk.Frame(f_summary, bg=SURFACE, pady=4)
        sum_bar.pack(fill=tk.X, pady=(0, 6))
        self._make_btn(sum_bar, "Скопировать сводку", self._copy_summary, bg=SURFACE_2).pack(side=tk.RIGHT, padx=(8, 0))
        tk.Label(
            sum_bar,
            text="Всё содержимое лога простыми словами (без советов)",
            font=("Segoe UI", 9),
            bg=SURFACE,
            fg=MUTED,
            anchor="w",
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.summary_text = scrolledtext.ScrolledText(
            f_summary,
            bg=SURFACE_BAND,
            fg=TEXT_COLOR,
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            wrap=tk.WORD,
            padx=12,
            pady=10,
            state=tk.DISABLED,
            highlightbackground=HAIRLINE,
            highlightthickness=1,
        )
        self.summary_text.pack(fill=tk.BOTH, expand=True)

        # --- Tab 3: AI Snippet ---
        f_snippet = tk.Frame(self.tab_content_host, bg=SURFACE)
        self.tab_frames["snippet"] = f_snippet

        snip_bar = tk.Frame(f_snippet, bg=SURFACE, pady=4)
        snip_bar.pack(fill=tk.X, pady=(0, 8))
        self.snippet_stats_label = tk.Label(
            snip_bar,
            text="Сначала откройте или вставьте лог.",
            font=("Segoe UI", 8),
            bg=SURFACE,
            fg=MUTED,
            anchor="w",
            justify=tk.LEFT,
            wraplength=700,
        )
        self.snippet_stats_label.pack(fill=tk.X, pady=(0, 6))

        snip_btns = tk.Frame(snip_bar, bg=SURFACE)
        snip_btns.pack(fill=tk.X)
        self._make_btn(snip_btns, "Копировать фрагмент", self._copy_snippet, bg=SURFACE_2).pack(side=tk.LEFT, padx=(0, 6))
        self._make_btn(snip_btns, "Копировать промпт", self._copy_prompt, bg=SURFACE_2).pack(side=tk.LEFT, padx=(0, 6))
        self._make_btn(snip_btns, "Разобрать в чате ИИ →", self._send_log_to_chat, bg=ACCENT, fg=ON_PRIMARY).pack(side=tk.RIGHT)

        self.snippet_text = scrolledtext.ScrolledText(
            f_snippet,
            bg=CODE_BG,
            fg=TEXT_COLOR,
            font=("Consolas", 9),
            relief=tk.FLAT,
            wrap=tk.NONE,
            padx=10,
            pady=8,
            state=tk.DISABLED,
            highlightbackground=HAIRLINE,
            highlightthickness=1,
        )
        self.snippet_text.pack(fill=tk.BOTH, expand=True)

        # --- Tab 4: Details / Stacktrace ---
        f_details = tk.Frame(self.tab_content_host, bg=SURFACE)
        self.tab_frames["details"] = f_details

        self.details_text = scrolledtext.ScrolledText(
            f_details,
            bg=CODE_BG,
            fg=TEXT_COLOR,
            font=("Consolas", 9),
            relief=tk.FLAT,
            wrap=tk.NONE,
            padx=10,
            pady=8,
            state=tk.DISABLED,
            highlightbackground=HAIRLINE,
            highlightthickness=1,
        )
        self.details_text.pack(fill=tk.BOTH, expand=True)

        self._select_tab("overview")

        # ==================== RIGHT PANE (Markdown AI Chat) ====================
        chat_header = tk.Frame(right_pane, bg=SURFACE, pady=2)
        chat_header.pack(fill=tk.X, pady=(0, 10))

        chat_title_box = tk.Frame(chat_header, bg=SURFACE)
        chat_title_box.pack(side=tk.LEFT)
        tk.Label(chat_title_box, text="Чат с ИИ", font=("Segoe UI", 11, "bold"), bg=SURFACE, fg=INK_STRONG).pack(anchor="w")
        tk.Label(chat_title_box, text="Markdown • Автоповторы API", font=("Segoe UI", 8, "bold"), bg=SURFACE, fg=VIOLET).pack(anchor="w")

        self._make_btn(chat_header, "Новый чат", self._reset_chat, bg=SURFACE_2).pack(side=tk.RIGHT, padx=(6, 0))
        self._make_btn(chat_header, "Разобрать лог", self._send_log_to_chat, bg=ACCENT, fg=ON_PRIMARY).pack(side=tk.RIGHT)

        self.chat_display = scrolledtext.ScrolledText(
            right_pane,
            bg=SURFACE_BAND,
            fg=TEXT_COLOR,
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            wrap=tk.WORD,
            padx=12,
            pady=10,
            state=tk.DISABLED,
            highlightbackground=HAIRLINE,
            highlightthickness=1,
        )
        self.chat_display.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        self._configure_chat_tags()

        chat_input_frame = tk.Frame(right_pane, bg=SURFACE)
        chat_input_frame.pack(fill=tk.X)

        self.chat_input = tk.Text(
            chat_input_frame,
            height=3,
            bg=BG,
            fg=TEXT_COLOR,
            insertbackground=ACCENT,
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            wrap=tk.WORD,
            padx=8,
            pady=6,
            highlightbackground=HAIRLINE_STRONG,
            highlightthickness=1,
        )
        self.chat_input.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 8))
        self.chat_input.bind("<Return>", self._on_chat_enter)

        self.send_chat_btn = self._make_btn(chat_input_frame, "Отправить", self._on_send_chat, bg=ACCENT, fg=ON_PRIMARY)
        self.send_chat_btn.pack(side=tk.RIGHT, fill=tk.Y)

    def _select_tab(self, key: str) -> None:
        self.active_tab_key = key
        for k, (lbl, underline) in self.tab_buttons.items():
            if k == key:
                lbl.config(fg=INK_STRONG)
                underline.config(bg=ACCENT)
            else:
                lbl.config(fg=MUTED)
                underline.config(bg=SURFACE)

        for k, frame in self.tab_frames.items():
            if k == key:
                frame.pack(fill=tk.BOTH, expand=True)
            else:
                frame.pack_forget()

    def _toggle_paste_area(self) -> None:
        if self.paste_visible:
            self.paste_container.pack_forget()
            self.toggle_paste_btn.config(text="Вставить текст ▾")
            self.paste_visible = False
        else:
            self.paste_container.pack(fill=tk.X, after=self.toggle_paste_btn.master, pady=(0, 6))
            self.toggle_paste_btn.config(text="Скрыть поле ▴")
            self.paste_visible = True

    def _make_btn(self, parent: tk.Widget, text: str, command, bg: str = SURFACE_2, fg: str = TEXT_COLOR) -> tk.Button:
        is_primary = bg == ACCENT
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=bg,
            fg=fg,
            activebackground=PRIMARY_LIGHT if is_primary else HAIRLINE,
            activeforeground=ON_PRIMARY if is_primary else INK_STRONG,
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=5,
            cursor="hand2",
            highlightbackground=PRIMARY_RING if is_primary else HAIRLINE,
            highlightthickness=1,
        )

    def _configure_overview_tags(self) -> None:
        self.overview_text.tag_configure("heading", font=("Segoe UI", 11, "bold"), foreground=DANGER, spacing1=6, spacing3=3)
        self.overview_text.tag_configure("heading_info", font=("Segoe UI", 11, "bold"), foreground=ACCENT, spacing1=6, spacing3=3)
        self.overview_text.tag_configure("label", font=("Segoe UI", 8, "bold"), foreground=SUBTLE, spacing1=3)
        self.overview_text.tag_configure("body", font=("Segoe UI", 10), foreground=TEXT_COLOR, spacing3=3)
        self.overview_text.tag_configure("warning", font=("Segoe UI", 9, "bold"), foreground=WARNING, spacing1=3, spacing3=5)

    def _configure_chat_tags(self) -> None:
        w = self.chat_display
        w.tag_configure("role_user", font=("Segoe UI", 9, "bold"), background=PRIMARY_TINT, foreground=ACCENT, spacing1=8, spacing3=4)
        w.tag_configure("role_ai", font=("Segoe UI", 9, "bold"), background=VIOLET_TINT, foreground=VIOLET, spacing1=8, spacing3=4)
        w.tag_configure("role_sys", font=("Segoe UI", 9, "bold"), foreground=WARNING, spacing1=6, spacing3=2)
        w.tag_configure("md_h1", font=("Segoe UI", 13, "bold"), foreground=INK_STRONG, spacing1=6, spacing3=3)
        w.tag_configure("md_h2", font=("Segoe UI", 11, "bold"), foreground=INK_STRONG, spacing1=5, spacing3=2)
        w.tag_configure("md_h3", font=("Segoe UI", 10, "bold"), foreground=PRIMARY_LIGHT, spacing1=4, spacing3=2)
        w.tag_configure("md_bold", font=("Segoe UI", 10, "bold"), foreground=INK_STRONG)
        w.tag_configure("md_italic", font=("Segoe UI", 10, "italic"), foreground=TEXT_COLOR)
        w.tag_configure("md_body", font=("Segoe UI", 10), foreground=TEXT_COLOR)
        w.tag_configure("md_code", font=("Consolas", 9), background=SURFACE_2, foreground=PRIMARY_LIGHT)
        w.tag_configure("md_codeblock", font=("Consolas", 9), background=CODE_BG, foreground="#d4d4d4", lmargin1=10, lmargin2=10)

    def _init_welcome_chat(self) -> None:
        self._append_chat_message(
            "system",
            "Откройте лог слева и нажмите **«Разобрать лог»**, либо просто задайте вопрос здесь.\n"
            "Поддерживается **Markdown** (`**жирный**`, `` `код` ``, списки и блоки кода).",
        )

    def _append_chat_message(self, role: str, text: str) -> None:
        w = self.chat_display
        w.config(state=tk.NORMAL)
        if role == "user":
            w.insert(tk.END, " Вы ", "role_user")
            w.insert(tk.END, "\n", "md_body")
        elif role == "assistant":
            w.insert(tk.END, " ИИ ", "role_ai")
            w.insert(tk.END, "\n", "md_body")
        else:
            w.insert(tk.END, "Подсказка:\n", "role_sys")
        append_markdown(w, text)
        w.insert(tk.END, "\n", "md_body")
        w.see(tk.END)
        w.config(state=tk.DISABLED)

    def _reset_chat(self) -> None:
        self.chat_history.clear()
        self.chat_display.config(state=tk.NORMAL)
        self.chat_display.delete("1.0", tk.END)
        self.chat_display.config(state=tk.DISABLED)
        self._init_welcome_chat()

    def _on_chat_enter(self, event: tk.Event) -> Optional[str]:
        if event.state & 0x0001:
            return None
        self._on_send_chat()
        return "break"

    def _build_log_system_context(self) -> Optional[str]:
        if not self.current_result:
            return None
        return (
            "Ты — эксперт по технической поддержке Minecraft Java Edition (Forge, NeoForge, Fabric). "
            "Отвечай на понятном русском языке, используя Markdown. "
            "Ниже приведён компактный фрагмент текущего лога пользователя для контекста:\n\n"
            f"```text\n{self.current_result.snippet.text}\n```"
        )

    def _send_log_to_chat(self) -> None:
        if not self.current_result:
            messagebox.showinfo("Нет лога", "Сначала откройте или вставьте лог слева.")
            return
        if self.chat_busy:
            return
        self.chat_history.clear()
        self.chat_display.config(state=tk.NORMAL)
        self.chat_display.delete("1.0", tk.END)
        self.chat_display.config(state=tk.DISABLED)

        sys_ctx = self._build_log_system_context()
        if sys_ctx:
            self.chat_history.append({"role": "system", "content": sys_ctx})

        user_msg = (
            "Проанализируй этот лог Minecraft. Объясни простым языком:\n"
            "1. Что произошло\n"
            "2. Вероятный виновник\n"
            "3. Что сделать"
        )
        self._dispatch_chat_message(user_msg, display_text="Разобрать текущий лог")

    def _on_send_chat(self) -> None:
        if self.chat_busy:
            return
        msg = self.chat_input.get("1.0", tk.END).strip()
        if not msg:
            return
        self.chat_input.delete("1.0", tk.END)

        if not self.chat_history and self.current_result:
            sys_ctx = self._build_log_system_context()
            if sys_ctx:
                self.chat_history.append({"role": "system", "content": sys_ctx})

        self._dispatch_chat_message(msg, display_text=msg)

    def _dispatch_chat_message(self, prompt_text: str, display_text: str) -> None:
        self._refresh_ai_status()
        self.chat_history.append({"role": "user", "content": prompt_text})
        self._append_chat_message("user", display_text)

        self.chat_busy = True
        self.send_chat_btn.config(state=tk.DISABLED, text="...")

        messages_copy = list(self.chat_history)

        def worker() -> None:
            resp = chat_with_ai(messages_copy)
            self.after(0, lambda: self._on_chat_response(resp.ok, resp.content, resp.error))

        threading.Thread(target=worker, daemon=True).start()

    def _on_chat_response(self, ok: bool, content: str, error: Optional[str]) -> None:
        self.chat_busy = False
        self.send_chat_btn.config(state=tk.NORMAL, text="Отправить")
        if ok:
            self.chat_history.append({"role": "assistant", "content": content})
            self._append_chat_message("assistant", content)
        else:
            self._append_chat_message("system", f"**Ошибка ИИ:** {error or 'Не удалось получить ответ.'}")

    def _refresh_ai_status(self) -> None:
        cfg = get_ai_configuration()
        if cfg["configured"]:
            self.ai_status_label.config(
                text=f"ИИ готов ({cfg['provider']}: {cfg['model']})",
                bg=PRIMARY_TINT,
                fg=ACCENT,
                highlightbackground=PRIMARY_RING,
            )
        else:
            self.ai_status_label.config(
                text="Офлайн-режим (без API-ключа)",
                bg=SURFACE_2,
                fg=MUTED,
                highlightbackground=HAIRLINE,
            )

    def _open_api_key_file(self) -> None:
        path = ensure_api_key_file()
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except Exception:
            messagebox.showinfo("Файл API-ключа", f"Откройте этот файл вручную:\n{path}")
        self.after(1500, self._refresh_ai_status)

    def _open_file_dialog(self) -> None:
        file_path = filedialog.askopenfilename(
            title="Выберите лог или краш-репорт Minecraft",
            filetypes=[("Minecraft Logs", "*.log *.txt *.gz"), ("All files", "*.*")],
        )
        if not file_path:
            return
        self._load_file_path(Path(file_path))

    def _load_file_path(self, path: Path) -> None:
        try:
            if path.suffix.lower() == ".gz":
                with gzip.open(path, "rb") as gz_file:
                    raw = gz_file.read(15 * 1024 * 1024)
            else:
                raw = path.read_bytes()[: 15 * 1024 * 1024]
            text = raw.decode("utf-8", errors="replace")
        except OSError as exc:
            messagebox.showerror("Ошибка чтения", f"Не удалось открыть файл:\n{exc}")
            return

        self.current_filename = path.name
        self.file_info_label.config(text=f"Файл: {path.name} ({path.parent.parent.name})")
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", text)
        self._analyze_current_text()

    def _open_discover_dialog(self) -> None:
        files = discover_launcher_logs()
        if not files:
            messagebox.showinfo(
                "Поиск логов",
                "Не найдены стандартные папки .minecraft или лаунчеры.\nОткройте файл вручную через «Выбрать файл».",
            )
            return

        win = tk.Toplevel(self)
        win.title("Найденные логи и краш-репорты")
        win.geometry("680x380")
        win.configure(bg=BG)

        tk.Label(win, text="Дважды кликните по файлу, чтобы открыть:", font=("Segoe UI", 10, "bold"), bg=BG, fg=INK_STRONG).pack(anchor="w", padx=12, pady=(10, 6))

        listbox = tk.Listbox(win, bg=SURFACE, fg=TEXT_COLOR, font=("Segoe UI", 10), selectbackground=ACCENT, selectforeground=ON_PRIMARY, relief=tk.FLAT)
        listbox.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 12))

        for f in files:
            listbox.insert(tk.END, f"{f.name}  —  {f.launcher}  ({f.size_kb} КБ)")

        def on_select(_event=None) -> None:
            sel = listbox.curselection()
            if not sel:
                return
            chosen = files[sel[0]]
            win.destroy()
            self._load_file_path(Path(chosen.path))

        listbox.bind("<Double-Button-1>", on_select)

    def _clear_all(self) -> None:
        self.current_filename = ""
        self.current_result = None
        self.input_text.delete("1.0", tk.END)
        self.file_info_label.config(text="Выберите файл лога или отчёта (.log, .txt, .log.gz)")
        self.meta_bar.config(text="")
        for widget in (self.overview_text, self.key_lines_text, self.summary_text, self.snippet_text, self.details_text):
            widget.config(state=tk.NORMAL)
            widget.delete("1.0", tk.END)
            widget.config(state=tk.DISABLED)

    def _analyze_current_text(self) -> None:
        text = self.input_text.get("1.0", tk.END).strip()
        if not text:
            messagebox.showwarning("Пусто", "Вставьте текст лога или откройте файл.")
            return

        result = analyze_log(text, filename=self.current_filename)
        self.current_result = result
        self._render_result(result)
        self._refresh_ai_status()

    def _render_result(self, result: AnalysisResult) -> None:
        meta = result.metadata
        chips = [
            f"{meta.log_type}",
            f"MC {meta.minecraft_version or '?'}",
            f"{meta.loader or '?'}{(' ' + meta.loader_version) if meta.loader_version else ''}",
            f"{meta.total_lines} строк",
        ]
        if meta.max_ram_mb:
            chips.append(f"-Xmx {meta.max_ram_mb} МБ")
        self.meta_bar.config(text="  •  ".join(chips))

        # 1. Overview card
        ov = self.overview_text
        ov.config(state=tk.NORMAL)
        ov.delete("1.0", tk.END)

        for hint in result.missing_data_hints:
            ov.insert(tk.END, f"[!] Внимание: {hint}\n\n", "warning")

        if not result.issues:
            ov.insert(tk.END, "Явных ошибок по типовым правилам не найдено\n", "heading_info")
            ov.insert(tk.END, "Нажмите «Разобрать лог» в чате справа для глубокого анализа через ИИ.\n", "body")
        else:
            for idx, issue in enumerate(result.issues, 1):
                ov.insert(tk.END, f"{idx}. {issue.title}\n", "heading")
                ov.insert(tk.END, "ЧТО ПРОИЗОШЛО:\n", "label")
                ov.insert(tk.END, f"{issue.what_happened}\n", "body")
                ov.insert(tk.END, "ВЕРОЯТНЫЙ ВИНОВНИК:\n", "label")
                ov.insert(tk.END, f"{issue.likely_culprit}\n", "body")
                ov.insert(tk.END, "ЧТО СДЕЛАТЬ:\n", "label")
                for step in issue.steps_to_fix:
                    ov.insert(tk.END, f"  • {step}\n", "body")
                ov.insert(tk.END, "\n", "body")
        ov.config(state=tk.DISABLED)

        # 1b. Key lines card (Slide 3: Ключевые строки)
        kl = self.key_lines_text
        kl.config(state=tk.NORMAL)
        kl.delete("1.0", tk.END)
        matched = []
        for issue in result.issues:
            for ln in issue.matched_lines:
                if ln not in matched:
                    matched.append(ln)
        if not matched:
            matched = result.raw_excerpt.splitlines()[:10]
        for ln in matched[:12]:
            tag = "err_line" if ("FATAL" in ln or "Exception" in ln or "Error" in ln or "Caused by:" in ln) else None
            kl.insert(tk.END, ln + "\n", tag)
        kl.config(state=tk.DISABLED)

        # 2. Summary tab
        self.summary_text.config(state=tk.NORMAL)
        self.summary_text.delete("1.0", tk.END)
        self.summary_text.insert("1.0", result.human_summary or "(Сводка отсутствует)")
        self.summary_text.config(state=tk.DISABLED)

        # 3. Snippet tab
        snip = result.snippet
        self.snippet_stats_label.config(
            text=f"Сжато с {snip.original_line_count} до {snip.line_count} строк ({', '.join(snip.included_sections)})"
        )
        self.snippet_text.config(state=tk.NORMAL)
        self.snippet_text.delete("1.0", tk.END)
        self.snippet_text.insert("1.0", snip.text)
        self.snippet_text.config(state=tk.DISABLED)

        # 4. Details tab
        self.details_text.config(state=tk.NORMAL)
        self.details_text.delete("1.0", tk.END)
        self.details_text.insert(tk.END, "=== ФРАГМЕНТ СЫРОГО ЛОГА ===\n")
        self.details_text.insert(tk.END, result.raw_excerpt + "\n\n")
        self.details_text.insert(tk.END, f"=== ОБНАРУЖЕННЫЕ МОДЫ ({len(meta.mods)}) ===\n")
        if meta.mods:
            for m in meta.mods:
                self.details_text.insert(tk.END, f"- {m.mod_id} {m.version}\n")
        else:
            self.details_text.insert(tk.END, "(Список модов в этом файле не найден)\n")
        self.details_text.config(state=tk.DISABLED)

        self._select_tab("overview")

    def _copy_summary(self) -> None:
        if not self.current_result:
            return
        self.clipboard_clear()
        self.clipboard_append(self.current_result.human_summary)
        messagebox.showinfo("Скопировано", "Полная сводка скопирована в буфер обмена.")

    def _copy_snippet(self) -> None:
        if not self.current_result:
            return
        self.clipboard_clear()
        self.clipboard_append(self.current_result.snippet.text)
        messagebox.showinfo("Скопировано", "Компактный фрагмент скопирован в буфер обмена.")

    def _copy_prompt(self) -> None:
        if not self.current_result:
            return
        self.clipboard_clear()
        self.clipboard_append(self.current_result.snippet.prompt)
        messagebox.showinfo("Скопировано", "Готовый промпт с фрагментом скопирован в буфер обмена.")


def run_gui() -> None:
    """Launch the standalone Tkinter desktop application."""
    app = MLogReaderApp()
    app.mainloop()

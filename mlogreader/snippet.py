"""Smart context extractor (Stage 2) for compact AI-ready error snippets."""

import re
from typing import List

from .models import ContextSnippet, DetectedIssue, LogMetadata

RE_ERROR_ANCHOR = re.compile(
    r"(?:---- Minecraft Crash Report ----|FATAL|ERROR\]|Exception:|Error:|Caused by:|MixinTransformerError|OutOfMemoryError|Mod resolution failed)"
)
RE_NOISE_LINE = re.compile(
    r"^(?:\[[\d:]+\]\s+\[[^\]]+/(?:DEBUG|TRACE)\]|at java\.base/|at sun\.reflect\.|at jdk\.internal\.)"
)


def _find_primary_error_index(lines: List[str]) -> int:
    """Locate the most relevant error line index to center the snippet around."""
    for idx, line in enumerate(lines):
        if "---- Minecraft Crash Report ----" in line or "FATAL" in line:
            return idx
    for idx, line in enumerate(lines):
        if RE_ERROR_ANCHOR.search(line):
            return idx
    return max(0, len(lines) - 120)


def _extract_caused_by_blocks(lines: List[str], max_lines: int = 70) -> List[str]:
    """Extract all 'Caused by:' lines along with their top stack frames."""
    blocks: List[str] = []
    i = 0
    while i < len(lines) and len(blocks) < max_lines:
        if lines[i].lstrip().startswith("Caused by:"):
            blocks.append(lines[i])
            added = 0
            j = i + 1
            while j < len(lines) and added < 5 and len(blocks) < max_lines:
                frame = lines[j]
                if not frame.lstrip().startswith("at ") and not frame.lstrip().startswith("..."):
                    break
                if not RE_NOISE_LINE.search(frame.strip()):
                    blocks.append(frame)
                    added += 1
                j += 1
            i = j
        else:
            i += 1
    return blocks


def _dedupe_consecutive(lines: List[str]) -> List[str]:
    """Collapse repeated identical lines to keep snippet compact."""
    out: List[str] = []
    prev = None
    repeat_count = 0
    for line in lines:
        if line == prev:
            repeat_count += 1
        else:
            if repeat_count > 0:
                out.append(f"... (предыдущая строка повторена ещё {repeat_count} раз)")
                repeat_count = 0
            out.append(line)
            prev = line
    if repeat_count > 0:
        out.append(f"... (предыдущая строка повторена ещё {repeat_count} раз)")
    return out


def build_context_snippet(
    text: str,
    meta: LogMetadata,
    issues: List[DetectedIssue],
    target_lines: int = 200,
) -> ContextSnippet:
    """Build a compact 150-250 line snippet with metadata, error window, Caused by chain, and mods."""
    lines = text.splitlines()
    original_count = len(lines)
    sections: List[str] = []
    out_lines: List[str] = []

    sections.append("Метаданные среды")
    out_lines.append("=== МЕТАДАННЫЕ MINECRAFT ===")
    out_lines.append(f"Тип файла: {meta.log_type} (всего строк: {original_count})")
    out_lines.append(f"Версия Minecraft: {meta.minecraft_version or 'неизвестно'}")
    loader_str = meta.loader or "неизвестно"
    if meta.loader_version:
        loader_str += f" {meta.loader_version}"
    out_lines.append(f"Загрузчик: {loader_str}")
    if meta.java_version:
        out_lines.append(f"Java: {meta.java_version}")
    if meta.max_ram_mb:
        out_lines.append(f"Выделенная ОЗУ (-Xmx): {meta.max_ram_mb} MB")
    if issues:
        out_lines.append(
            "Предварительный диагноз локального парсера: "
            + "; ".join(f"[{i.rule_id}] {i.title}" for i in issues)
        )
    out_lines.append("")

    anchor = _find_primary_error_index(lines)
    before = 35
    after = 95
    start = max(0, anchor - before)
    end = min(original_count, anchor + after)
    window_raw = lines[start:end]
    if original_count > 400:
        window_filtered = [l for l in window_raw if not RE_NOISE_LINE.search(l.strip())]
        if len(window_filtered) >= 25:
            window_raw = window_filtered

    window_clean = _dedupe_consecutive(window_raw)
    sections.append(f"Фрагмент вокруг ошибки (строки {start + 1}–{end})")
    out_lines.append(f"=== КЛЮЧЕВОЙ ФРАГМЕНТ ОШИБКИ (строки {start + 1}–{end} из {original_count}) ===")
    out_lines.extend(window_clean[:140])
    out_lines.append("")

    caused_by_lines = _extract_caused_by_blocks(lines, max_lines=50)
    if caused_by_lines:
        sections.append("Цепочка Caused by:")
        out_lines.append("=== ЦЕПОЧКА CAUSED BY ===")
        out_lines.extend(caused_by_lines)
        out_lines.append("")

    if meta.mods:
        sections.append(f"Список модов ({len(meta.mods)})")
        out_lines.append(f"=== МОДЫ ({len(meta.mods)} обнаружено, показано до 45) ===")
        for mod in meta.mods[:45]:
            ver = f" ({mod.version})" if mod.version else ""
            out_lines.append(f"- {mod.mod_id}{ver}")
        if len(meta.mods) > 45:
            out_lines.append(f"... и ещё {len(meta.mods) - 45} модов")
    elif meta.suspect_mods:
        sections.append("Подозрительные .jar файлы")
        out_lines.append("=== УПОМЯНУТЫЕ .JAR ФАЙЛЫ ===")
        for jar in meta.suspect_mods[:20]:
            out_lines.append(f"- {jar}")

    if len(out_lines) > max(target_lines + 50, 250):
        out_lines = out_lines[:250]
        out_lines.append("... (фрагмент сокращён до 250 строк)")

    snippet_text = "\n".join(out_lines)
    prompt = (
        "Ты — эксперт по технической поддержке Minecraft Java Edition (Forge, NeoForge, Fabric).\n"
        "Проанализируй приведённый очищенный фрагмент лога/краш-репорта и отвечай на простом русском языке в структуре:\n"
        "1. **Что произошло** (1–2 предложения без сложного жаргона)\n"
        "2. **Вероятный виновник** (конкретный мод, класс, конфиг или настройка)\n"
        "3. **Что сделать** (чёткие пошаговые действия)\n"
        "Если данных во фрагменте недостаточно, честно скажи, какой файл ещё нужен (например, `debug.log` или полный `crash-report.txt`).\n\n"
        "```text\n"
        f"{snippet_text}\n"
        "```"
    )

    return ContextSnippet(
        text=snippet_text,
        prompt=prompt,
        line_count=len(out_lines),
        original_line_count=original_count,
        included_sections=sections,
    )

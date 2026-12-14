"""Main offline log & crash-report analyzer."""

import re
from typing import List

from .metadata import extract_metadata
from .models import AnalysisResult, DetectedIssue, LogMetadata
from .rules import run_rules
from .snippet import build_context_snippet
from .summary import build_human_summary

RE_FATAL_MARKER = re.compile(
    r"(?:/FATAL\]|---- Minecraft Crash Report ----|Crash report saved|Preparing crash report|OutOfMemoryError|MixinTransformerError|ModLoadingException)"
)
RE_ERROR_LINE = re.compile(r"(?:/ERROR\]|/FATAL\]|Caused by:|Exception:|Error:)")


def _fallback_issue_from_trace(text: str, meta: LogMetadata) -> List[DetectedIssue]:
    """If no specific rule matched, check whether the log actually crashed or exited cleanly."""
    lines = text.splitlines()
    has_fatal = bool(RE_FATAL_MARKER.search(text))
    clean_exit = "Stopping!" in text or "All dimensions are saved" in text

    if not has_fatal and clean_exit:
        return [
            DetectedIssue(
                rule_id="clean_session",
                severity="info",
                title="Критического краша не обнаружено (штатное завершение)",
                what_happened="В этом логе нет фатального сбоя — игра работала и закрылась штатно. Отдельные `[WARN]`/`[ERROR]` при загрузке модов в крупных сборках обычно не приводят к вылету.",
                likely_culprit="Нет критического виновника.",
                steps_to_fix=[
                    "Если вылет всё-таки был, проверьте более свежий файл лога или папку `crash-reports/`.",
                    "Если вас интересуют отдельные ошибки модов во время загрузки, откройте вкладку «Фрагмент для ИИ» или «Детали / Стектрейс».",
                ],
                matched_lines=[],
                confidence="medium",
            )
        ]

    error_lines = [l.strip() for l in lines if RE_ERROR_LINE.search(l) and "/WARN]" not in l]
    if not error_lines:
        return []

    caused_by = [l for l in error_lines if l.startswith("Caused by:")]
    primary = caused_by[-1] if caused_by else error_lines[0]

    culprit_parts = []
    if meta.suspect_classes:
        culprit_parts.append(f"классы/миксины: {', '.join(meta.suspect_classes[:3])}")
    if meta.suspect_mods:
        culprit_parts.append(f"файлы модов: {', '.join(meta.suspect_mods[:3])}")
    culprit = "; ".join(culprit_parts) if culprit_parts else f"Ошибка в строке: `{primary[:140]}`"

    return [
        DetectedIssue(
            rule_id="generic_exception",
            severity="error",
            title="Обнаружена неизвестная ошибка или исключение",
            what_happened=(
                "В логе зафиксирована ошибка (`Exception`/`Error`), но она не подошла ни под одно из известных типовых правил локального парсера."
            ),
            likely_culprit=culprit,
            steps_to_fix=[
                "Воспользуйтесь вкладкой «Фрагмент для ИИ» и кнопкой «Объяснить через ИИ» для точного разбора.",
                "Проверьте последние добавленные или обновлённые моды — попробуйте временно отключить их методом половинного деления.",
                "Убедитесь, что у вас полный `debug.log` или `crash-report-*.txt`, если в текущем логе не хватает стектрейса.",
            ],
            matched_lines=error_lines[:8],
            confidence="low",
        )
    ]


def _check_missing_data(text: str, meta: LogMetadata, issues: List[DetectedIssue]) -> List[str]:
    """Generate honest hints when the log lacks critical information."""
    hints: List[str] = []

    if meta.total_lines < 15:
        hints.append(
            "Текст очень короткий (менее 15 строк). Возможно, вы скопировали только конец лога — лучше открыть полный файл."
        )

    if meta.log_type == "latest.log" and not any(i.confidence == "high" for i in issues):
        hints.append(
            "Это `latest.log` — в нём часто нет подробных причин конфликта модов. Для точной диагностики откройте `logs/debug.log` или файл из папки `crash-reports/`."
        )

    if not meta.minecraft_version or not meta.loader:
        hints.append(
            "В предоставленном фрагменте не удалось определить версию Minecraft или загрузчик (Forge/NeoForge/Fabric). Убедитесь, что начало файла не обрезано."
        )

    if "---- Minecraft Crash Report ----" in text and "A detailed walkthrough of the error" not in text:
        hints.append(
            "Краш-репорт выглядит обрезанным (отсутствует секция системной информации и списка модов)."
        )

    return hints


def _extract_raw_excerpt(text: str, max_lines: int = 120) -> str:
    """Return a readable raw excerpt around the first fatal/error/crash marker."""
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text

    anchor = 0
    for idx, line in enumerate(lines):
        if RE_FATAL_MARKER.search(line):
            anchor = idx
            break
    if anchor == 0:
        for idx, line in enumerate(lines):
            if RE_ERROR_LINE.search(line) and "/WARN]" not in line:
                anchor = idx
                break

    start = max(0, anchor - 15)
    end = min(len(lines), start + max_lines)
    excerpt_lines = lines[start:end]
    prefix = f"... (пропущено {start} строк сверху)\n" if start > 0 else ""
    suffix = f"\n... (пропущено {len(lines) - end} строк снизу)" if end < len(lines) else ""
    return prefix + "\n".join(excerpt_lines) + suffix


def analyze_log(text: str, filename: str = "") -> AnalysisResult:
    """Analyze a Minecraft log or crash report offline and prepare AI context."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    meta = extract_metadata(normalized, filename)
    issues = run_rules(normalized, meta)

    if not issues:
        issues = _fallback_issue_from_trace(normalized, meta)

    missing_hints = _check_missing_data(normalized, meta, issues)
    snippet = build_context_snippet(normalized, meta, issues)
    raw_excerpt = _extract_raw_excerpt(normalized)
    human_summary = build_human_summary(normalized, meta, issues)

    return AnalysisResult(
        metadata=meta,
        issues=issues,
        missing_data_hints=missing_hints,
        raw_excerpt=raw_excerpt,
        snippet=snippet,
        human_summary=human_summary,
        is_truncated_or_incomplete=bool(missing_hints),
    )

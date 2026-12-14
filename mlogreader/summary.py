"""Plain-language factual summary of everything that happened in a Minecraft log."""

import re
from collections import Counter
from typing import List

from .models import DetectedIssue, LogMetadata

RE_TIMESTAMP_PREFIX = re.compile(r"^\[[^\]]+\]\s+\[[^\]]+\]\s*(?:\[[^\]]+\]:?\s*)?")
RE_MOD_LOADING_WARN_PROBE = re.compile(r"Error loading class:.*ClassNotFoundException", re.IGNORECASE)


def _summarize_error_categories(lines: List[str]) -> List[str]:
    """Group non-WARN ERROR/FATAL events into concise human-readable facts without fix advice."""
    facts: List[str] = []
    seen_keys = set()

    # Counters for noisy repeated categories
    missing_textures = 0
    missing_items_mods: Counter = Counter()
    bad_attributes = 0
    broken_data_files: List[str] = []
    config_range_warnings: List[str] = []
    cosmetic_errors = 0
    packet_errors = 0
    network_ping_errors = 0
    early_class_loads: List[str] = []
    other_errors: List[str] = []

    for raw in lines:
        if "/WARN]" in raw or "/DEBUG]" in raw or "/TRACE]" in raw:
            continue
        if RE_MOD_LOADING_WARN_PROBE.search(raw):
            continue

        if "/ERROR]" not in raw and "/FATAL]" not in raw and not raw.lstrip().startswith("Caused by:"):
            continue

        if "Using missing texture" in raw or "unable to load" in raw and "texture" in raw.lower():
            missing_textures += 1
            continue

        if "No items with following names exist:" in raw:
            m = re.search(r"\[([a-zA-Z0-9_.-]+)/\]:", raw)
            missing_items_mods[m.group(1) if m else "мод"] += 1
            continue

        if "does not belong to a known attribute" in raw or "has no attributes" in raw:
            bad_attributes += 1
            continue

        if "Couldn't parse data file" in raw:
            m = re.search(r"Couldn't parse data file\s+([^\s]+)", raw)
            if m and m.group(1) not in broken_data_files:
                broken_data_files.append(m.group(1))
            continue

        if "outside of range" in raw:
            clean = RE_TIMESTAMP_PREFIX.sub("", raw).strip()
            if clean not in config_range_warnings:
                config_range_warnings.append(clean[:140])
            continue

        if "Failed to load cosmetic" in raw:
            cosmetic_errors += 1
            continue

        if "Failed to handle packet" in raw:
            packet_errors += 1
            continue

        if "Can't ping" in raw:
            network_ping_errors += 1
            continue

        if "loaded too early" in raw:
            clean = RE_TIMESTAMP_PREFIX.sub("", raw).strip()
            if clean not in early_class_loads:
                early_class_loads.append(clean[:140])
            continue

        # Capture remaining distinct ERROR/FATAL/Caused by lines (up to 10)
        clean = RE_TIMESTAMP_PREFIX.sub("", raw).strip()
        key = clean[:80]
        if clean and key not in seen_keys and len(other_errors) < 10:
            seen_keys.add(key)
            other_errors.append(clean[:180])

    if broken_data_files:
        shown = ", ".join(broken_data_files[:6])
        more = f" (и ещё {len(broken_data_files) - 6})" if len(broken_data_files) > 6 else ""
        facts.append(f"• Повреждённые или пустые JSON-файлы данных: {shown}{more}.")

    if config_range_warnings:
        facts.append(f"• Значения в конфигах вне допустимого диапазона: {'; '.join(config_range_warnings[:3])}.")

    if early_class_loads:
        facts.append(f"• Слишком ранняя загрузка классов при старте: {'; '.join(early_class_loads[:2])}.")

    if missing_items_mods:
        mods_str = ", ".join(f"{k} ({v}x)" for k, v in missing_items_mods.most_common(4))
        facts.append(f"• Моды ссылаются на отсутствующие в сборке предметы: {mods_str}.")

    if missing_textures:
        facts.append(f"• Отсутствующие текстуры при загрузке ресурсов: {missing_textures} шт.")

    if bad_attributes:
        facts.append(f"• Неизвестные или отсутствующие атрибуты сущностей: {bad_attributes} записей.")

    if cosmetic_errors:
        facts.append(f"• Ошибки загрузки косметики (Essential/плащи): {cosmetic_errors} раз.")

    if packet_errors:
        facts.append(f"• Ошибки обработки сетевых пакетов во время игры: {packet_errors} раз.")

    if network_ping_errors:
        facts.append(f"• Не удалось пропинговать серверы в списке: {network_ping_errors} раз.")

    for err in other_errors:
        facts.append(f"• {err}")

    return facts


def build_human_summary(text: str, meta: LogMetadata, issues: List[DetectedIssue]) -> str:
    """Build a complete, plain-Russian factual summary of the log without fix suggestions."""
    lines = text.splitlines()
    out: List[str] = []

    # 1. Configuration & environment
    out.append("=== 1. КОНФИГУРАЦИЯ И СРЕДА ЗАПУСКА ===")
    out.append(f"• Тип файла: {meta.log_type} ({meta.total_lines} строк)")
    out.append(f"• Версия Minecraft: {meta.minecraft_version or 'не указана в логе'}")
    loader_str = meta.loader or "не указан"
    if meta.loader_version:
        loader_str += f" {meta.loader_version}"
    out.append(f"• Загрузчик модов: {loader_str}")
    out.append(f"• Java: {meta.java_version or 'не указана в логе'}")
    out.append(f"• Выделенная ОЗУ (-Xmx): {f'{meta.max_ram_mb} МБ' if meta.max_ram_mb else 'не указана в логе'}")
    if meta.jvm_args:
        out.append(f"• Параметры JVM: {meta.jvm_args[0]}")

    if meta.mods:
        out.append(f"• Загруженные моды: обнаружено {len(meta.mods)} (полный список во вкладке «Детали / Стектрейс»)")
    elif meta.suspect_mods:
        out.append(f"• Упомянутые .jar файлы модов: {', '.join(meta.suspect_mods[:10])}")
    out.append("")

    # 2. Main events / issues (purely factual, no advice)
    out.append("=== 2. ЧТО ПРОИСХОДИЛО ПРИ ЗАПУСКЕ И В ИГРЕ ===")
    mixin_probes = sum(1 for l in lines if RE_MOD_LOADING_WARN_PROBE.search(l))
    if mixin_probes:
        out.append(f"• Проверка совместимости модов (Mixin-пробы отсутствующих опциональных модов): {mixin_probes} штатных предупреждений.")

    if issues:
        for issue in issues:
            if issue.rule_id == "clean_session":
                continue
            out.append(f"• [{issue.severity.upper()}] {issue.title}: {issue.what_happened} Задействовано: {issue.likely_culprit}")

    event_facts = _summarize_error_categories(lines)
    if event_facts:
        out.extend(event_facts)
    elif not issues:
        out.append("• Заметных ошибок или исключений в логе не зафиксировано.")
    out.append("")

    # 3. World & Session outcome
    out.append("=== 3. СОСТОЯНИЕ МИРА И ИТОГ СЕССИИ ===")
    has_crash_saved = any("Crash report saved" in l or "Report saved to:" in l for l in lines)
    has_fatal = any("/FATAL]" in l or "OutOfMemoryError" in l or "ModLoadingException" in l for l in lines)
    has_stopping = any("Minecraft/]: Stopping!" in l or "Stopping!" in l for l in lines)
    saved_dims = sum(1 for l in lines if "All chunks are saved" in l or "All dimensions are saved" in l)

    if saved_dims:
        out.append(f"• Сохранение мира: зафиксировано сохранение чанков/измерений ({saved_dims} записей).")

    if has_crash_saved:
        crash_lines = [l.strip() for l in lines if "Crash report saved" in l or "Report saved to:" in l]
        out.append(f"• Итог: игра завершилась крашем, сохранён отчёт ({crash_lines[-1][:140]}).")
    elif has_fatal:
        out.append("• Итог: зафиксирован критический сбой (FATAL), из-за которого запуск или игра были прерваны.")
    elif has_stopping:
        out.append("• Итог: игра дошла до штатной остановки (`Stopping!`) без фатального краша.")
    else:
        out.append("• Итог: в логе нет явного маркера завершения (`Stopping!` или краш-репорта) — возможно, процесс был закрыт принудительно или лог обрезан.")

    return "\n".join(out)

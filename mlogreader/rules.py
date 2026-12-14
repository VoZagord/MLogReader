"""Extensible offline rule engine for diagnosing Minecraft Java Edition logs."""

import re
from dataclasses import dataclass
from typing import Callable, List, Optional

from .models import DetectedIssue, LogMetadata

# Strip Minecraft section-sign formatting codes (§e, §6, §r, etc.) and replacement char x
RE_MC_COLOR = re.compile(r"[§\ufffd][0-9a-fk-or]", re.IGNORECASE)


def _strip_mc_colors(text: str) -> str:
    return RE_MC_COLOR.sub("", text)


@dataclass
class RuleDefinition:
    """Declarative + callable rule for matching a known Minecraft error."""

    rule_id: str
    severity: str  # critical, error, warning, info
    title: str
    pattern: re.Pattern
    build_issue: Callable[[re.Match, str, LogMetadata], DetectedIssue]


def _collect_matching_lines(text: str, pattern: re.Pattern, max_lines: int = 8) -> List[str]:
    """Return up to max_lines lines from text matching the pattern."""
    results = []
    for line in text.splitlines():
        if pattern.search(line):
            stripped = line.strip()
            if stripped and stripped not in results:
                results.append(stripped)
            if len(results) >= max_lines:
                break
    return results


def _extract_culprit_jar_from_trace(text: str, start_pos: int = 0) -> Optional[str]:
    """Extract the first non-Minecraft/non-Forge mod .jar from the Caused by or crash stacktrace."""
    window = text[start_pos : start_pos + 8000]
    caused_pos = window.rfind("Caused by:")
    search_slice = window[caused_pos:] if caused_pos != -1 else window
    for m in re.finditer(r"~\[([a-zA-Z0-9_.+-]+\.jar)[^\]]*\]", search_slice):
        jar = m.group(1)
        lower = jar.lower()
        if re.match(r"^\d+\.\d+(?:\.\d+)?\.jar$", lower):
            continue
        if not lower.startswith(
            ("client-", "server-", "forge-", "neoforge-", "fmlcore-", "fmlloader-", "modlauncher-", "minecraft-", "bootstraplauncher-")
        ):
            return jar
    return None


# --- Rule builders ---


def _build_oom_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    detail = match.group(0)
    ram_note = (
        f" Сейчас в настройках JVM выделено примерно {meta.max_ram_mb} МБ (`-Xmx`)."
        if meta.max_ram_mb
        else ""
    )
    if "Metaspace" in detail:
        what = f"Закончилась память для загрузки классов Java (Metaspace).{ram_note}"
        steps = [
            "Увеличьте лимит Metaspace или уберите жёсткое ограничение `-XX:MaxMetaspaceSize` в параметрах JVM.",
            "Если в сборке очень много крупных модов, уменьшите их количество или обновите Java до актуальной LTS-версии (Java 17 или 21).",
        ]
    else:
        what = f"Minecraft использовал всю доступную оперативную память (`OutOfMemoryError`).{ram_note}"
        suggested_ram = (
            "6–8 ГБ (`-Xmx6G` или `-Xmx8G`)"
            if (meta.max_ram_mb or 0) < 6144
            else "8–10 ГБ (но не более 70% от всей ОЗУ ПК)"
        )
        steps = [
            f"Увеличьте выделенную память в настройках лаунчера (рекомендуется {suggested_ram} для крупных сборок).",
            "Проверьте, не установлены ли слишком тяжёлые ресурс-паки или шейдеры высокого разрешения.",
            "Если памяти уже достаточно, проверьте логи на утечку памяти в одном из недавно добавленных модов.",
        ]

    return DetectedIssue(
        rule_id="oom_error",
        severity="critical",
        title="Нехватка оперативной памяти (OutOfMemoryError)",
        what_happened=what,
        likely_culprit="Ограничение памяти JVM (`-Xmx`) или слишком тяжёлая сборка модов / ресурс-паков.",
        steps_to_fix=steps,
        matched_lines=_collect_matching_lines(text, re.compile(r"OutOfMemoryError|-Xmx\d+[mMgG]")),
        confidence="high",
    )


def _build_missing_dependency_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    clean_text = _strip_mc_colors(text)
    culprits = []

    # Fabric: "Mod 'Sodium' (sodium) 0.5.8 requires any version of fabric-api"
    for m in re.finditer(
        r"Mod\s+'([^']+)'\s*\(([^)]+)\).*?requires\s+([^\n\r]+)", clean_text, re.IGNORECASE
    ):
        culprits.append(f"Мод `{m.group(1)}` (`{m.group(2)}`) требует `{m.group(3).strip()}`")

    # Forge/NeoForge table: "Mod ID: 'geckolib', Requested by: 'alexsmobs', Expected range: '[4.4,)'"
    for m in re.finditer(
        r"Mod ID:\s*'([^']+)',\s*Requested by:\s*'([^']+)'[^\n\r]*Expected range:\s*'([^']+)'",
        clean_text,
        re.IGNORECASE,
    ):
        culprits.append(
            f"Мод `{m.group(2)}` требует `{m.group(1)}` (нужна версия: `{m.group(3)}`)"
        )

    # Forge ModLoadingException: "Mod tinymobfarm requires uilib 0.3.1 or above\nCurrently, uilib is 0.2.4"
    for m in re.finditer(
        r"ModLoadingException:\s*Mod\s+([a-zA-Z0-9_.-]+)\s+requires\s+([a-zA-Z0-9_.-]+)\s+([^\n\r]+)(?:\n\s*Currently,\s*\2\s+is\s+([^\n\r]+))?",
        clean_text,
        re.IGNORECASE,
    ):
        cur = f" (сейчас установлена `{m.group(4).strip()}`)" if m.group(4) else ""
        culprits.append(f"Мод `{m.group(1)}` требует `{m.group(2)}` версии `{m.group(3).strip()}`{cur}")

    if not culprits:
        for m in re.finditer(
            r"Mod\s+([a-zA-Z0-9_.-]+)\s+requires\s+([a-zA-Z0-9_.-]+(?:\s+[^\n\r]+)?)",
            clean_text,
        ):
            culprits.append(f"`{m.group(1)}` требует `{m.group(2).strip()}`")

    culprit_text = (
        "; ".join(culprits[:3])
        if culprits
        else "У одного из модов отсутствует обязательная библиотека или установлена неверная её версия."
    )

    return DetectedIssue(
        rule_id="missing_dependency",
        severity="critical",
        title="Отсутствует или несовместима зависимость (библиотека мода)",
        what_happened="Загрузчик модов остановил запуск, так как одному или нескольким модам не хватает обязательного мода-зависимости или установлена неподходящая версия.",
        likely_culprit=culprit_text,
        steps_to_fix=[
            "Внимательно посмотрите название отсутствующего мода/библиотеки и нужную версию в блоке «Вероятный виновник».",
            "Скачайте или обновите указанную зависимость с Modrinth / CurseForge именно под вашу версию Minecraft и загрузчика.",
            "Если старая версия библиотеки уже есть в папке `mods`, замените её на новую.",
        ],
        matched_lines=_collect_matching_lines(
            clean_text,
            re.compile(
                r"Missing or unsupported mandatory dependencies|Mod resolution failed|ModLoadingException:\s*Mod\s+.*requires|Currently,.*is\s+|Mod ID:\s*'",
                re.IGNORECASE,
            ),
        ),
        confidence="high",
    )


def _build_mixin_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    mixin_name = None
    target_class = None
    from_mod = None

    m_apply = re.search(r"Mixin apply\s+(?:for mod\s+([a-zA-Z0-9_.-]+)\s+)?failed\s+([^\s:]+)", text)
    if m_apply:
        from_mod = m_apply.group(1)
        mixin_name = m_apply.group(2)

    if not mixin_name:
        m_cls = re.search(r"from\s+([^\s]+\.json):([^\s]+)|([a-zA-Z0-9_.$]+Mixin[a-zA-Z0-9_.$]*)", text)
        if m_cls:
            mixin_name = m_cls.group(2) or m_cls.group(3)

    m_target = re.search(r"into\s+([a-zA-Z0-9_.$]+)", text)
    if m_target:
        target_class = m_target.group(1)

    parts = []
    if from_mod:
        parts.append(f"мод `{from_mod}`")
    if mixin_name:
        parts.append(f"миксин `{mixin_name}`")
    if target_class:
        parts.append(f"целевой класс `{target_class}`")

    culprit = ", ".join(parts) if parts else "Конфликт между двумя модами, изменяющими один и тот же код игры (Mixin)."

    return DetectedIssue(
        rule_id="mixin_conflict",
        severity="critical",
        title="Ошибка Mixin (конфликт модификации кода игры)",
        what_happened="Один из модов не смог применить свой Mixin-патч к классу Minecraft или другого мода. Обычно это происходит из-за несовместимости двух модов или несоответствия версии мода версии игры/загрузчика.",
        likely_culprit=culprit,
        steps_to_fix=[
            "Проверьте, точно ли версия указанного мода соответствует вашей версии Minecraft и Forge/NeoForge/Fabric.",
            "Если конфликтуют два мода, меняющие одну и ту же механику (например, оптимизацию рендера, анимации, инвентарь), попробуйте временно убрать один из них.",
            "Обновите проблемный мод и его библиотеки до последних версий.",
        ],
        matched_lines=_collect_matching_lines(
            text,
            re.compile(r"MixinTransformerError|MixinApplyError|Mixin apply.*failed|InvalidInjectionException|Critical injection failure"),
        ),
        confidence="high" if (from_mod or mixin_name) else "medium",
    )


def _build_render_conflict_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    mod_names = {m.mod_id.lower() for m in meta.mods} | {j.lower() for j in meta.suspect_mods}
    has_optifine = any("optifine" in m or "optifabric" in m for m in mod_names)
    has_modern_render = any(
        any(r in m for r in ("sodium", "iris", "embeddium", "oculus", "rubidium"))
        for m in mod_names
    )

    if has_optifine and has_modern_render:
        culprit = "Одновременное использование OptiFine/OptiFabric вместе с Sodium/Iris/Embeddium/Oculus/Rubidium."
        what = "OptiFine глубоко изменяет движок рендера Minecraft и полностью несовместим с современными модами оптимизации (Sodium, Embeddium, Iris, Oculus)."
        steps = [
            "Удалите `OptiFine` (и `OptiFabric`, если есть) из папки `mods`.",
            "Для шейдеров на Fabric используйте связку `Sodium + Iris`; на Forge/NeoForge — `Embeddium + Oculus`.",
        ]
    else:
        culprit = "Ошибка графической подсистемы / OpenGL (драйвер видеокарты, шейдеры или рендер-мод)."
        what = "Произошла ошибка OpenGL или рендера при инициализации графики."
        steps = [
            "Проверьте совместимость версий рендер-модов между собой (например, `Iris` ↔ `Sodium`, `Oculus` ↔ `Embeddium`).",
            "Временно отключите шейдеры, чтобы проверить, не вызывает ли сбой конкретный шейдерпак.",
            "Обновите драйверы видеокарты (NVIDIA / AMD / Intel).",
        ]

    return DetectedIssue(
        rule_id="render_conflict",
        severity="error",
        title="Ошибка рендера или конфликт рендер-модов",
        what_happened=what,
        likely_culprit=culprit,
        steps_to_fix=steps,
        matched_lines=_collect_matching_lines(
            text,
            re.compile(r"GL_INVALID_OPERATION|OpenGL Error|GLFW error|OptiFine.*conflicts", re.IGNORECASE),
        ),
        confidence="high" if (has_optifine and has_modern_render) else "medium",
    )


def _build_java_version_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    java_info = f" (обнаружена Java: {meta.java_version})" if meta.java_version else ""
    return DetectedIssue(
        rule_id="java_version_mismatch",
        severity="critical",
        title="Неподходящая версия Java",
        what_happened=f"Один из модов или сам Minecraft скомпилирован под более новую версию Java, чем та, которой сейчас запускается игра{java_info}.",
        likely_culprit="Устаревшая или неподходящая версия Java в настройках лаунчера (`UnsupportedClassVersionError`).",
        steps_to_fix=[
            "Для Minecraft 1.20.5+ и 1.21+ установите и выберите в лаунчере **Java 21**.",
            "Для Minecraft 1.18 – 1.20.4 используйте **Java 17**.",
            "Для Minecraft 1.16.5 и старше обычно требуется **Java 8** (или Java 11).",
        ],
        matched_lines=_collect_matching_lines(text, re.compile(r"UnsupportedClassVersionError|class file version")),
        confidence="high",
    )


def _build_duplicate_mod_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    return DetectedIssue(
        rule_id="duplicate_mod",
        severity="critical",
        title="Найден дубликат мода",
        what_happened="В папке `mods` обнаружены два файла одного и того же мода (возможно, старая и новая версии одновременно).",
        likely_culprit="Дубликат `.jar` файла в папке `mods`.",
        steps_to_fix=[
            "Откройте папку `mods` и найдите повторяющийся мод (часто названия отличаются только версией).",
            "Удалите более старую копию, оставив только один `.jar` файл.",
        ],
        matched_lines=_collect_matching_lines(text, re.compile(r"Duplicate mod|Found duplicate mods|is loaded twice", re.IGNORECASE)),
        confidence="high",
    )


def _build_ticking_entity_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    entity_match = re.search(r"Entity Type:\s*([^\n\r]+)", text)
    block_match = re.search(r"Block entity being ticked:\s*([^\n\r]+)|Name:\s*([^\n\r]+)", text)
    target = (
        entity_match.group(1).strip()
        if entity_match
        else (block_match.group(1) or block_match.group(2)).strip() if block_match else "сущность или блок-сущность в мире"
    )
    return DetectedIssue(
        rule_id="ticking_entity",
        severity="critical",
        title="Ошибка при обновлении сущности или блока (Ticking Entity / Block Entity)",
        what_happened="Мир загрузился, но одна из сущностей (моб/предмет) или функциональных блоков (механизм/сундук) вызвала исключение во время тика игры.",
        likely_culprit=f"Проблемный объект: `{target}`.",
        steps_to_fix=[
            "Проверьте, какому моду принадлежит указанный объект, и обновите этот мод.",
            "Если мир не открывается: включите `removeErroringEntities = true` и `removeErroringBlockEntities = true` в конфиге Forge/NeoForge (`forge-server.toml` / `neoforge-server.toml`), зайдите в мир, а затем верните значения обратно.",
            "Либо воспользуйтесь редактором мира (например, Amulet Editor) для удаления проблемного блока или сущности.",
        ],
        matched_lines=_collect_matching_lines(
            text,
            re.compile(r"Ticking entity|Ticking block entity|Entity Type:|Block entity being ticked", re.IGNORECASE),
        ),
        confidence="high",
    )


def _build_fatal_runtime_crash(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    """Handle real fatal crashes like 'Reported exception thrown!' / 'Preparing crash report'."""
    pos = match.start()
    window = text[pos : pos + 5000]
    caused = re.findall(r"Caused by:\s*([^\n\r]+)", window)
    exc_line = caused[-1].strip() if caused else match.group(0).strip()
    culprit_jar = _extract_culprit_jar_from_trace(text, pos)

    if culprit_jar:
        culprit = f"Мод `{culprit_jar}` (ошибка: `{exc_line[:110]}`)"
    else:
        culprit = f"Исключение: `{exc_line[:130]}`"

    return DetectedIssue(
        rule_id="fatal_runtime_crash",
        severity="critical",
        title="Критическое падение игры во время работы (Crash Report)",
        what_happened="Во время игры или загрузки возникло необработанное исключение, из-за которого Minecraft сохранил краш-репорт и остановился.",
        likely_culprit=culprit,
        steps_to_fix=[
            f"Проверьте мод `{culprit_jar}` — попробуйте обновить его или временно убрать для проверки." if culprit_jar else "Откройте вкладку «Фрагмент для ИИ» и нажмите «Объяснить через ИИ» для разбора стектрейса.",
            "Если краш произошёл при открытии интерфейса конкретного блока/предмета, обновите этот мод и его библиотеку (UI-либу).",
            "При наличии файла в папке `crash-reports/` откройте именно его — там может быть больше деталей.",
        ],
        matched_lines=_collect_matching_lines(
            window,
            re.compile(r"Reported exception|Unreported exception|Caused by:|at .+\.jar"),
        ),
        confidence="high" if culprit_jar else "medium",
    )


def _build_datapack_json_issue(match: re.Match, text: str, meta: LogMetadata) -> DetectedIssue:
    # Check if this is non-fatal (no FATAL/Crash) or fatal
    has_fatal = bool(re.search(r"/FATAL\]|Crash report saved|Failed to load datapacks", text))
    severity = "error" if has_fatal else "warning"

    # Extract broken file identifiers (e.g., defiled_lands_reborn:blocks/heal...)
    broken = []
    for m in re.finditer(r"Couldn't parse data file\s+([^\s]+)|Parsing error loading[^\n]*?:\s*([^\n\r]+)", text):
        item = (m.group(1) or m.group(2) or "").strip()
        if item and item not in broken:
            broken.append(item)
        if len(broken) >= 4:
            break

    culprit = f"Повреждённые/пустые файлы данных: {', '.join(f'`{b}`' for b in broken)}" if broken else "Повреждённый JSON/TOML-файл в конфиге, моде или датапаке."

    return DetectedIssue(
        rule_id="config_or_script_error",
        severity=severity,
        title="Ошибка чтения конфига, скрипта или файла данных мода" + (" (некритично)" if not has_fatal else ""),
        what_happened=(
            "Некоторые JSON/TOML-файлы данных или конфиги не удалось прочитать при загрузке ресурсов."
            + (" Игра продолжила работу, но часть рецептов/дропа может не работать." if not has_fatal else "")
        ),
        likely_culprit=culprit,
        steps_to_fix=[
            "Если ошибка в `config/*.toml` или `.json`, сделайте копию файла и удалите его — игра пересоздаст рабочий конфиг.",
            "Если это файл внутри мода (`modid:path`), проверьте, есть ли обновление этого мода.",
            "Если это ваш датапак или скрипт KubeJS / CraftTweaker — проверьте синтаксис JSON/JS.",
        ],
        matched_lines=_collect_matching_lines(
            text,
            re.compile(r"Couldn't parse data file|Parsing error loading|TomlParser|JsonSyntaxException|Failed to load datapacks", re.IGNORECASE),
        ),
        confidence="medium",
    )


def _render_conflict_matches(text: str, meta: LogMetadata) -> Optional[re.Match]:
    """Only trigger render_conflict when BOTH OptiFine and modern render mods are actually installed, or on real GL errors."""
    mod_names = {m.mod_id.lower() for m in meta.mods} | {j.lower() for j in meta.suspect_mods}
    has_optifine = any("optifine" in m or "optifabric" in m for m in mod_names)
    has_modern_render = any(
        any(r in m for r in ("sodium", "iris", "embeddium", "oculus", "rubidium"))
        for m in mod_names
    )
    if has_optifine and has_modern_render:
        return re.search(r"optifine|optifabric", text, re.IGNORECASE)
    return re.search(
        r"/(?:ERROR|FATAL)\][^\n\r]*(?:GL_INVALID_OPERATION|OpenGL Error|GLFW error)|OptiFine[^\n\r]*conflicts",
        text,
        re.IGNORECASE,
    )


# Ordered list of rules (most specific / critical first).
RULES: List[RuleDefinition] = [
    RuleDefinition(
        rule_id="oom_error",
        severity="critical",
        title="OutOfMemoryError",
        pattern=re.compile(r"java\.lang\.OutOfMemoryError(?::\s*[^\n\r]+)?"),
        build_issue=_build_oom_issue,
    ),
    RuleDefinition(
        rule_id="java_version_mismatch",
        severity="critical",
        title="UnsupportedClassVersionError",
        pattern=re.compile(r"UnsupportedClassVersionError"),
        build_issue=_build_java_version_issue,
    ),
    RuleDefinition(
        rule_id="duplicate_mod",
        severity="critical",
        title="Duplicate mod",
        pattern=re.compile(r"Duplicate mod|Found duplicate mods|Mod ID .* is loaded twice", re.IGNORECASE),
        build_issue=_build_duplicate_mod_issue,
    ),
    RuleDefinition(
        rule_id="missing_dependency",
        severity="critical",
        title="Missing dependency",
        pattern=re.compile(
            r"Missing or unsupported mandatory dependencies|Mod resolution failed|ModResolutionException|MissingLicenseException|Incompatible mods found!|ModLoadingException:\s*(?:[§\ufffd][0-9a-fk-or])*Mod\s+[^\n\r]*requires",
            re.IGNORECASE,
        ),
        build_issue=_build_missing_dependency_issue,
    ),
    RuleDefinition(
        rule_id="mixin_conflict",
        severity="critical",
        title="Mixin error",
        pattern=re.compile(
            r"MixinTransformerError|MixinApplyError|Mixin apply.*failed|InvalidInjectionException|Critical injection failure"
        ),
        build_issue=_build_mixin_issue,
    ),
    RuleDefinition(
        rule_id="ticking_entity",
        severity="critical",
        title="Ticking entity / block entity",
        pattern=re.compile(r"Ticking entity|Ticking block entity"),
        build_issue=_build_ticking_entity_issue,
    ),
    RuleDefinition(
        rule_id="fatal_runtime_crash",
        severity="critical",
        title="Fatal runtime crash",
        pattern=re.compile(r"Reported exception thrown!|Unreported exception thrown!|Preparing crash report with UUID"),
        build_issue=_build_fatal_runtime_crash,
    ),
    RuleDefinition(
        rule_id="config_or_script_error",
        severity="error",
        title="Config / script / datapack error",
        pattern=re.compile(
            r"Parsing error loading|TomlParser|CommentedConfig|Failed to load datapacks|Couldn't parse data file",
            re.IGNORECASE,
        ),
        build_issue=_build_datapack_json_issue,
    ),
]


def run_rules(text: str, meta: LogMetadata) -> List[DetectedIssue]:
    """Run all registered rules against log text and return detected issues."""
    issues: List[DetectedIssue] = []
    for rule in RULES:
        match = rule.pattern.search(text)
        if match:
            issues.append(rule.build_issue(match, text, meta))

    # Special context-aware check for render_conflict (prevents false positives on mod-loading probes)
    render_match = _render_conflict_matches(text, meta)
    if render_match:
        issues.append(_build_render_conflict_issue(render_match, text, meta))

    return issues

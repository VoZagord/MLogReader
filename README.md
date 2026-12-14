# MLogReader — анализатор логов и краш-репортов Minecraft Java Edition

**MLogReader** — это лёгкая офлайн-программа на Python (без сторонних библиотек) для быстрого разбора логов (`latest.log`, `debug.log`, `crash-report-*.txt`) Minecraft Java Edition (**Forge**, **NeoForge**, **Fabric**, **Quilt**) на понятном русском языке.

## Архитектура

Программа работает по гибридной двухэтапной схеме:
1. **Этап 1 (Офлайн-парсер, мгновенно и без интернета):**
   - Определяет версию Minecraft, загрузчик (Forge / NeoForge / Fabric / Quilt), версию Java, `-Xmx` (ОЗУ) и список модов.
   - Применяет набор правил для типовых проблем: `OutOfMemoryError`, отсутствующие или несовместимые зависимости, ошибки Mixin, конфликты рендер-модов (OptiFine + Sodium/Embeddium/Iris/Oculus), неподходящая версия Java, дубликаты модов, ошибки конфигов/скриптов/датапаков, `Ticking entity`.
   - Показывает короткий вывод: **«Что произошло»**, **«Вероятный виновник»**, **«Что сделать»**.
   - Честно предупреждает, если в логе не хватает данных (например, нужен `debug.log` или полный `crash-report`).
2. **Этап 2 (Умное вырезание контекста и ИИ-режим):**
   - Сжимает большие логи (даже на 50 000+ строк) до компактного фрагмента (~150–250 строк) вокруг ошибки с цепочкой `Caused by:` и списком модов.
   - Позволяет скопировать готовый фрагмент или промпт для любого ИИ, либо отправить его напрямую через LLM API (если указан ключ в `api_key.txt`).

## Структура проекта

- `mlogreader/models.py` — модели данных (`LogMetadata`, `DetectedIssue`, `ContextSnippet`, `AnalysisResult`).
- `mlogreader/metadata.py` — извлечение версий, загрузчика, ОЗУ, Java и списка модов.
- `mlogreader/rules.py` — расширяемый движок правил локального парсера.
- `mlogreader/parser.py` — главный анализатор и честные подсказки о неполноте данных.
- `mlogreader/snippet.py` — умное вырезание контекста (Этап 2) и формирование промпта.
- `mlogreader/ai_client.py` — опциональный клиент для Gemini API или OpenAI-совместимых API.
- `mlogreader/launcher_paths.py` — поиск `.minecraft`, Prism Launcher, Modrinth App, CurseForge, MultiMC, ATLauncher.
- `mlogreader/gui.py` — настольный интерфейс (Tkinter).
- `tests/` — юнит-тесты и образцы логов в `tests/samples/`.

## Как запустить

### 1. Запуск через готовый `.exe` (Windows)
Откройте `dist\MLogReader.exe` двойным кликом — откроется отдельное окно программы.

Рядом с программой лежит файл **`api_key.txt`** — если хотите пользоваться кнопкой **«Объяснить через ИИ»**, вставьте туда свой ключ после `GEMINI_API_KEY=` (или `LLM_API_KEY=`).

Собрать `dist\MLogReader.exe` самостоятельно можно скриптом:
```powershell
pip install pyinstaller
.\build_exe.ps1
```

### 2. Запуск из исходного кода (нужен Python 3.10+)
Настольная программа:
```bash
python run.py
```
Режим командной строки (CLI):
```bash
python -m mlogreader --file tests/samples/crash_oom.txt
```

## Как добавить новое правило в локальный парсер

1. Откройте файл `mlogreader/rules.py`.
2. Напишите функцию-конструктор `_build_my_issue(match, text, meta) -> DetectedIssue`.
3. Добавьте новый объект `RuleDefinition` в список `RULES`.
4. Добавьте тестовый лог в `tests/samples/` и проверку в `tests/test_parser.py`.

## Запуск тестов

```bash
python -m unittest discover -s tests -v
```

## Лицензия

Проект распространяется под лицензией **MIT** — подробности в файле [LICENSE](LICENSE).

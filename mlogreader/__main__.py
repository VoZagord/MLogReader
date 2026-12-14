"""Desktop GUI and CLI entry point for MLogReader."""

import argparse
import gzip
import sys
from pathlib import Path

from .ai_client import explain_with_ai
from .gui import run_gui
from .parser import analyze_log


def _print_cli_report(file_path: Path, use_ai: bool = False) -> int:
    if not file_path.is_file():
        print(f"Ошибка: файл не найден: {file_path}", file=sys.stderr)
        return 1

    if file_path.suffix.lower() == ".gz":
        with gzip.open(file_path, "rb") as gz_file:
            text = gz_file.read(15 * 1024 * 1024).decode("utf-8", errors="replace")
    else:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    result = analyze_log(text, filename=file_path.name)
    meta = result.metadata

    print("=== MLogReader: Результат анализа ===")
    print(f"Файл: {file_path.name} ({meta.log_type}, {meta.total_lines} строк)")
    print(
        f"Minecraft: {meta.minecraft_version or 'неизвестно'} | "
        f"Загрузчик: {meta.loader or 'неизвестно'} {meta.loader_version or ''}".strip()
    )
    if meta.max_ram_mb:
        print(f"ОЗУ (-Xmx): {meta.max_ram_mb} МБ")
    print()

    if result.missing_data_hints:
        for hint in result.missing_data_hints:
            print(f"[!] Внимание: {hint}")
        print()

    if not result.issues:
        print("Типовых ошибок локальным парсером не обнаружено.")
    else:
        for idx, issue in enumerate(result.issues, 1):
            print(f"[{idx}] {issue.title}")
            print(f"  Что произошло: {issue.what_happened}")
            print(f"  Вероятный виновник: {issue.likely_culprit}")
            print("  Что сделать:")
            for step in issue.steps_to_fix:
                print(f"    - {step}")
            print()

    print(f"Компактный фрагмент для ИИ: {result.snippet.line_count} строк (из {result.snippet.original_line_count}).")

    if use_ai:
        print("\nОтправка фрагмента в ИИ...")
        ai_resp = explain_with_ai(result.snippet.prompt)
        if ai_resp.ok:
            print("\n=== Объяснение ИИ ===")
            print(ai_resp.content)
        else:
            print(f"\n[ИИ недоступен] {ai_resp.error}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="MLogReader — анализатор логов Minecraft Java Edition")
    parser.add_argument("--file", "-f", type=Path, help="Путь к файлу лога или краш-репорта для CLI-анализа")
    parser.add_argument("--ai", action="store_true", help="Отправить вырезанный фрагмент в LLM API")

    args = parser.parse_args()
    if args.file:
        return _print_cli_report(args.file, use_ai=args.ai)

    run_gui()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

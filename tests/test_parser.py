"""Unit tests for MLogReader offline parser, metadata extraction, and snippet builder."""

import unittest
from pathlib import Path

from mlogreader.parser import analyze_log

SAMPLES_DIR = Path(__file__).parent / "samples"


class TestMLogReader(unittest.TestCase):
    def test_oom_crash_report(self) -> None:
        text = (SAMPLES_DIR / "crash_oom.txt").read_text(encoding="utf-8")
        res = analyze_log(text, filename="crash-2026-12-14-server.txt")

        self.assertEqual(res.metadata.log_type, "crash-report")
        self.assertEqual(res.metadata.minecraft_version, "1.20.1")
        self.assertEqual(res.metadata.loader, "Forge")
        self.assertEqual(res.metadata.max_ram_mb, 2048)
        self.assertTrue(any(i.rule_id == "oom_error" for i in res.issues))
        self.assertGreaterEqual(len(res.metadata.mods), 2)
        self.assertIn("КОНФИГУРАЦИЯ И СРЕДА ЗАПУСКА", res.human_summary)
        self.assertNotIn("ЧТО СДЕЛАТЬ", res.human_summary)

    def test_missing_dependency_fabric(self) -> None:
        text = (SAMPLES_DIR / "latest_missing_dep.log").read_text(encoding="utf-8")
        res = analyze_log(text, filename="latest.log")

        self.assertEqual(res.metadata.log_type, "latest.log")
        self.assertEqual(res.metadata.minecraft_version, "1.20.1")
        self.assertEqual(res.metadata.loader, "Fabric")
        self.assertEqual(res.metadata.loader_version, "0.15.11")

        # Note: Fabric "Incompatible mods found!" has "requires" - let's verify rule match
        # In latest_missing_dep.log, let's check if missing_dependency triggers
        issue_ids = [i.rule_id for i in res.issues]
        self.assertIn("missing_dependency", issue_ids)

    def test_mixin_conflict(self) -> None:
        text = (SAMPLES_DIR / "crash_mixin_conflict.txt").read_text(encoding="utf-8")
        res = analyze_log(text, filename="crash-mixin.txt")

        self.assertEqual(res.metadata.minecraft_version, "1.21.1")
        self.assertIn("mixin_conflict", [i.rule_id for i in res.issues])
        self.assertIn("examplemod", res.issues[0].likely_culprit)
        self.assertIn("ЦЕПОЧКА CAUSED BY", res.snippet.text)

    def test_render_conflict(self) -> None:
        text = (SAMPLES_DIR / "latest_render_conflict.log").read_text(encoding="utf-8")
        res = analyze_log(text, filename="latest.log")

        self.assertEqual(res.metadata.minecraft_version, "1.20.1")
        self.assertEqual(res.metadata.loader, "NeoForge")
        self.assertIn("render_conflict", [i.rule_id for i in res.issues])

    def test_large_log_snippet_compaction(self) -> None:
        noise = ["[12:00:00] [main/DEBUG]: Loading resourcepack item " + str(i) for i in range(5000)]
        noise.append("[12:01:00] [main/FATAL]: java.lang.OutOfMemoryError: Java heap space")
        noise.extend(["\tat net.minecraft.Dummy.method(Dummy.java:10)" for _ in range(50)])
        text = "\n".join(noise)

        res = analyze_log(text, filename="debug.log")
        self.assertEqual(res.snippet.original_line_count, 5051)
        self.assertLessEqual(res.snippet.line_count, 260)
        self.assertIn("OutOfMemoryError", res.snippet.text)

    def test_short_incomplete_log_hint(self) -> None:
        res = analyze_log("Game crashed with exit code 1", filename="latest.log")
        self.assertTrue(res.is_truncated_or_incomplete)
        self.assertTrue(len(res.missing_data_hints) >= 1)


if __name__ == "__main__":
    unittest.main()

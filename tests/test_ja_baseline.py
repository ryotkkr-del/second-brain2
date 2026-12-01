import json
import unittest
from pathlib import Path

from snnasr.ja_baseline import characters
from snnasr.metrics import distance


class JapaneseScoringTests(unittest.TestCase):
    def test_archived_model_comparison_has_identical_references_and_reproducible_cer(self):
        directory = Path(__file__).resolve().parents[1] / "results"
        references = []
        for name in ("vosk-ja-pilot", "zipformer-ja-pilot"):
            report = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
            rows = report["utterances"]
            self.assertEqual(len({row["id"] for row in rows}), 8)
            self.assertEqual(len(rows), 8)
            references.append({row["id"]: row["reference"] for row in rows})
            for row in rows:
                reference = characters(row["reference"])
                self.assertEqual(len(reference), row["chars"])
                self.assertEqual(distance(reference, characters(row["prediction"])), row["edits"])
            total = sum(row["chars"] for row in rows)
            self.assertEqual(total, 366)
            self.assertAlmostEqual(sum(row["edits"] for row in rows) / total, report["cer"])
        self.assertEqual(*references)

    def test_normalized_japanese_retains_script_and_reading_distinctions(self):
        self.assertEqual(characters("「ＡＩ の ｺｰﾋｰ。」"), "aiのコーヒー")
        self.assertEqual(distance(characters("今日"), characters("きょう")), 3)
        self.assertEqual(distance(characters("学校"), characters("")), 2)

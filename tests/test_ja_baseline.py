import unittest

from snnasr.ja_baseline import characters
from snnasr.metrics import distance


class JapaneseScoringTests(unittest.TestCase):
    def test_normalized_japanese_retains_script_and_reading_distinctions(self):
        self.assertEqual(characters("「ＡＩ の ｺｰﾋｰ。」"), "aiのコーヒー")
        self.assertEqual(distance(characters("今日"), characters("きょう")), 3)
        self.assertEqual(distance(characters("学校"), characters("")), 2)

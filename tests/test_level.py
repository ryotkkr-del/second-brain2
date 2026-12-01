import unittest

import numpy as np

from snnasr.ja_baseline import LevelControl
from snnasr.level_experiment import make_inputs


class LevelTests(unittest.TestCase):
    def test_gain_uses_completed_blocks_only(self):
        quiet = np.full(320, .001, np.float32)
        a, b = LevelControl(), LevelControl()
        np.testing.assert_array_equal(a.apply(quiet), quiet)
        b.apply(quiet)
        loud_end = quiet.copy()
        loud_end[160:] = .9
        adjusted = a.apply(quiet)
        changed = b.apply(loud_end)
        np.testing.assert_array_equal(adjusted[:160], changed[:160])
        self.assertGreater(adjusted.min(), quiet.max())
        self.assertLessEqual(adjusted.max(), .001 * 10 ** (24 / 20) + 1e-7)
        self.assertLessEqual(changed.max(), 1.)
        self.assertFalse(b.apply(np.zeros(320, np.float32)).any())

    def test_noise_is_paired_reproducible_and_preserves_snr(self):
        wave = np.sin(np.arange(16000) * .09).astype(np.float32)
        clean, noisy = make_inputs(wave, "one")
        np.testing.assert_array_equal(noisy, make_inputs(wave, "one")[1])
        self.assertFalse(np.array_equal(noisy, make_inputs(wave, "two")[1]))
        snr = 10 * np.log10(np.mean(clean ** 2) / np.mean((noisy - clean) ** 2))
        self.assertAlmostEqual(float(snr), 10., places=4)
        self.assertLessEqual(np.abs(noisy).max(), 1.)

import unittest

import numpy as np
import torch

from snnasr.streaming import Session, make_model


class AcousticTests(unittest.TestCase):
    def test_chunk_equivalence_for_both_cells(self):
        wave = np.random.default_rng(83).normal(0, .04, 4037).astype(np.float32)
        for architecture in ("mel-adlif", "mel-gru"):
            with self.subTest(architecture=architecture):
                torch.manual_seed(4)
                model = make_model(architecture, 12).eval()
                reference = Session(model).push(wave, final=True)
                session = Session(model)
                cuts = (0, 4, 399, 400, 965, 2401, len(wave))
                parts = [session.push(wave[a:b], final=b == len(wave))
                         for a, b in zip(cuts, cuts[1:])]
                torch.testing.assert_close(reference, torch.cat(parts), atol=2e-5, rtol=2e-5)
                self.assertEqual(session.frames_processed, len(reference))

    def test_causal_conv_and_mel_depend_only_on_available_audio(self):
        torch.manual_seed(5)
        model = make_model("mel-gru", 12).eval()
        samples = np.arange(5000, dtype=np.float32) / 16000
        a = np.sin(samples * (2 * np.pi * 440)).astype(np.float32)
        b = a.copy()
        b[1900:] *= -1
        earlier = Session(model).push(a[:1900])
        torch.testing.assert_close(earlier, Session(model).push(b)[:len(earlier)])

    def test_parameter_budgets_close(self):
        lif = make_model("mel-adlif", 128)
        gru = make_model("mel-gru", 64)
        parameters = [sum(p.numel() for p in model.parameters()) for model in (lif, gru)]
        self.assertLess(abs(parameters[0] - parameters[1]) / min(parameters), .06)

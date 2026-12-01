import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
import torch

from snnasr.assets import drop_inactive_buffers, patch_sources
from snnasr.audio import read_audio
from snnasr.core import ctc_text
from snnasr.metrics import error_counts


class PhaseOneTests(unittest.TestCase):
    def test_ctc_merges_before_removing_blank(self):
        tokens = ["<blank>", "<unk>", "▁HE", "L", "O", "<sos/eos>"]
        self.assertEqual(ctc_text([0, 2, 2, 3, 0, 3, 4, 5], tokens), "HELLO")
        self.assertEqual(ctc_text([0, 0], tokens), "")

    def test_english_errors_are_edit_counts(self):
        self.assertEqual(error_counts("Hello, world!", "hello WORD"), (1, 2, 1, 10))
        self.assertEqual(error_counts("I CAN'T", "i cant"), (1, 2, 1, 6))
        self.assertEqual(error_counts("", "A"), (1, 0, 1, 0))

    def test_zero_only_checkpoint_buffers(self):
        name = "encoder.encoders.0.self_attn.q_sn.running_stats"
        self.assertEqual(drop_inactive_buffers({name: torch.zeros(3)}), {})
        with self.assertRaisesRegex(ValueError, "nonzero"):
            drop_inactive_buffers({name: torch.ones(3)})
        self.assertIn("encoder.unexpected", drop_inactive_buffers({"encoder.unexpected": torch.zeros(1)}))

    def test_known_upstream_source_fixes(self):
        texts = {
            "Q_transformer_encoder.py": "from somewhere import Q_PositionwiseFeedForward, Q_GLU\n",
            "Spike_driven_modules/Q_attention.py": (
                "class Q_MultiHeadedAttention_HierDecay_woSoftMax(Q_MultiHeadedAttention):\n"
                "    pass\n"
                "class Q_MultiHeadedAttention(object):\n"
                "    pass\n"
            ),
            "Spike_driven_modules/Q_positionwise_feed_forward.py": "from somewhere import MultiSpike,\n",
        }
        fixed = patch_sources(texts)
        self.assertNotIn("Q_GLU", fixed["Q_transformer_encoder.py"])
        exec(fixed["Spike_driven_modules/Q_attention.py"], {})
        compile(fixed["Spike_driven_modules/Q_positionwise_feed_forward.py"], "<upstream>", "exec")

    def test_wav_resampling_and_downmix(self):
        with tempfile.TemporaryDirectory() as location:
            file = Path(location) / "stereo.wav"
            with wave.open(str(file), "wb") as writer:
                writer.setparams((2, 2, 8000, 0, "NONE", "not compressed"))
                writer.writeframes(np.tile([4096, -4096], (8000, 1)).astype("<i2").tobytes())
            audio = read_audio(file)
            self.assertEqual(audio.shape, (16000,))
            self.assertEqual(np.max(np.abs(audio)), 0)


if __name__ == "__main__":
    unittest.main()

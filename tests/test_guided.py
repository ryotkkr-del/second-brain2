import unittest

import torch

from snnasr.guided import IGNORE, balanced_guide_weights, delay_targets, frame_targets, peak_targets
from snnasr.streaming import AdLIF, TOKENS


class GuidedTrainingTests(unittest.TestCase):
    def test_balanced_weights_reduce_dominance_without_amplifying_unseen_symbols(self):
        targets = [torch.tensor([0] * 16 + [1] * 4 + [2, IGNORE])]
        weights = balanced_guide_weights(targets)
        torch.testing.assert_close(weights[:3] / weights[2], torch.tensor([.25, .5, 1.]))
        self.assertEqual(weights[3].item(), 0.)

    def test_delay_moves_supervision_later_without_inventing_labels(self):
        targets = torch.tensor([0, 1, IGNORE, 2, 0])
        self.assertEqual(delay_targets(targets, 2).tolist(), [IGNORE, IGNORE, 0, 1, IGNORE])
        self.assertEqual(delay_targets(targets, 8).tolist(), [IGNORE] * 5)
        torch.testing.assert_close(delay_targets(targets, 0), targets)

    def test_reference_agreement_and_teacher_mismatch(self):
        target = frame_targets([" CAT", " DOG"], [.04, .28], "CAT FOG", 30)
        active = [TOKENS[i] for i in target.tolist() if i not in (0, IGNORE)]
        self.assertIn("C", active)
        self.assertIn("G", active)
        self.assertNotIn("D", active)
        self.assertIn(IGNORE, target.tolist())
        self.assertEqual(target.shape, (30,))

    def test_repeated_characters_have_space_for_ctc_blank(self):
        target = frame_targets([" HE", "L", "L", "O"], [.0, .12, .20, .28], "HELLO", 22)
        positions = torch.where(target == TOKENS.index("L"))[0]
        self.assertGreater(len(positions), 2)
        self.assertTrue((target[positions[0]:positions[-1]] == 0).any())

    def test_rejects_invalid_teacher_time_sequences(self):
        for times in ([0.], [.2, .1], [0., float("nan")]):
            with self.assertRaises(ValueError):
                frame_targets(["A", "B"], times, "AB", 20)

    def test_blank_calibration_does_not_modify_original_logits(self):
        model = AdLIF(hidden=8)
        logits = torch.tensor([[2., 1.8, -4.], [3., 0., -4.]])
        self.assertEqual(model.decode_ids(logits).tolist(), [0, 0])
        model.blank_penalty = .4
        self.assertEqual(model.decode_ids(logits).tolist(), [1, 0])
        self.assertEqual(model.decode_ids(logits, 0.).tolist(), [0, 0])

    def test_peak_targets_keep_one_emission_and_ignore_regions(self):
        targets = torch.tensor([0, 1, 1, 1, 0, 1, 1, IGNORE, 2, 2, 2])
        self.assertEqual(peak_targets(targets).tolist(),
                         [0, 0, 1, 0, 0, 0, 1, IGNORE, 0, 2, 0])
        torch.testing.assert_close(targets, torch.tensor([0, 1, 1, 1, 0, 1, 1, IGNORE, 2, 2, 2]))

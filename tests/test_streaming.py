import unittest

import numpy as np
import torch

from snnasr.streaming import AdLIF, Decoder, Endpoint, FrameStream, Session


class StreamingTests(unittest.TestCase):
    def test_frontend_processes_each_frame_once(self):
        wave = torch.randn(3217, generator=torch.Generator().manual_seed(6))
        full = FrameStream().push(wave, final=True)
        chunks = FrameStream()
        pieces = [chunks.push(piece) for piece in wave.split([1, 140, 370, 2300, 406])]
        pieces.append(chunks.push(wave[:0], final=True))
        torch.testing.assert_close(full, torch.cat(pieces))
        self.assertEqual(full.shape[0], 10)
        self.assertLess(chunks.tail.numel(), 400)

    def test_recurrent_states_match_with_unequal_chunks(self):
        torch.manual_seed(0)
        model = AdLIF(hidden=12).eval()
        features = torch.randn(1, 17, 201)
        whole, end = model(features)
        first, state = model(features[:, :6])
        second, split_end = model(features[:, 6:], state)
        torch.testing.assert_close(whole, torch.cat((first, second), dim=1))
        for a, b in zip(end, split_end):
            torch.testing.assert_close(a, b)

    def test_future_audio_cannot_change_existing_prefix(self):
        torch.manual_seed(4)
        model = AdLIF(hidden=16).eval()
        wave = np.random.default_rng(6).standard_normal(1300).astype("float32")
        first, second = Session(model), Session(model)
        a = first.push(wave[:700])
        second.push(wave[:700])
        b = second.push(wave[700:])
        torch.testing.assert_close(a, torch.cat((a, b))[:len(a)])
        whole = Session(model).push(wave)
        torch.testing.assert_close(a, whole[:len(a)])
        self.assertEqual(first.frames_processed, 1)
        self.assertEqual(second.frames_processed, len(whole))

    def test_ctc_repeats_across_boundaries(self):
        decoder = Decoder()
        self.assertEqual(decoder.push([1]), "A")
        self.assertEqual(decoder.push([1, 0]), "A")
        self.assertEqual(decoder.push([1]), "AA")

    def test_endpoint_is_once_and_resets(self):
        endpoint = Endpoint(quiet_blocks=2)
        quiet = np.zeros(320, np.float32)
        voice = np.ones(320, np.float32) * .1
        self.assertEqual(endpoint.observe(quiet), (False, False))
        self.assertEqual(endpoint.observe(voice), (True, False))
        self.assertEqual(endpoint.observe(quiet), (True, False))
        self.assertEqual(endpoint.observe(quiet), (True, True))
        self.assertEqual(endpoint.observe(quiet), (False, False))
        self.assertEqual(endpoint.observe(voice), (True, False))

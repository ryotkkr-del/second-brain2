"""A causal log-mel front end shared by GRU and AdLIF students."""

import math

import torch
from torch import nn
from torch.nn import functional as F

from .audio import RATE
from .streaming import AdLIF, FrameStream, TOKENS, WINDOW, decode_ids


WIDTH = 64


class MelFrames(FrameStream):
    bins = WIDTH

    def __init__(self):
        super().__init__()
        edges_mel = torch.linspace(2595 * math.log10(1 + 60 / 700),
                                   2595 * math.log10(1 + 7600 / 700), WIDTH + 2)
        edges = 700 * (10 ** (edges_mel / 2595) - 1)
        frequency = torch.fft.rfftfreq(WINDOW, 1 / RATE)[:, None]
        left = (frequency - edges[:-2]) / (edges[1:-1] - edges[:-2])
        right = (edges[2:] - frequency) / (edges[2:] - edges[1:-1])
        self.filters = torch.minimum(left, right).clamp_min(0)
        self.filters /= self.filters.sum(0).clamp_min(1e-6)

    def transform(self, windows):
        power = torch.fft.rfft(windows).abs().square()
        return (power @ self.filters).clamp_min(1e-5).log10() * .5


class CausalBlock(nn.Module):
    def __init__(self, dilation):
        super().__init__()
        self.conv = nn.Conv1d(WIDTH, WIDTH, 5, dilation=dilation)
        self.norm = nn.LayerNorm(WIDTH)
        self.history = 4 * dilation

    def forward(self, current, history):
        inputs = current.transpose(1, 2)
        padded = (F.pad(inputs, (self.history, 0)) if history is None
                  else torch.cat((history, inputs), dim=-1))
        features = self.conv(padded).transpose(1, 2)
        return self.norm(current + F.silu(features)), padded[..., -self.history:].clone()


class AcousticStudent(nn.Module):
    def __init__(self, cell, hidden):
        super().__init__()
        self.hidden = hidden
        self.blank_penalty = 0.
        self.blocks = nn.ModuleList(CausalBlock(dilation) for dilation in (1, 3, 9))
        self.spiking = cell == "mel-adlif"
        if self.spiking:
            self.cell = AdLIF(hidden, input_size=WIDTH, trace_decay=.55)
        else:
            self.cell = nn.GRU(WIDTH, hidden, batch_first=True)
            self.output = nn.Linear(hidden, len(TOKENS))

    @staticmethod
    def make_frontend():
        return MelFrames()

    def decode_ids(self, logits, penalty=None):
        return decode_ids(logits, self.blank_penalty if penalty is None else penalty)

    def forward(self, features, state=None):
        if not features.shape[1]:
            return features.new_empty(features.shape[0], 0, len(TOKENS)), state
        histories, memory = state if state is not None else ((None,) * len(self.blocks), None)
        tails = []
        for block, history in zip(self.blocks, histories):
            features, tail = block(features, history)
            tails.append(tail)
        readings, memory = self.cell(features, memory)
        logits = readings if self.spiking else self.output(readings)
        return logits, (tuple(tails), memory)

"""Causal feature extraction, recurrent spiking encoder and incremental CTC."""

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from .audio import RATE


WINDOW = 400
HOP = 320
BINS = WINDOW // 2 + 1
TOKENS = "_ABCDEFGHIJKLMNOPQRSTUVWXYZ '"


class FrameStream:
    def __init__(self):
        self.tail = torch.empty(0)
        self.window = torch.hann_window(WINDOW)
        self.count = 0
        self.closed = False

    def push(self, samples, final=False):
        if self.closed:
            raise ValueError("The feature stream has been finalized")
        data = torch.cat((self.tail, samples))
        n_complete = max(0, (data.numel() - WINDOW) // HOP + 1)
        tail = data[n_complete * HOP:]
        has_frame = self.count + n_complete > 0
        consumed_overlap = WINDOW - HOP if has_frame else 0
        pad = final and tail.numel() > consumed_overlap
        self.count += n_complete + int(pad)
        self.tail = torch.empty(0) if final else tail.clone()
        self.closed = final
        if pad:
            data = F.pad(data, (0, WINDOW - tail.numel()))
        if data.numel() < WINDOW:
            return data.new_empty((0, BINS))
        windows = data.unfold(0, WINDOW, HOP) * self.window
        magnitude = torch.fft.rfft(windows).abs()
        # Each frame is standardized using only samples already available.
        values = magnitude.log1p()
        return (values - values.mean(-1, keepdim=True)) / values.std(
            -1, keepdim=True, unbiased=False).clamp_min(.15)


class AdLIF(nn.Module):
    def __init__(self, hidden=96):
        super().__init__()
        self.hidden = hidden
        self.blank_penalty = 0.
        self.input = nn.Linear(BINS, hidden)
        self.recurrent = nn.Linear(hidden, hidden, bias=False)
        self.output = nn.Linear(hidden, len(TOKENS))

    def forward(self, features, state=None):
        batch, frames, _ = features.shape
        if state is None:
            state = tuple(features.new_zeros(batch, self.hidden) for _ in range(4))
        voltage, adaptation, prior_spike, trace = state
        if not frames:
            return features.new_empty(batch, 0, len(TOKENS)), state
        currents = self.input(features).unbind(1)
        traces = []
        for current in currents:
            voltage = .85 * voltage + current + self.recurrent(prior_spike) - adaptation - prior_spike
            threshold = voltage - 1.
            spike = (threshold >= 0).to(voltage.dtype)
            if self.training:
                surrogate = threshold.clamp(-1., 1.)
                spike = spike + (surrogate - surrogate.detach())
            adaptation = .96 * adaptation + .03 * spike
            trace = .8 * trace + .2 * spike
            traces.append(trace)
            prior_spike = spike
        return self.output(torch.stack(traces, dim=1)), (voltage, adaptation, prior_spike, trace)

    def decode_ids(self, logits, penalty=None):
        penalty = self.blank_penalty if penalty is None else penalty
        if penalty:
            logits = logits.clone()
            logits[..., 0] -= penalty
        return logits.argmax(-1)

class Decoder:
    def __init__(self):
        self.last = 0
        self.tokens = []

    def push(self, ids):
        for token in ids:
            if token != self.last and token != 0:
                self.tokens.append(TOKENS[token])
            self.last = token
        return self.text

    @property
    def text(self):
        return "".join(self.tokens).strip()


class Session:
    def __init__(self, model):
        self.model = model
        self.frontend = FrameStream()
        self.decoder = Decoder()
        self.state = None

    @property
    def frames_processed(self):
        return self.frontend.count

    @torch.inference_mode()
    def push(self, samples, final=False):
        if samples.ndim != 1 or samples.dtype != np.float32 or not np.isfinite(samples).all():
            raise ValueError("Audio blocks must be finite mono float32 at 16 kHz")
        features = self.frontend.push(torch.from_numpy(np.ascontiguousarray(samples)), final=final)
        logits, self.state = self.model(features[None], self.state)
        self.decoder.push(self.model.decode_ids(logits[0]).tolist())
        return logits[0]


class Endpoint:
    def __init__(self, threshold=.01, quiet_blocks=25, max_blocks=1500):
        self.threshold = threshold
        self.quiet_blocks = quiet_blocks
        self.max_blocks = max_blocks
        self.blocks = 0
        self.quiet = 0

    def observe(self, samples):
        # Called on fixed 20 ms blocks from the microphone.
        speech = float(np.sqrt(np.mean(samples ** 2))) >= self.threshold
        if not (speech or self.blocks):
            return False, False
        self.blocks += 1
        self.quiet = 0 if speech else self.quiet + 1
        final = self.quiet >= self.quiet_blocks or self.blocks >= self.max_blocks
        if final:
            self.blocks = self.quiet = 0
        return True, final


def load_model(path):
    data = torch.load(path, map_location="cpu", weights_only=True)
    if data["version"] != 1 or data["tokens"] != TOKENS or data["sample_rate"] != RATE:
        raise ValueError("Unsupported streaming checkpoint")
    model = AdLIF(data["hidden"])
    model.load_state_dict(data["weights"], strict=True)
    model.blank_penalty = float(data.get("blank_penalty", 0.))
    return model.eval(), data

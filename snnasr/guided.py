"""Reference-checked time supervision for the causal CTC student."""

import math
from difflib import SequenceMatcher

import torch

from .audio import RATE
from .metrics import error_counts, words
from .streaming import Decoder, HOP, TOKENS, WINDOW


IGNORE = -100
PENALTIES = (-.8, -.4, 0., .4, .8, 1.2, 1.6)


def frame_targets(tokens, timestamps, reference, n_frames):
    if (n_frames < 1 or len(tokens) != len(timestamps)
            or any(not math.isfinite(t) or t < 0 for t in timestamps)
            or any(a > b for a, b in zip(timestamps, timestamps[1:]))):
        raise ValueError("Invalid teacher timestamps or student frame count")
    targets = torch.full((n_frames,), IGNORE, dtype=torch.long)
    if not tokens:
        return targets
    pieces = ["".join(c for c in token.upper().replace("▁", " ") if c in TOKENS[1:])
              for token in tokens]
    teacher = "".join(pieces)
    matches = SequenceMatcher(None, teacher, reference, autojunk=False).get_matching_blocks()
    matched = {i for block in matches for i in range(block.a, block.a + block.size)}

    def frame_at(time):
        return min(n_frames, max(0, math.ceil((time * RATE - WINDOW / 2) / HOP)))

    targets[:frame_at(timestamps[0])] = 0
    offset, previous = 0, None
    duration = (n_frames * HOP + WINDOW - HOP) / RATE
    for i, piece in enumerate(pieces):
        start = timestamps[i]
        next_time = timestamps[i + 1] if i + 1 < len(timestamps) else duration
        end = min(next_time, start + .45)
        for j, char in enumerate(piece):
            if offset + j not in matched:
                previous = None
                continue
            left = frame_at(start + (end - start) * j / len(piece))
            right = frame_at(start + (end - start) * (j + 1) / len(piece))
            if left < right:
                targets[left:right] = TOKENS.index(char)
                if previous == char:
                    targets[left] = 0
            previous = char
        offset += len(piece)
        targets[frame_at(end):frame_at(next_time)] = 0
    return targets


def peak_targets(targets):
    labels, lengths = targets.unique_consecutive(return_counts=True)
    result = targets.clamp_max(0)
    offset = 0
    for label, length in zip(labels.tolist(), lengths.tolist()):
        if label > 0:
            result[offset + length // 2] = label
        offset += length
    return result


def balanced_guide_weights(guides):
    targets = torch.cat(guides)
    counts = torch.bincount(targets[targets != IGNORE], minlength=len(TOKENS))
    return counts.clamp_min(1).float().rsqrt() * (counts > 0)


def delay_targets(targets, frames):
    if frames == 0:
        return targets
    delayed = torch.full_like(targets, IGNORE)
    if frames < targets.numel():
        delayed[frames:] = targets[:-frames]
    return delayed


def prepare_guides(items, waves, assets, threads):
    from .baselines import Baseline

    teacher = Baseline(assets, "zipformer", threads).recognizer
    targets = []
    for (row, wave), (training_row, features, _) in zip(waves, items, strict=True):
        if row["id"] != training_row["id"]:
            raise ValueError("Training data and teacher input order differ")
        stream = teacher.create_stream()
        stream.accept_waveform(RATE, wave)
        teacher.decode_stream(stream)
        result = stream.result
        targets.append(frame_targets(result.tokens, result.timestamps,
                                     " ".join(words(row["text"])), len(features)))
    return targets


@torch.inference_mode()
def select_penalty(model, validation, penalties=PENALTIES):
    model.eval()
    totals = {value: [0, 0, 0, 0] for value in penalties}
    for row, wave in validation:
        features = model.make_frontend().push(torch.from_numpy(wave), final=True)
        logits, _ = model(features[None, ...])
        for value in penalties:
            text = Decoder().push(model.decode_ids(logits[0], value).tolist())
            counts = error_counts(row["text"], text)
            totals[value] = [a + b for a, b in zip(totals[value], counts)]
    model.train()
    scores = [{"blank_penalty": p, "wer": c[0] / c[1], "cer": c[2] / c[3]}
              for p, c in totals.items()]
    return min(scores, key=lambda x: (x["cer"], x["wer"], abs(x["blank_penalty"]))), scores

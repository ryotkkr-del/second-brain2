"""Run paired Vosk input-level checks on a fixed Japanese manifest."""

import argparse
import hashlib
from pathlib import Path

import numpy as np

from .benchmark import read_manifest, write_json
from .ja_baseline import characters, vosk_decode
from .metrics import distance


def make_inputs(wave, uid):
    seed = int.from_bytes(hashlib.sha256(uid.encode()).digest()[:8], "little")
    noise = np.random.default_rng(seed).standard_normal(len(wave)).astype(np.float32)
    noise *= np.sqrt(np.mean(wave ** 2) / (10 * np.mean(noise ** 2)))
    mixture = wave + noise
    headroom = max(1., float(np.max(np.abs(wave))), float(np.max(np.abs(mixture))))
    return wave / headroom, mixture / headroom


def main():
    from vosk import Model

    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("manifest", "model", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--exclude-id", action="append", default=[])
    parser.add_argument("--gain-db", type=int, choices=(0, -36), required=True)
    parser.add_argument("--noise", choices=("none", "white"), required=True)
    args = parser.parse_args()
    model = Model(str(args.model))
    rows = []
    for item, wave in read_manifest(args.manifest, args.manifest.parent):
        uid = item["id"]
        if uid in args.exclude_id:
            continue
        reference = characters(item["text"])
        if not reference:
            raise ValueError(f"Empty reference for {uid}")
        clean, noisy = make_inputs(wave, uid)
        signal = (clean if args.noise == "none" else noisy) * 10 ** (args.gain_db / 20)
        row = dict(id=uid, reference=item["text"], chars=len(reference))
        for enabled, key in ((False, "raw"), (True, "controlled")):
            text, _, partial = vosk_decode(model, signal, level_control=enabled)
            row[key] = dict(text=text, edits=distance(reference, characters(text)), partial=partial)
        rows.append(row)
        print(f"{len(rows)}: {uid}", flush=True)
    total = sum(r["chars"] for r in rows)
    if not total:
        raise ValueError("No scored characters")
    cer = {key: sum(r[key]["edits"] for r in rows) / total for key in ("raw", "controlled")}
    write_json(args.output, dict(model=args.model.name, gain_db=args.gain_db, noise=args.noise,
                                exclude_id=args.exclude_id, chars=total, cer=cer, utterances=rows))


if __name__ == "__main__":
    main()

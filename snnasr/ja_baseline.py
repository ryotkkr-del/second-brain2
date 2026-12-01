"""Replay Japanese WAVs in 20 ms chunks and score corpus CER."""

import argparse
import json
import time
import unicodedata
from pathlib import Path

import numpy as np

from .audio import RATE
from .benchmark import read_manifest, write_json
from .metrics import distance


def characters(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold()
                   if not c.isspace() and not unicodedata.category(c).startswith("P"))


def main():
    from vosk import KaldiRecognizer, Model

    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("model", "manifest", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    waves = read_manifest(args.manifest, args.manifest.parent)
    model = Model(str(args.model))
    rows = []
    for row, wave in waves:
        reference = characters(row["text"])
        if not reference:
            raise ValueError(f"Empty scoring reference: {row['id']}")
        pcm = np.clip(np.rint(wave * 32768), -32768, 32767).astype("<i2")
        start = time.perf_counter()
        recognizer = KaldiRecognizer(model, RATE)
        segments = []
        partial_seen = False
        for offset in range(0, len(pcm), RATE // 50):
            chunk = pcm[offset:offset + RATE // 50].tobytes()
            if recognizer.AcceptWaveform(chunk):
                segments.append(json.loads(recognizer.Result())["text"])
            else:
                partial = json.loads(recognizer.PartialResult())["partial"]
                partial_seen |= bool(partial.strip())
        segments.append(json.loads(recognizer.FinalResult())["text"])
        elapsed = time.perf_counter() - start
        prediction = " ".join(s for s in segments if s)
        rows.append(dict(id=row["id"], reference=row["text"], prediction=prediction,
                         edits=distance(reference, characters(prediction)), chars=len(reference),
                         partial_seen=partial_seen, seconds=len(pcm) / RATE, compute_seconds=elapsed))
    report = dict(model=args.model.name, chunk_ms=20, utterances=rows,
                  cer=sum(r["edits"] for r in rows) / sum(r["chars"] for r in rows),
                  rtf=sum(r["compute_seconds"] for r in rows) / sum(r["seconds"] for r in rows))
    write_json(args.output, report)
    print(f"CER {report['cer']:.2%}, RTF {report['rtf']:.3f}, {len(rows)} utterances")


if __name__ == "__main__":
    main()

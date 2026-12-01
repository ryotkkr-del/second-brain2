"""Compare Japanese recognizers using the same WAV manifest and corpus CER."""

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


def vosk_decode(model, wave):
    from vosk import KaldiRecognizer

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
    return prediction, elapsed, partial_seen


def load_decoder(backend, directory):
    if backend == "vosk":
        from vosk import Model
        model = Model(str(directory))
        return lambda wave: vosk_decode(model, wave)

    from sherpa_onnx import OfflineRecognizer
    model = OfflineRecognizer.from_transducer(
        tokens=str(directory / "tokens.txt"),
        encoder=str(directory / "encoder-epoch-99-avg-1.int8.onnx"),
        decoder=str(directory / "decoder-epoch-99-avg-1.onnx"),
        joiner=str(directory / "joiner-epoch-99-avg-1.int8.onnx"),
        provider="cpu", num_threads=1, decoding_method="greedy_search")

    def decode(wave):
        start = time.perf_counter()
        stream = model.create_stream()
        stream.accept_waveform(RATE, wave)
        model.decode_stream(stream)
        return stream.result.text, time.perf_counter() - start, None

    return decode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("vosk", "zipformer"), default="vosk")
    for key in ("model", "manifest", "output"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    waves = read_manifest(args.manifest, args.manifest.parent)
    decode = load_decoder(args.backend, args.model)
    rows = []
    for row, wave in waves:
        reference = characters(row["text"])
        if not reference:
            raise ValueError(f"Empty scoring reference: {row['id']}")
        prediction, elapsed, partial_seen = decode(wave)
        rows.append(dict(id=row["id"], reference=row["text"], prediction=prediction,
                         edits=distance(reference, characters(prediction)), chars=len(reference),
                         partial_seen=partial_seen, seconds=len(wave) / RATE, compute_seconds=elapsed))
    report = dict(model=args.model.name, backend=args.backend,
                  chunk_ms=20 if args.backend == "vosk" else None, utterances=rows,
                  cer=sum(r["edits"] for r in rows) / sum(r["chars"] for r in rows),
                  rtf=sum(r["compute_seconds"] for r in rows) / sum(r["seconds"] for r in rows))
    write_json(args.output, report)
    print(f"CER {report['cer']:.2%}, RTF {report['rtf']:.3f}, {len(rows)} utterances")


if __name__ == "__main__":
    main()

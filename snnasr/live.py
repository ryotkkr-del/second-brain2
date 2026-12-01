"""Train the causal model, replay audio and run a microphone session."""

import argparse
import json
import math
import queue
import statistics
import threading
import time
from pathlib import Path

import numpy as np
import psutil
import torch
from torch import nn
from torch.nn.utils.rnn import pad_sequence

from .audio import RATE, read_audio
from .benchmark import read_manifest, write_json
from .metrics import error_counts, words
from .streaming import AdLIF, Endpoint, FrameStream, HOP, Session, TOKENS, load_model


def training_examples(manifest):
    items = []
    for row, wave in read_manifest(manifest, manifest.parent):
        reference = " ".join(words(row["text"]))
        labels = torch.tensor([TOKENS.index(character) for character in reference])
        values = FrameStream().push(torch.from_numpy(wave), final=True)
        extra = sum(a == b for a, b in zip(reference, reference[1:]))
        if not labels.numel() or len(values) < len(labels) + extra:
            raise ValueError(f"Insufficient CTC frames or missing labels: {row['id']}")
        items.append((row, values, labels))
    return items


def train(args):
    torch.manual_seed(args.seed)
    items = training_examples(args.manifest)
    args.out.mkdir(parents=True)
    model = AdLIF(args.hidden)
    criterion = nn.CTCLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    losses = []
    start = time.perf_counter()
    for epoch in range(args.epochs):
        order = torch.randperm(len(items)).tolist()
        running = []
        for position in range(0, len(order), args.batch):
            batch = [items[i][1:] for i in order[position:position + args.batch]]
            features, labels = zip(*batch)
            optimizer.zero_grad(set_to_none=True)
            logits, _ = model(pad_sequence(features, batch_first=True))
            loss = criterion(logits.log_softmax(-1).transpose(0, 1), torch.cat(labels),
                             torch.tensor([len(x) for x in features]),
                             torch.tensor([len(x) for x in labels]))
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5., error_if_nonfinite=True)
            optimizer.step()
            running.append(loss.item())
        losses.append(statistics.mean(running))
        print(f"epoch {epoch + 1}: loss {losses[-1]:.4f}", flush=True)
    checkpoint = {"version": 1, "tokens": TOKENS, "sample_rate": RATE,
                  "hidden": model.hidden, "weights": model.state_dict(),
                  "train_speakers": sorted({str(row["speaker"]) for row, _, _ in items}),
                  "train_ids": [row["id"] for row, _, _ in items]}
    torch.save(checkpoint, args.out / "checkpoint.pt")
    report = {"loss_by_epoch": losses, "train_seconds": time.perf_counter() - start,
              "items": len(items), "speakers": checkpoint["train_speakers"],
              "ids": checkpoint["train_ids"], "hidden": args.hidden, "threads": args.threads,
              "epochs": args.epochs, "batch": args.batch, "lr": args.lr, "seed": args.seed,
              "parameters": sum(p.numel() for p in model.parameters())}
    write_json(args.out / "train.json", report)


def replay(model, wave, chunk, notify=None):
    session = Session(model)
    first = None
    last = ""
    times = []
    for start in range(0, wave.size, chunk):
        end = min(start + chunk, wave.size)
        clock = time.perf_counter()
        session.push(wave[start:end], final=end == wave.size)
        text = session.decoder.text
        times.append(time.perf_counter() - clock)
        if text and first is None:
            first = end / RATE
        if notify and text != last:
            notify(text)
        last = text
    return last, first, times, session.frames_processed


def evaluate(args, model, checkpoint):
    items = read_manifest(args.manifest, args.manifest.parent)
    if any(str(row.get("speaker")) in checkpoint["train_speakers"] or
           row["id"] in checkpoint["train_ids"] for row, _ in items):
        raise ValueError("Test set overlaps training via speaker or utterance")
    chunk = int(args.chunk_ms * RATE / 1000)
    replay(model, items[0][1], chunk)
    process = psutil.Process()
    summary, timings, first, chunk_times = [], [], [], []
    start_cpu = time.process_time()
    start = time.perf_counter()
    peak = process.memory_info().rss
    totals = np.zeros(4, np.int64)
    for item, wave in items:
        text, early, times, frames = replay(model, wave, chunk)
        peak = max(peak, process.memory_info().rss)
        totals += error_counts(item["text"], text)
        chunk_times.extend(times)
        if early is not None:
            first.append(early)
        runtime = sum(times)
        timings.append(runtime)
        summary.append({"id": item["id"], "reference": item["text"], "prediction": text,
                        "audio_seconds": wave.size / RATE, "first_partial_audio_seconds": early,
                        "compute_seconds": runtime, "frames": frames})
    elapsed = time.perf_counter() - start
    cpu = time.process_time() - start_cpu
    word_errors, ref_words, char_errors, ref_chars = map(int, totals)
    total_audio = sum(row["audio_seconds"] for row in summary)
    p95 = sorted(chunk_times)[math.ceil(.95 * len(chunk_times)) - 1]
    report = {"wer": word_errors / ref_words, "cer": char_errors / ref_chars,
              "word_errors": word_errors, "reference_words": ref_words,
              "char_errors": char_errors, "reference_chars": ref_chars,
              "audio_seconds": total_audio, "items": len(summary), "threads": args.threads,
              "chunk_ms": args.chunk_ms, "compute_seconds": sum(timings),
              "rtf": sum(timings) / total_audio, "p95_chunk_compute_ms": p95 * 1000,
              "first_partial_audio_median_ms": statistics.median(first) * 1000 if first else None,
              "clips_with_partial": len(first), "rss_clip_end_max_mib": peak / 2**20,
              "offline_replay_cpu_percent_one_core": 100 * cpu / elapsed,
              "real_time_cpu_core_fraction_estimate": cpu / total_audio,
              "utterances": summary}
    write_json(args.output, report)
    print(json.dumps({k: v for k, v in report.items() if k != "utterances"}))


def microphone(model, device):
    import sounddevice as sd

    endpoint = Endpoint()
    packets = queue.Queue(maxsize=25)
    interrupted = threading.Event()

    def capture(indata, frames, times, status):
        if status or frames != HOP:
            interrupted.set()
            raise sd.CallbackAbort
        try:
            packets.put_nowait(indata[:, 0].copy())
        except queue.Full:
            interrupted.set()
            raise sd.CallbackAbort

    session, previous = Session(model), ""
    print("Listening; press Ctrl+C to stop", flush=True)
    try:
        with sd.InputStream(device=device, channels=1, samplerate=RATE, blocksize=HOP,
                            dtype="float32", callback=capture) as stream:
            while not interrupted.is_set():
                try:
                    wave = packets.get(timeout=.25)
                except queue.Empty:
                    if not stream.active:
                        raise RuntimeError("Microphone stream stopped")
                    continue
                active, final = endpoint.observe(wave)
                if not active:
                    continue
                session.push(wave, final=final)
                text = session.decoder.text
                if final:
                    print(f"final: {text}", flush=True)
                    session, previous = Session(model), ""
                elif text != previous:
                    print(f"partial: {text}", flush=True)
                    previous = text
            raise RuntimeError("Microphone lost a packet or processing fell behind")
    except KeyboardInterrupt:
        if endpoint.blocks:
            session.push(np.empty(0, np.float32), final=True)
            print(f"final: {session.decoder.text}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    fit = sub.add_parser("train")
    fit.add_argument("--manifest", type=Path, required=True)
    fit.add_argument("--out", type=Path, required=True)
    fit.add_argument("--epochs", type=int, default=10)
    fit.add_argument("--batch", type=int, default=8)
    fit.add_argument("--hidden", type=int, default=96)
    fit.add_argument("--lr", type=float, default=.002)
    fit.add_argument("--seed", type=int, default=42)
    evaluate_cmd = sub.add_parser("benchmark")
    evaluate_cmd.add_argument("--manifest", type=Path, required=True)
    evaluate_cmd.add_argument("--output", type=Path, required=True)
    file = sub.add_parser("wav")
    file.add_argument("audio", type=Path)
    mic = sub.add_parser("mic")
    mic.add_argument("--device", type=int)
    for cmd in (evaluate_cmd, file, mic):
        cmd.add_argument("--checkpoint", required=True, type=Path)
    for cmd in (evaluate_cmd, file):
        cmd.add_argument("--chunk-ms", type=int, default=20)
    for cmd in (evaluate_cmd, file, mic, fit):
        cmd.add_argument("--threads", type=int, default=1)
    args = parser.parse_args()
    if any(getattr(args, key, 1) <= 0 for key in ("threads", "chunk_ms", "epochs", "batch", "hidden", "lr")):
        parser.error("Threads, chunk length and training options must be positive")
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    if args.mode == "train":
        train(args)
        return
    model, metadata = load_model(args.checkpoint)
    if args.mode == "benchmark":
        evaluate(args, model, metadata)
    elif args.mode == "wav":
        text, _, _, _ = replay(model, read_audio(args.audio), args.chunk_ms * RATE // 1000,
                               lambda text: print(f"partial: {text}", flush=True))
        print(f"final: {text}")
    else:
        microphone(model, args.device)


if __name__ == "__main__":
    main()

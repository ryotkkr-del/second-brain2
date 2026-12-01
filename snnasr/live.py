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
from .streaming import Endpoint, HOP, Session, TOKENS, load_model, make_model


def training_examples(waves, make_frontend):
    items = []
    for row, wave in waves:
        reference = " ".join(words(row["text"]))
        labels = torch.tensor([TOKENS.index(character) for character in reference])
        values = make_frontend().push(torch.from_numpy(wave), final=True)
        extra = sum(a == b for a, b in zip(reference, reference[1:]))
        if not labels.numel() or len(values) < len(labels) + extra:
            raise ValueError(f"Insufficient CTC frames or missing labels: {row['id']}")
        items.append((row, values, labels))
    return items


def train(args, prepared_guides=None):
    from .guided import (IGNORE, PENALTIES, balanced_guide_weights, delay_targets,
                         peak_targets, prepare_guides, select_penalty)

    torch.manual_seed(args.seed)
    model = make_model(args.architecture, args.hidden)
    waves = read_manifest(args.manifest, args.manifest.parent)
    items = training_examples(waves, model.make_frontend)
    speakers = sorted({str(row["speaker"]) for row, _, _ in items})
    train_ids = [row["id"] for row, _, _ in items]
    validation = []
    if args.validation:
        validation = read_manifest(args.validation, args.validation.parent)
        if any(str(row["speaker"]) in speakers or row["id"] in train_ids for row, _ in validation):
            raise ValueError("Validation data overlaps training via speaker or utterance")
    validation_speakers = sorted({str(row["speaker"]) for row, _ in validation})
    validation_ids = [row["id"] for row, _ in validation]
    args.out.mkdir(parents=True)
    criterion = nn.CTCLoss()
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr)
    losses = []
    start = time.perf_counter()
    guides = None
    if prepared_guides is not None:
        guides = [prepared_guides[uid] for uid in train_ids]
        if any(target.shape != features.shape[:1] for target, (_, features, _) in zip(guides, items, strict=True)):
            raise ValueError("Prepared targets do not match training frame counts")
    elif args.guide_assets:
        guides = prepare_guides(items, waves, args.guide_assets, args.guide_threads or args.threads)
    guide_class_weights = torch.ones(len(TOKENS))
    balanced = args.guide_format == "balanced"
    if guides is not None:
        if args.guide_format == "peaks":
            guides = [peak_targets(target) for target in guides]
            guide_class_weights[0] = .35
        elif balanced:
            guides = [delay_targets(target, args.guide_delay_frames) for target in guides]
            guide_class_weights = balanced_guide_weights(guides)
    if guides is not None:
        guide_summary = {"total_frames": sum(guide.numel() for guide in guides),
                         "matched_nonblank_frames": sum(int((guide > 0).sum()) for guide in guides),
                         "supervised_frames": sum(int((guide != IGNORE).sum()) for guide in guides)}
        print(f"teacher supervision: {guide_summary}", flush=True)
    scores_by_epoch = []
    best = None
    shuffle = (torch.Generator().manual_seed(args.seed) if args.architecture != "adlif" else None)

    def save(epoch, penalty):
        checkpoint = {"version": 1, "tokens": TOKENS, "sample_rate": RATE, "epoch": epoch,
                      "architecture": args.architecture,
                      "hidden": model.hidden, "weights": model.state_dict(), "blank_penalty": penalty,
                      "train_speakers": speakers, "train_ids": train_ids,
                      "validation_speakers": validation_speakers, "validation_ids": validation_ids}
        temporary = args.out / "checkpoint.next"
        torch.save(checkpoint, temporary)
        temporary.replace(args.out / "checkpoint.pt")

    for epoch in range(args.epochs):
        warmup = guides is not None and epoch < args.warmup
        order = torch.randperm(len(items), generator=shuffle).tolist()
        if args.architecture != "adlif":
            # Sort a small shuffled window to reduce padding without fixing batch membership.
            window = 4 * args.batch
            order = [i for start in range(0, len(order), window)
                     for i in sorted(order[start:start + window], key=lambda i: len(items[i][1]))]
        running = []
        for position in range(0, len(order), args.batch):
            indices = order[position:position + args.batch]
            batch = [items[i][1:] for i in indices]
            features, labels = zip(*batch)
            optimizer.zero_grad(set_to_none=True)
            logits, _ = model(pad_sequence(features, batch_first=True))
            if not warmup:
                loss = criterion(logits.log_softmax(-1).transpose(0, 1), torch.cat(labels),
                                 torch.tensor([len(x) for x in features]),
                                 torch.tensor([len(x) for x in labels]))
            if guides is not None:
                targets = pad_sequence([guides[i] for i in indices], batch_first=True, padding_value=IGNORE)
                auxiliary = nn.functional.cross_entropy(logits.transpose(1, 2), targets,
                                                        weight=guide_class_weights,
                                                        ignore_index=IGNORE, reduction="sum")
                weight = guide_class_weights[targets[targets != IGNORE]].sum()
                auxiliary = auxiliary / weight.clamp_min(torch.finfo(auxiliary.dtype).eps)
                loss = auxiliary if warmup else args.ctc_weight * loss + args.guide_weight * auxiliary
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 5., error_if_nonfinite=True)
            optimizer.step()
            running.append(loss.item())
        losses.append(statistics.mean(running))
        print(f"epoch {epoch + 1}: loss {losses[-1]:.4f}", flush=True)
        if validation and (balanced or not warmup):
            choice, grid = select_penalty(model, validation, (0.,) if balanced else PENALTIES)
            current = {"epoch": epoch + 1, **choice, "grid": grid}
            scores_by_epoch.append(current)
            print(f"validation: {choice}", flush=True)
            primary, secondary = ("wer", "cer") if balanced else ("cer", "wer")
            if best is None or (current[primary], current[secondary]) < (best[primary], best[secondary]):
                best = current
                save(epoch + 1, current["blank_penalty"])
    if not validation:
        save(args.epochs, 0.)
    report = {"loss_by_epoch": losses, "train_seconds": time.perf_counter() - start,
              "items": len(items), "speakers": speakers,
              "ids": train_ids, "hidden": args.hidden, "threads": args.threads,
              "architecture": args.architecture,
              "epochs": args.epochs, "batch": args.batch, "lr": args.lr, "seed": args.seed,
              "parameters": sum(p.numel() for p in model.parameters())}
    if guides is not None:
        report.update(guide_summary=guide_summary, guide_weight=args.guide_weight,
                      guide_format=args.guide_format,
                      guide_delay_frames=args.guide_delay_frames,
                      ctc_weight=args.ctc_weight, warmup=args.warmup,
                      validation_ids=validation_ids, validation_speakers=validation_speakers,
                      validation=scores_by_epoch, selected=best)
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
           str(row.get("speaker")) in checkpoint.get("validation_speakers", []) or
           row["id"] in checkpoint["train_ids"] or row["id"] in checkpoint.get("validation_ids", [])
           for row, _ in items):
        raise ValueError("Test set overlaps training or validation via speaker or utterance")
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
              "architecture": checkpoint.get("architecture", "adlif"),
              "checkpoint_epoch": checkpoint.get("epoch"),
              "blank_penalty": checkpoint.get("blank_penalty", 0.),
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
    fit.add_argument("--architecture", choices=("adlif", "mel-adlif", "mel-gru"), default="adlif")
    fit.add_argument("--lr", type=float, default=.002)
    fit.add_argument("--seed", type=int, default=42)
    fit.add_argument("--guide-assets", type=Path)
    fit.add_argument("--guide-threads", type=int)
    fit.add_argument("--validation", type=Path)
    fit.add_argument("--warmup", type=int, default=4)
    fit.add_argument("--guide-weight", type=float, default=.3)
    fit.add_argument("--guide-format", choices=("dense", "peaks", "balanced"), default="dense")
    fit.add_argument("--guide-delay-frames", type=int, default=0)
    fit.add_argument("--ctc-weight", type=float, default=1.)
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
        if args.guide_threads is not None and (args.guide_threads < 1 or not args.guide_assets):
            parser.error("--guide-threads requires --guide-assets and a positive value")
        if args.guide_delay_frames < 0 or (args.guide_delay_frames and args.guide_format != "balanced"):
            parser.error("--guide-delay-frames requires balanced supervision and a nonnegative value")
        if args.guide_format == "balanced" and not args.guide_assets:
            parser.error("Balanced supervision requires --guide-assets")
        if args.validation and not args.guide_assets:
            parser.error("--validation requires --guide-assets")
        if args.guide_assets and not (0 <= args.warmup < args.epochs and
                                      0 < args.guide_weight <= 1 and 0 < args.ctc_weight <= 1):
            parser.error("Guided training needs 0 <= warmup < epochs and weights in (0, 1]")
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

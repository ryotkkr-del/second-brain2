import importlib.metadata
import json
import os
import platform
import statistics
import threading
import time
from collections import Counter

import psutil

from .audio import RATE, read_audio
from .metrics import error_counts


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def index_librispeech(root, ids_path, output):
    wanted = [line.strip() for line in ids_path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not wanted or len(set(wanted)) != len(wanted):
        raise ValueError("Expected a nonempty list of unique LibriSpeech IDs")
    selected = {}
    for file in root.rglob("*.trans.txt"):
        for line in file.read_text(encoding="utf-8").splitlines():
            item, _, reference = line.partition(" ")
            if item in wanted:
                wave = file.with_name(item + ".flac")
                if not wave.is_file():
                    raise FileNotFoundError(wave)
                if item in selected:
                    raise ValueError(f"Duplicate LibriSpeech ID in corpus: {item}")
                selected[item] = {"id": item, "audio": wave.relative_to(root).as_posix(),
                                  "text": reference, "speaker": item.split("-")[0]}
    missing = set(wanted) - set(selected)
    if missing:
        raise ValueError("Missing LibriSpeech utterances: " + ", ".join(sorted(missing)))
    write_json(output, [selected[item] for item in wanted])


def read_manifest(manifest, root):
    rows = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("Manifest should be a nonempty JSON array")
    root = root.resolve()
    data = []
    ids = set()
    for row in rows:
        name, relative, text = (row[key] for key in ("id", "audio", "text"))
        if name in ids or not text.strip():
            raise ValueError(f"Duplicated ID or empty reference: {name}")
        file = (root / relative).resolve()
        if not file.is_relative_to(root):
            raise ValueError(f"Manifest audio outside the audio root: {relative}")
        ids.add(name)
        data.append((row, read_audio(file)))
    return data


def timed_pass(model, waves, process):
    stopped = threading.Event()
    rss_peak = [process.memory_info().rss]

    def poll():
        while not stopped.wait(.005):
            rss_peak[0] = max(rss_peak[0], process.memory_info().rss)

    monitor = threading.Thread(target=poll, daemon=True)
    monitor.start()
    cpu_start, start = time.process_time(), time.perf_counter()
    transcripts, durations = [], []
    try:
        for wave in waves:
            begin = time.perf_counter()
            transcripts.append(model.transcribe(wave))
            durations.append(time.perf_counter() - begin)
        wall, cpu = time.perf_counter() - start, time.process_time() - cpu_start
    finally:
        stopped.set()
        monitor.join()
    peak = max(rss_peak[0], process.memory_info().rss)
    return {"wall_seconds": wall, "cpu_seconds": cpu, "process_cpu_percent_one_core": 100 * cpu / wall,
            "peak_rss_mib": peak / 2**20}, transcripts, durations


def spike_profile(model, waves):
    counts = Counter()
    handles = []

    def activation(module, args, result):
        counts["activation_sites"] += result.numel()
        counts["nonzero_activation_sites"] += result.count_nonzero().item()

    def linear(module, args, _):
        inputs = args[0]
        counts["selected_linear_dense_macs"] += inputs.numel() * module.out_features
        counts["selected_linear_nonzero_terms"] += inputs.count_nonzero().item() * module.out_features

    for name, module in model.encoder.named_modules():
        if isinstance(module, model.spike_type):
            handles.append(module.register_forward_hook(activation))
        if name.endswith(("self_attn.linear_q", "self_attn.linear_k", "self_attn.linear_v",
                          "self_attn.linear_out", "feed_forward.w_2")):
            handles.append(module.register_forward_hook(linear))
    try:
        for wave in waves:
            model.transcribe(wave)
    finally:
        for handle in handles:
            handle.remove()
    return {**counts, "nonzero_fraction": counts["nonzero_activation_sites"] / counts["activation_sites"]}


def benchmark(model, args, setup_seconds, model_info):
    data = read_manifest(args.manifest, args.audio_root or args.manifest.parent)
    waves = [wave for _, wave in data]
    seconds = sum(wave.size for wave in waves) / RATE
    for wave in waves[: min(3, len(waves))]:
        model.transcribe(wave)
    process = psutil.Process()
    trials = []
    for _ in range(args.repeats):
        timing, transcripts, durations = timed_pass(model, waves, process)
        trials.append((timing, transcripts, durations))
    timings = [item[0] for item in trials]
    _, transcripts, durations = sorted(trials, key=lambda item: item[0]["wall_seconds"])[len(trials) // 2]
    if any(row[1] != transcripts for row in trials):
        raise RuntimeError("Repeated decoding produced different transcripts")
    utterances = []
    totals = Counter()
    for (item, wave), text, elapsed in zip(data, transcripts, durations):
        counts = dict(zip(("word_errors", "reference_words", "char_errors", "reference_chars"),
                          error_counts(item["text"], text)))
        totals.update(counts)
        utterances.append({"id": item["id"], "speaker": item.get("speaker"),
                           "reference": item["text"], "text": text, **counts,
                           "audio_seconds": wave.size / RATE, "inference_ms": elapsed * 1000})
    p95 = sorted(durations)[max(0, (95 * len(durations) + 99) // 100 - 1)]
    median_seconds = statistics.median(t["wall_seconds"] for t in timings)
    run = {"model": model_info, "environment": {
              "os": platform.platform(), "cpu_id": os.environ.get("PROCESSOR_IDENTIFIER", ""),
              "logical_cpus": psutil.cpu_count(), "python": platform.python_version(),
              "requested_threads": args.threads, "runtime": importlib.metadata.version(
                  "torch" if args.backend == "iml" else "sherpa-onnx")},
           "audio_seconds": seconds, "inputs": len(waves), "setup_seconds": setup_seconds,
           **totals, "wer": totals["word_errors"] / totals["reference_words"],
           "cer": totals["char_errors"] / totals["reference_chars"],
           "median_inference_seconds": median_seconds, "rtf": median_seconds / seconds,
           "median_clip_ms": statistics.median(durations) * 1000, "p95_clip_ms": p95 * 1000,
           "peak_rss_mib": max(t["peak_rss_mib"] for t in timings),
           "process_cpu_percent_one_core": statistics.median(t["process_cpu_percent_one_core"] for t in timings),
           "trials": timings, "utterances": utterances}
    if args.profile_spikes:
        run["spike_profile"] = spike_profile(model, waves)
    write_json(args.output, run)
    return run

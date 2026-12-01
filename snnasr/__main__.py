import argparse
import json
import time
from pathlib import Path

from .assets import ASSETS, CHECKPOINT, GITHUB_REV, HF_REV, prepare


def positive(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError("Expected a positive integer")
    return result


def build(args):
    if args.backend != "iml":
        from .baselines import Baseline

        model = Baseline(args.assets, args.backend, args.threads)
        return model, model.metadata
    import torch

    from .core import IMLRecognizer

    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    model = IMLRecognizer(args.assets)
    return model, {"name": "IML-Spikeformer", "decoded_head": "CTC greedy", "precision": "fp32",
                   "source_revision": GITHUB_REV, "model_revision": HF_REV,
                   "checkpoint_sha256": ASSETS[CHECKPOINT][1],
                   "checkpoint_bytes": (args.assets / CHECKPOINT).stat().st_size,
                   "parameters_loaded": sum(p.numel() for p in model.parameters()),
                   "omitted_zero_buffers": model.ignored_zero_buffers}


def main():
    parser = argparse.ArgumentParser(prog="python -m snnasr")
    commands = parser.add_subparsers(dest="command", required=True)
    setup = commands.add_parser("prepare", help="Download and verify the pinned files")
    setup.add_argument("--assets", type=Path, default=Path("assets"))
    setup.add_argument("--backend", default="iml", choices=("iml", "whisper", "zipformer"))

    index = commands.add_parser("index-librispeech", help="Build a manifest from extracted OpenSLR data")
    index.add_argument("--root", type=Path, required=True)
    index.add_argument("--ids", type=Path, required=True)
    index.add_argument("--output", type=Path, required=True)

    infer = commands.add_parser("transcribe", help="Recognize a local WAV or FLAC")
    infer.add_argument("audio", type=Path)
    infer.add_argument("--output", type=Path)
    test = commands.add_parser("benchmark", help="Measure accuracy and CPU runtime")
    test.add_argument("--manifest", type=Path, required=True)
    test.add_argument("--audio-root", type=Path)
    test.add_argument("--output", type=Path, required=True)
    test.add_argument("--repeats", type=positive, default=3)
    test.add_argument("--profile-spikes", action="store_true")
    for entry in (infer, test):
        entry.add_argument("--assets", type=Path, default=Path("assets"))
        entry.add_argument("--backend", default="iml", choices=("iml", "whisper", "zipformer"))
        entry.add_argument("--threads", type=positive, default=3)

    args = parser.parse_args()
    try:
        if args.command == "prepare":
            if args.backend == "iml":
                prepare(args.assets)
            else:
                from .baselines import prepare_baseline

                prepare_baseline(args.assets, args.backend)
            print(f"Verified {args.backend} assets in {args.assets}")
            return
        if args.command == "index-librispeech":
            from .benchmark import index_librispeech

            index_librispeech(args.root, args.ids, args.output)
            return
        from .audio import RATE, read_audio
        from .benchmark import benchmark, write_json

        if args.command == "benchmark" and args.profile_spikes and args.backend != "iml":
            parser.error("--profile-spikes requires the IML-Spikeformer backend")
        start = time.perf_counter()
        model, model_info = build(args)
        setup_seconds = time.perf_counter() - start
        if args.command == "benchmark":
            result = benchmark(model, args, setup_seconds, model_info)
            print(json.dumps({key: result[key] for key in
                              ("inputs", "wer", "cer", "median_inference_seconds", "rtf", "peak_rss_mib")},
                             ensure_ascii=False))
        else:
            wave = read_audio(args.audio)
            start = time.perf_counter()
            text = model.transcribe(wave)
            seconds = time.perf_counter() - start
            if args.output:
                write_json(args.output, {"text": text, "audio_seconds": wave.size / RATE,
                                         "inference_seconds": seconds, "setup_seconds": setup_seconds,
                                         "threads": args.threads, "model": model_info})
            print(text)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(2, f"{error}\n")


if __name__ == "__main__":
    main()

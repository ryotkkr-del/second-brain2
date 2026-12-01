from .assets import fetch, verify
from .audio import RATE


BASELINES = {
    "whisper": (
        "csukuangfj/sherpa-onnx-whisper-tiny.en",
        "d026532c022fa99fd789d6b32446a1df7b6bfc43",
        {
            "encoder": ("tiny.en-encoder.int8.onnx", "0ce578b827c94a961aacb8fa14b02f096504b337e5c94be37c36238cbe3e8bc6"),
            "decoder": ("tiny.en-decoder.int8.onnx", "06c0e6ff6348d427e51839219d1c886c18cfdf411e629e33f5e1679bff9c1527"),
            "tokens": ("tiny.en-tokens.txt", "306cd27f03c1a714eca7108e03d66b7dc042abe8c258b44c199a7ed9838dd930"),
        },
    ),
    "zipformer": (
        "csukuangfj/sherpa-onnx-zipformer-small-en-2023-06-26",
        "e8add5377a6cb7b629b5a0e08d6afe7a73442814",
        {
            "encoder": ("encoder-epoch-99-avg-1.int8.onnx", "3a6ac78a31cc2c60ca8c1e2e2f43c878fbbcaf051ada4900e0a42ef8ba53d375"),
            "decoder": ("decoder-epoch-99-avg-1.int8.onnx", "f462ab9189ba6f9b2658774e6bf3d651913de54a3833655dc5e093e2f5e4c2b6"),
            "joiner": ("joiner-epoch-99-avg-1.int8.onnx", "6b183b6ec656e4d3ca6b86d0aeca992dac14df80aae6b416d7c068d0ff2bd4d7"),
            "tokens": ("tokens.txt", "49e3c2646595fd907228b3c6787069658f67b17377c60aeb8619c4551b2316fb"),
        },
    ),
}


def prepare_baseline(root, model):
    repo, revision, files = BASELINES[model]
    for file, digest in files.values():
        fetch(root / model / file, f"https://huggingface.co/{repo}/resolve/{revision}/{file}", digest)


class Baseline:
    def __init__(self, root, model, threads):
        import sherpa_onnx

        repo, revision, files = BASELINES[model]
        paths = {}
        for key, (name, digest) in files.items():
            path = root / model / name
            verify(path, digest)
            paths[key] = str(path)
        kwargs = dict(num_threads=threads, provider="cpu", decoding_method="greedy_search")
        if model == "whisper":
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
                **paths, **kwargs, language="en", task="transcribe")
        else:
            self.recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(**paths, **kwargs)
        self.metadata = {"name": repo, "revision": revision, "decoding": "greedy",
                         "precision": "int8", "file_bytes": sum((root / model / n).stat().st_size
                                                                  for n, _ in files.values())}

    def transcribe(self, wave):
        stream = self.recognizer.create_stream()
        stream.accept_waveform(RATE, wave)
        self.recognizer.decode_stream(stream)
        return stream.result.text.strip()

import hashlib
import re
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile


GITHUB_REV = "d0f764aa0e1aece64f3a7484a44de60009d49316"
HF_REV = "39b5e5e08454f357e78dd4d2375e88befcd2c5d8"
CHECKPOINT = "model/valid.acc.ave_10best.pth"
CONFIG = "model/config.yaml"
SOURCE_ARCHIVE = "upstream.zip"
HF_BASE = (f"https://huggingface.co/Poookeman/IML-Spikeformer/resolve/{HF_REV}/"
           "checkpoints/asr_transformer_HierDecayv2_woBias_XavierInit_Qv7")
ASSETS = {
    SOURCE_ARCHIVE: (f"https://codeload.github.com/Pooookeman/IML-Spikeformer/zip/{GITHUB_REV}",
                     "23042966ce7e42d2fe2483cde2c9ae9e1e4e3b3d5bc9a7f99d6ac2463edfa2c3"),
    CONFIG: (f"{HF_BASE}/config.yaml", "392e5df530a5b59a1841e4db7323038b41435c600488f3832e1ef5b70b0a63f6"),
    CHECKPOINT: (f"{HF_BASE}/valid.acc.ave_10best.pth",
                 "1454a34a2d05ee8c95bfe0335072731efe31608febed0aad6b2b80e633b9bc0d"),
}
SOURCES = (
    "Q_transformer_encoder.py", "Q_trick.py", "Spike_driven_modules/Q_attention.py",
    "Spike_driven_modules/Q_positionwise_feed_forward.py",
)
STALE = re.compile(r"encoder\.encoders\.\d+\.self_attn\.[qk]_sn\.running_stats")


def verify(path, digest):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError(f"SHA-256 mismatch: {path}")


def fetch(path, url, digest):
    if path.exists():
        verify(path, digest)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".part")
    with pending.open("xb") as target:
        try:
            with urlopen(url, timeout=90) as response:
                while block := response.read(1024 * 1024):
                    target.write(block)
            target.flush()
        except Exception:
            print(f"Download interrupted: {pending}")
            raise
    verify(pending, digest)
    pending.replace(path)


def patch_sources(sources):
    sources = sources.copy()
    encoder = "Q_transformer_encoder.py"
    feed_forward = "Spike_driven_modules/Q_positionwise_feed_forward.py"
    attention = "Spike_driven_modules/Q_attention.py"
    sources[encoder] = sources[encoder].replace("Q_PositionwiseFeedForward, Q_GLU", "Q_PositionwiseFeedForward")
    sources[feed_forward] = sources[feed_forward].replace("import MultiSpike,", "import MultiSpike")
    # Python requires the superclass to be defined first. The moved variant is not selected.
    text = sources[attention]
    start = text.index("class Q_MultiHeadedAttention_HierDecay_woSoftMax(")
    end = text.index("\nclass Q_MultiHeadedAttention(", start)
    sources[attention] = text[:start] + text[end:] + "\n\n" + text[start:end] + "\n"
    return sources


def expected_sources(root):
    verify(root / SOURCE_ARCHIVE, ASSETS[SOURCE_ARCHIVE][1])
    with ZipFile(root / SOURCE_ARCHIVE) as archive:
        prefix = f"IML-Spikeformer-{GITHUB_REV}/src/Spike_driven/"
        source = {name: archive.read(prefix + name).decode("utf-8") for name in SOURCES}
    return patch_sources(source)


def prepare(root):
    for name, (url, digest) in ASSETS.items():
        fetch(root / name, url, digest)
    for name, source in expected_sources(root).items():
        compile(source, name, "exec")
        target = root / "runtime" / "Spike_driven" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(source)


def runtime_path(root):
    for name, text in expected_sources(root).items():
        file = root / "runtime" / "Spike_driven" / name
        actual = file.read_text(encoding="utf-8")
        if actual != text.replace("\r\n", "\n"):
            raise ValueError(f"Generated upstream source does not match the pinned version: {file}")
    return str(Path(root / "runtime").resolve())


def drop_inactive_buffers(state):
    chosen = state.copy()
    for name, value in state.items():
        if STALE.fullmatch(name):
            if value.count_nonzero().item():
                raise ValueError(f"Unexpected nonzero checkpoint buffer: {name}")
            del chosen[name]
    return chosen

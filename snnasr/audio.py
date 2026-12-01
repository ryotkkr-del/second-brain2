import math

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly


RATE = 16000
MAX_SECONDS = 45


def read_audio(path):
    with sf.SoundFile(path) as stream:
        if not .1 <= len(stream) / stream.samplerate <= MAX_SECONDS:
            raise ValueError(f"{path}: provide one utterance between 0.1 and {MAX_SECONDS} seconds")
        wave = stream.read(dtype="float32", always_2d=True).mean(axis=1, dtype=np.float32)
        rate = stream.samplerate
    if not np.isfinite(wave).all():
        raise ValueError(f"{path}: audio contains nonfinite samples")
    if rate != RATE:
        divisor = math.gcd(rate, RATE)
        wave = resample_poly(wave, RATE // divisor, rate // divisor)
    return np.ascontiguousarray(wave)

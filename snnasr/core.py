from itertools import groupby

import torch
import yaml
from torch import nn

from .assets import ASSETS, CHECKPOINT, CONFIG, drop_inactive_buffers, runtime_path, verify
from .audio import RATE


def ctc_text(ids, tokens):
    pieces = [tokens[index] for index, _ in groupby(ids)
              if index != 0 and tokens[index] != "<sos/eos>"]
    return "".join(pieces).replace("▁", " ").strip()


class AcousticFrontend(nn.Module):
    def __init__(self, config):
        super().__init__()
        from espnet2.layers.log_mel import LogMel
        from espnet2.layers.stft import Stft

        if config != {"fs": "16k"}:
            raise ValueError("Unexpected LibriSpeech frontend configuration")
        self.stft = Stft()
        self.logmel = LogMel(fs=RATE)

    def forward(self, wave, lengths):
        spectrum, lengths = self.stft(wave, lengths)
        power = spectrum[..., 0].square() + spectrum[..., 1].square()
        return self.logmel(power, lengths)


class IMLRecognizer(nn.Module):
    def __init__(self, root):
        super().__init__()
        import espnet2.asr.encoder
        from espnet2.asr.ctc import CTC

        location = runtime_path(root)
        if location not in espnet2.asr.encoder.__path__:
            espnet2.asr.encoder.__path__.append(location)
        from espnet2.asr.encoder.Spike_driven.Q_transformer_encoder import Q_TransformerEncoder
        from espnet2.asr.encoder.Spike_driven.Q_trick import MultiSpike

        for name in (CONFIG, CHECKPOINT):
            verify(root / name, ASSETS[name][1])
        config = yaml.safe_load((root / CONFIG).read_text(encoding="utf-8"))
        self.tokens = config["token_list"]
        if self.tokens[0] != "<blank>" or config["encoder"] != "q_transformer":
            raise ValueError("Unsupported IML-Spikeformer configuration")
        self.frontend = AcousticFrontend(config["frontend_conf"])
        num_mels = self.frontend.logmel.melmat.shape[1]
        self.normalize = nn.Module()
        self.normalize.register_buffer("mean", torch.empty(num_mels))
        self.normalize.register_buffer("std", torch.empty(num_mels))
        self.encoder = Q_TransformerEncoder(num_mels, **config["encoder_conf"])
        self.ctc = CTC(len(self.tokens), self.encoder.output_size())
        state = torch.load(root / CHECKPOINT, map_location="cpu", weights_only=True, mmap=True)
        active = drop_inactive_buffers(state)
        self.ignored_zero_buffers = len(state) - len(active)
        self.load_state_dict({key: value for key, value in active.items()
                              if not key.startswith("decoder.")}, strict=True)
        self.eval()
        self.spike_type = MultiSpike

    @torch.inference_mode()
    def transcribe(self, wave):
        audio = torch.from_numpy(wave)[None, :]
        features, lengths = self.frontend(audio, torch.tensor([audio.shape[1]]))
        features = (features - self.normalize.mean) / self.normalize.std
        encoded, lengths, _ = self.encoder(features, lengths)
        ids = self.ctc.argmax(encoded)[0, :lengths[0]].tolist()
        return ctc_text(ids, self.tokens)

"""Portable MusiCNN inference and MTG vocal/instrumental classifier."""
from functools import lru_cache
import json
from pathlib import Path

import numpy as np

ASSETS = Path(__file__).parent / "assets"
MOOD_LABELS = {"Mellow":"мягкое", "chill":"расслабленное", "chillout":"спокойное",
               "ambient":"атмосферное", "party":"танцевальное", "dance":"ритмичное",
               "easy listening":"лёгкое"}
MODEL_TAGS = json.loads((ASSETS / "musicnn.json").read_text())["classes"]


def mel_filter():
    """Slaney frequency scale and area-normalized linear triangles."""
    freqs = np.fft.rfftfreq(512, 1/16000)
    log_step = np.log(6.4)/27
    mel = np.linspace(0, 15+np.log(8)/log_step, 98)
    hz = np.where(mel < 15, mel*(200/3), 1000*np.exp((mel-15)*log_step))
    left, center, right = hz[:-2,None], hz[1:-1,None], hz[2:,None]
    triangles = np.maximum(0,np.minimum((freqs-left)/(center-left),(right-freqs)/(right-center)))
    return triangles*2/(right-left)


FILTER = mel_filter()


@lru_cache(maxsize=1)
def models():
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    return tuple(ort.InferenceSession(str(ASSETS/name), sess_options=options,
                                     providers=["CPUExecutionProvider"]) for name in
                 ("msd-musicnn-1.onnx","voice_instrumental-msd-musicnn-1.onnx"))


def predict(signal):
    frames = np.lib.stride_tricks.sliding_window_view(signal,512)[::256]
    power = np.abs(np.fft.rfft(frames*np.hanning(512)))**2
    mel = np.log10(1+10000*(power @ FILTER.T)).astype(np.float32)
    if len(mel) < 187:
        mel = np.pad(mel, ((0,187-len(mel)),(0,0)), mode="edge")
    offsets = range(0,len(mel)-186,93)
    patches = np.stack([mel[i:i+187] for i in offsets])
    backbone, voice_model = models()
    activations, embeddings = backbone.run(["activations","embeddings"],{"melspectrogram":patches})
    probabilities = voice_model.run(["activations"],{"embeddings":embeddings})[0][:,1]
    measured = [(float(score),MOOD_LABELS[tag]) for tag,score in zip(MODEL_TAGS,activations.mean(axis=0))
                if tag in MOOD_LABELS and score >= .15]
    moods = list(dict.fromkeys(label for _,label in sorted(measured,reverse=True)))[:2]
    embedding = embeddings.mean(axis=0)
    embedding /= max(float(np.linalg.norm(embedding)),1e-8)
    return float(np.quantile(probabilities,.75)), np.round(embedding,5).tolist(), moods

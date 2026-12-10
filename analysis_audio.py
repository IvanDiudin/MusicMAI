"""Signal features and locally executed MusiCNN classifiers."""
import numpy as np

from music_model import predict

RATE = 16000
MAX_SECONDS = 45
VERSION = 2
WINDOW = 1024
HOP = 160
FREQ = np.fft.rfftfreq(WINDOW, 1 / RATE)
EDGES = 700 * (np.exp(np.linspace(np.log1p(40/700), np.log1p(7800/700), 26)) - 1)
MEL = np.array([np.maximum(0, np.minimum((FREQ-a)/(b-a), (c-FREQ)/(c-b)))
                for a, b, c in zip(EDGES, EDGES[1:], EDGES[2:])])
DCT = np.cos(np.pi * np.arange(1, 13)[:, None] * (np.arange(24)+.5) / 24) / 24


def estimate_bpm(flux):
    if len(flux) < 280:
        return None
    curve = flux - flux.mean()
    power = float(curve @ curve)
    if power < 1e-8:
        return None
    lags = range(32, 101)
    measures = np.array([(curve[:-i] @ curve[i:]) / power for i in lags])
    peaks = [i for i in range(1, len(measures)-1)
             if measures[i] >= measures[i-1] and measures[i] >= measures[i+1]]
    if not peaks:
        return None
    peak = max(peaks, key=lambda i: measures[i])
    return round(6000 / lags[peak]) if measures[peak] > .13 else None


def analyze(pcm, *, voice=True):
    """Analyze little-endian 16 kHz mono PCM. Metadata is outside this interface."""
    if len(pcm) % 2 or not (RATE * 2 * 3 <= len(pcm) <= RATE * 2 * MAX_SECONDS):
        raise ValueError("Для анализа нужно от 3 до 45 секунд звука.")
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
    rms = float(np.sqrt(np.mean(x*x)))
    if rms < .0005:
        raise ValueError("В выбранном фрагменте почти тишина.")
    frames = np.lib.stride_tricks.sliding_window_view(x, WINDOW)[::HOP]
    spectra = abs(np.fft.rfft(frames * np.hanning(WINDOW))) ** 2
    norm = spectra / np.maximum(spectra.sum(axis=1, keepdims=True), 1e-9)
    frame_power = np.mean(frames**2, axis=1)
    active = frame_power > max(1e-8, rms*rms*.025)
    distribution = norm[active].mean(axis=0)
    centroid = float(distribution @ FREQ)
    bass = float(distribution[FREQ < 250].sum())
    flux = np.maximum(0, np.diff(np.sqrt(norm), axis=0)).sum(axis=1)
    loud = np.clip((20*np.log10(rms)+36)/29, 0, 1)
    activity = float(np.clip(np.median(flux[active[1:]])/2, 0, 1))
    energy = float(np.clip(.72*loud+.28*activity, 0, 1))
    log_mel = np.log(np.maximum(norm[active] @ MEL.T, 1e-6))
    timbre = (log_mel @ DCT.T).mean(axis=0)
    score, embedding, moods = predict(x) if voice else (None, None, [])
    mood = ("мягкое / спокойное" if energy < .36 else
            "напряжённое / энергичное" if energy > .67 else "умеренное")
    if moods:
        mood = " / ".join(moods)
    if centroid < 850:
        mood += ", тёмный тембр"
    quiet, loud = np.quantile(frame_power, [.1, .9])
    bpm = estimate_bpm(flux) if (loud-quiet) > .12*loud else None
    return dict(version=VERSION, seconds=round(len(x)/RATE,1), bpm=bpm,
                energy=round(energy,3), brightness=round(centroid), bass=round(bass,3),
                activity=round(activity,3), timbre=np.round(timbre,4).tolist(), embedding=embedding,
                voice=None if score is None else round(score,3),
                vocal_status=("vocal" if score is not None and score >= .65 else
                              "instrumental" if score is not None and score < .29 else "uncertain"),
                mood=mood)


def similarity(a, b):
    """Convert component distances to a [0,1] ranking signal."""
    delta = np.asarray(a["timbre"]) - np.asarray(b["timbre"])
    timbre = float(np.exp(-1.2*np.sqrt(np.mean(delta**2))))
    energy = 1-abs(a["energy"]-b["energy"])
    brightness = float(np.exp(-abs(np.log((a["brightness"]+100)/(b["brightness"]+100)))))
    parts = [(timbre,.46,"тембр"), (energy,.21,"энергия"),
             (brightness,.13,"яркость"), (1-abs(a["bass"]-b["bass"]),.10,"низкие частоты")]
    if a.get("embedding") and b.get("embedding"):
        neural = float(np.clip(np.dot(a["embedding"], b["embedding"]), 0, 1))
        parts.append((neural,.34,"признаки MusiCNN"))
    if a["bpm"] and b["bpm"]:
        d=min(abs(np.log2(a["bpm"]/b["bpm"])-octave) for octave in (-1,0,1))
        parts.append((float(np.exp(-4*d)),.10,"темп"))
    if a["voice"] is not None and b["voice"] is not None:
        parts.append((1-abs(a["voice"]-b["voice"]),.10,"вокальные признаки"))
    return sum(s*w for s,w,_ in parts)/sum(w for _,w,_ in parts), [name for s,_,name in parts if s>=.72]

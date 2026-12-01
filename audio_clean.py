"""
Rauschentfernung für die Spracherkennung (nur numpy, keine Zusatzpakete).

Spektrales "Noise Gating": Aus den leisesten Momenten der Aufnahme wird das Rauschspektrum geschätzt
(Lüfter, PC, Klimaanlage, Straßenrauschen). Frequenzanteile, die nicht deutlich darüber liegen,
werden abgesenkt. Sprache bleibt erhalten, gleichmäßiges Rauschen verschwindet weitgehend.
"""
import numpy as np


def _stft(x, n=512, hop=128):
    win = np.hanning(n).astype(np.float32)
    pad = np.pad(x, (n, n), mode="reflect")
    frames = 1 + (len(pad) - n) // hop
    idx = np.arange(n)[None, :] + hop * np.arange(frames)[:, None]
    return np.fft.rfft(pad[idx] * win, axis=1), win


def _istft(spec, win, length, n=512, hop=128):
    frames = np.fft.irfft(spec, n=n, axis=1) * win
    out = np.zeros(n + hop * (len(frames) - 1), np.float32)
    norm = np.zeros_like(out)
    for i, f in enumerate(frames):
        out[i * hop:i * hop + n] += f
        norm[i * hop:i * hop + n] += win ** 2
    out /= np.maximum(norm, 1e-6)
    return out[n:n + length]


def reduce_noise(audio, strength=1.0):
    """audio: float32 Mono 16 kHz (-1..1). strength 0..2 (1 = normal, 2 = stark)."""
    if audio.size < 4000 or strength <= 0:
        return audio
    spec, win = _stft(audio)
    mag = np.abs(spec)
    energy = mag.mean(axis=1)
    quiet = mag[energy <= np.percentile(energy, 20)]                 # leiseste 20 % = Rauschen
    noise = np.median(quiet, axis=0) if len(quiet) else np.percentile(mag, 15, axis=0)
    over = 1.5 + 0.75 * strength                                      # wie weit über dem Rauschen = Sprache
    gain = np.clip((mag - over * noise) / np.maximum(mag, 1e-8), 0.0, 1.0)
    floor = max(0.04, 0.25 - 0.1 * strength)                          # nicht ganz stumm -> klingt natürlicher
    gain = np.maximum(gain, floor)
    k = np.ones(3, np.float32) / 3                                    # zeitlich glätten gegen "Blubbern"
    gain = np.apply_along_axis(lambda g: np.convolve(g, k, mode="same"), 0, gain)
    out = _istft(spec * gain, win, len(audio))
    peak = np.abs(out).max()
    return (out / peak * 0.9).astype(np.float32) if peak > 0.02 else out.astype(np.float32)

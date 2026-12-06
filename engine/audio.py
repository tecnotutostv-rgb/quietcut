"""QuietCut — FFmpeg audio extraction and cached dB envelopes.

Computes 10 ms envelopes (RMS, peak, and 80–1000 Hz low-band energy) from 16 kHz mono PCM
and caches them on disk under `cache/audio/` for waveform rendering, tight cuts, and word
boundary refinement.
"""

import hashlib
import json
import os
import re

from silences import AnalysisError, ffmpeg_path, run_quiet

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT_DIR, "cache", "audio")

SAMPLE_RATE = 16000
ENVELOPE_WINDOW_S = 0.01
CACHE_VERSION = "audio-1"


# ---------------------------------------------------------------- Source file helpers

_RE_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_durations = {}  # (path, mtime, size) -> seconds


def file_duration(file_path):
    """Return media file duration in seconds, or None if FFmpeg cannot determine it."""
    try:
        st = os.stat(file_path)
        key = (file_path, st.st_mtime, st.st_size)
    except OSError:
        key = None
    if key in _durations:
        return _durations[key]
    r = run_quiet([ffmpeg_path(), "-hide_banner", "-i", file_path], text=True, encoding="utf-8", errors="replace")
    m = _RE_DURATION.search(r.stderr or "")
    if not m:
        return None
    total = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    if key:
        _durations[key] = total
    return total


def file_span(file_path, clips, tps):
    """Return `(start_s, duration_s)` to extract for `clips` sharing `file_path`.

    Reads the whole file when it is short or mostly used (better cache reuse across
    pre-cut and uncut timelines); otherwise extracts only the used span plus 1 s margin.
    """
    used = [(c["inPoint"] / tps, (c["inPoint"] + c["end"] - c["start"]) / tps) for c in clips]
    start = max(0.0, min(a for a, _ in used) - 1.0)
    end = max(b for _, b in used) + 1.0
    total = file_duration(file_path)
    if total and total <= max(2 * (end - start), 20 * 60):
        return 0.0, total
    return start, (min(end, total) if total else end) - start


def extract_audio(ffmpeg, file_path, start_s, duration_s):
    """Decode mono 16 kHz PCM samples as float32 numpy array."""
    import numpy as np

    cmd = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-ss", f"{start_s:.6f}", "-t", f"{duration_s:.6f}", "-i", file_path,
        "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-",
    ]
    r = run_quiet(cmd)
    if r.returncode != 0:
        tail = r.stderr.decode("utf-8", "replace").strip().splitlines()[-3:] or [
            f"FFmpeg failed to start (code {r.returncode:#x})."
        ]
        raise AnalysisError(f"FFmpeg could not read audio from {os.path.basename(file_path)}: " + " ".join(tail))
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0


# ---------------------------------------------------------------- Envelopes

def compute_rms_envelope(samples):
    """RMS level in dB every 10 ms for 16 kHz mono audio."""
    import numpy as np

    step = int(SAMPLE_RATE * ENVELOPE_WINDOW_S)
    n = len(samples) // step * step
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    rms = np.sqrt((samples[:n].reshape(-1, step).astype(np.float64) ** 2).mean(axis=1))
    return (20 * np.log10(rms + 1e-9)).astype(np.float32)


def compute_peak_envelope(samples):
    """Peak sample amplitude in dB every 10 ms (matches FFmpeg silencedetect comparisons)."""
    import numpy as np

    step = int(SAMPLE_RATE * ENVELOPE_WINDOW_S)
    n = len(samples) // step * step
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    peak = np.abs(samples[:n].reshape(-1, step)).max(axis=1).astype(np.float64)
    return (20 * np.log10(peak + 1e-9)).astype(np.float32)


LOW_BAND_HZ = (80.0, 1000.0)  # voiced speech fundamentals; breaths and mouth clicks have little energy here


def compute_low_band(samples):
    """ Band-limited (80–1000 Hz) energy in dB every 10 ms using 20 ms Hann windows.

    Used by tight-cut boundary detection to keep soft voiced syllables while trimming
    breaths and mouth noises.
    """
    import numpy as np

    step = int(SAMPLE_RATE * ENVELOPE_WINDOW_S)
    n = len(samples) // step
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    width = 2 * step
    padded = np.concatenate([
        np.zeros(step // 2, np.float32),
        np.asarray(samples[:n * step], np.float32),
        np.zeros(width, np.float32),
    ])
    window = np.hanning(width).astype(np.float32)
    freqs = np.fft.rfftfreq(width, 1.0 / SAMPLE_RATE)
    band = (freqs >= LOW_BAND_HZ[0]) & (freqs < LOW_BAND_HZ[1])
    out = np.empty(n, dtype=np.float32)
    scale = 2.0 / (width * float((window ** 2).sum()))  # Parseval scale matching RMS envelope
    batch = 20000
    for i in range(0, n, batch):
        j = min(n, i + batch)
        views = np.lib.stride_tricks.sliding_window_view(padded[i * step:(j - 1) * step + width], width)[::step]
        power = np.abs(np.fft.rfft(views * window, axis=1)[:, band]) ** 2
        out[i:j] = 10 * np.log10(power.sum(axis=1) * scale + 1e-18)
    return out


# ---------------------------------------------------------------- Disk cache

def _cache_key(file_path, start_s, duration_s):
    st = os.stat(file_path)
    payload = [file_path, st.st_mtime, st.st_size, round(start_s, 3), round(duration_s, 3), CACHE_VERSION]
    return hashlib.sha1(json.dumps(payload).encode("utf-8")).hexdigest()


def _save_npy(path, array):
    import numpy as np

    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = path + ".tmp.npy"
    np.save(tmp, array)
    os.replace(tmp, path)


def _cache_paths(file_path, start_s, duration_s):
    base = os.path.join(CACHE_DIR, _cache_key(file_path, start_s, duration_s))
    return {"rms": base + ".rms.npy", "peak": base + ".peak.npy", "low": base + ".low.npy"}


def save_envelopes(file_path, start_s, duration_s, samples):
    """Compute and persist RMS, peak, and low-band envelopes from already-decoded samples."""
    paths = _cache_paths(file_path, start_s, duration_s)
    for key, fn in (("rms", compute_rms_envelope), ("peak", compute_peak_envelope), ("low", compute_low_band)):
        if not os.path.exists(paths[key]):
            _save_npy(paths[key], fn(samples))
    return paths


def _load_or_compute(kind, ffmpeg, file_path, start_s, duration_s):
    import numpy as np

    paths = _cache_paths(file_path, start_s, duration_s)
    if not os.path.exists(paths[kind]):
        save_envelopes(file_path, start_s, duration_s, extract_audio(ffmpeg, file_path, start_s, duration_s))
    return np.load(paths[kind])


def rms_envelope(ffmpeg, file_path, start_s, duration_s):
    """Cached 10 ms RMS envelope in dB."""
    return _load_or_compute("rms", ffmpeg, file_path, start_s, duration_s)


def peak_envelope(ffmpeg, file_path, start_s, duration_s):
    """Cached 10 ms peak envelope in dB."""
    return _load_or_compute("peak", ffmpeg, file_path, start_s, duration_s)


def low_band_envelope(ffmpeg, file_path, start_s, duration_s):
    """Cached 10 ms low-band (80–1000 Hz) envelope in dB."""
    return _load_or_compute("low", ffmpeg, file_path, start_s, duration_s)

"""QuietCut — 20 ms peak dB waveform across the timeline for the panel graph."""

import numpy as np

import audio
import silences as S

TPS = S.TICKS_PER_SECOND
STEP_S = 0.02
NO_AUDIO_DB = -100


def sequence_waveform(data, peak_fn=None):
    """Entry point for `POST /waveform`."""
    peak_fn = peak_fn or (lambda f, s, d: audio.peak_envelope(S.ffmpeg_path(), f, s, d))
    _frame, seq_end, _clips, analysis, _nv, _na = S.prepare_sequence(data)
    duration = seq_end / TPS
    out = np.full(int(np.ceil(duration / STEP_S)) + 1, NO_AUDIO_DB, dtype=np.float32)
    by_file = {}
    for c in analysis:
        by_file.setdefault(c["file"], []).append(c)
    factor = int(round(STEP_S / audio.ENVELOPE_WINDOW_S))
    for file_path, clips in by_file.items():
        base, dur = audio.file_span(file_path, clips, TPS)
        peaks = peak_fn(file_path, base, dur)
        for c in clips:
            e0 = c["inPoint"] / TPS
            m = int((c["end"] - c["start"]) / TPS / STEP_S)
            i0 = int(round((e0 - base) / audio.ENVELOPE_WINDOW_S))
            s0 = int(round(c["start"] / TPS / STEP_S))
            if m <= 0 or i0 >= len(peaks) or s0 >= len(out):
                continue
            seg = peaks[max(0, i0):i0 + m * factor]
            if i0 < 0:
                seg = np.concatenate([np.full(-i0, NO_AUDIO_DB, dtype=np.float32), seg])
            n = len(seg) // factor
            if n == 0:
                continue
            blocks = seg[:n * factor].reshape(n, factor).max(axis=1)
            n = min(n, len(out) - s0)
            out[s0:s0 + n] = np.maximum(out[s0:s0 + n], blocks[:n])
    return {
        "ok": True,
        "step": STEP_S,
        "duration": round(duration, 3),
        "db": [int(v) for v in np.clip(np.round(out), NO_AUDIO_DB, 0)],
    }

"""QuietCut — silence detection and timeline cut planner.

Units: sequence times use Premiere ticks (254016000000 per second) as integers so frame
math never loses precision. User parameters are in seconds (or dB).

Pipeline:
  1. For each audio clip on the selected analysis tracks, FFmpeg (`silencedetect`) scans
     the source span used by the timeline.
  2. Speech spans are mapped to sequence ticks and merged.
  3. Minimum silence, minimum speech, optional Whisper word protection, tight-cut voice
     boundary trimming, and frame alignment are applied.
  4. Builds the list of clip placements ("placements") to reconstruct all video and audio
     tracks ripple-cut on the timeline.
"""

import bisect
import os
import re
import shutil
import subprocess
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import progress

TICKS_PER_SECOND = 254016000000

# Minimum duration FFmpeg considers silence. Kept intentionally short so changing the user's
# minimum-silence setting reuses cached FFmpeg results without re-scanning media.
FFMPEG_SILENCE_S = 0.05

DEFAULT_PARAMS = {
    "thresholdDb": -27.0,
    "minSilence": 0.20,
    "minSpeech": 0.10,
    "padBefore": 0.0,
    "padAfter": 0.0,
}

# When Whisper word protection is enabled, short detected speech islands up to this length
# containing zero recognized words are treated as breaths/clicks and removed.
MAX_NOISE_ISLAND_S = 1.0


class AnalysisError(Exception):
    """User-facing error message suitable for displaying directly in the panel."""


# ---------------------------------------------------------------- FFmpeg

NO_WINDOW = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def run_quiet(cmd, **kwargs):
    """Run subprocess without spawning a console window on Windows; retry once on transient empty failure."""
    kwargs = {"capture_output": True, **NO_WINDOW, **kwargs}
    r = subprocess.run(cmd, **kwargs)
    if r.returncode != 0 and not (r.stderr or "").strip():
        r = subprocess.run(cmd, **kwargs)
    return r


_ffmpeg_path = None


def ffmpeg_path():
    """System `ffmpeg` on PATH if present; otherwise the binary bundled by `imageio-ffmpeg`."""
    global _ffmpeg_path
    if _ffmpeg_path:
        return _ffmpeg_path
    path = shutil.which("ffmpeg")
    if not path:
        try:
            import imageio_ffmpeg

            path = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001
            path = None
    _ffmpeg_path = path
    return path


_ffmpeg_info = None


def ffmpeg_info():
    """Cached FFmpeg path and version banner for `/health`."""
    global _ffmpeg_info
    if _ffmpeg_info is not None:
        return _ffmpeg_info
    path = ffmpeg_path()
    if not path:
        return None
    try:
        out = run_quiet([path, "-version"], text=True, timeout=10).stdout
        first = out.splitlines()[0] if out else ""
    except Exception as e:  # noqa: BLE001
        first = f"execution error: {e}"
    _ffmpeg_info = {"path": path, "version": first}
    return _ffmpeg_info


_RE_START = re.compile(r"silence_start:\s*(-?[\d.]+)")
_RE_END = re.compile(r"silence_end:\s*(-?[\d.]+)")

_cache = {}
_cache_lock = threading.Lock()


def detect_silences(file_path, start_s, duration_s, threshold_db):
    """Return silent intervals within `[start_s, start_s + duration_s]` in seconds relative to `start_s`."""
    try:
        st = os.stat(file_path)
    except OSError:
        raise AnalysisError(f"Source media file not found: {file_path}")
    key = (file_path, st.st_mtime, st.st_size, round(start_s, 4), round(duration_s, 4), float(threshold_db))
    with _cache_lock:
        if key in _cache:
            return _cache[key]

    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        raise AnalysisError("FFmpeg was not found. Re-run the QuietCut installer or start script.")
    cmd = [
        ffmpeg, "-hide_banner", "-nostats",
        "-ss", f"{start_s:.6f}", "-t", f"{duration_s:.6f}",
        "-i", file_path,
        "-map", "0:a:0", "-vn", "-sn", "-dn",
        "-af", f"aformat=channel_layouts=mono,silencedetect=n={threshold_db}dB:d={FFMPEG_SILENCE_S}",
        "-f", "null", "-",
    ]
    proc = run_quiet(cmd, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-3:])
        if not tail:
            tail = f"FFmpeg failed to start (code {proc.returncode:#x}). Please try again."
        raise AnalysisError(f"FFmpeg failed on {os.path.basename(file_path)} (does it have an audio stream?): {tail}")

    silences = []
    current_start = None
    for line in proc.stderr.splitlines():
        m = _RE_START.search(line)
        if m:
            current_start = max(0.0, float(m.group(1)))
            continue
        m = _RE_END.search(line)
        if m and current_start is not None:
            silences.append((current_start, min(float(m.group(1)), duration_s)))
            current_start = None
    if current_start is not None:
        silences.append((current_start, duration_s))

    with _cache_lock:
        _cache[key] = silences
    return silences


# ---------------------------------------------------------------- Interval math

def merge_intervals(intervals):
    """Sort and merge overlapping or touching `(start, end)` intervals."""
    out = []
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [tuple(x) for x in out]


def complement_intervals(intervals, start, end):
    """Gaps inside `[start, end]` not covered by already-merged `intervals`."""
    gaps = []
    cursor = start
    for a, b in intervals:
        if a > cursor:
            gaps.append((cursor, min(a, end)))
        cursor = max(cursor, b)
        if cursor >= end:
            break
    if cursor < end:
        gaps.append((cursor, end))
    return [(a, b) for a, b in gaps if b > a]


def intersect_intervals(xs, ys):
    """Intersection of two already-merged interval lists."""
    out = []
    i = j = 0
    while i < len(xs) and j < len(ys):
        a = max(xs[i][0], ys[j][0])
        b = min(xs[i][1], ys[j][1])
        if a < b:
            out.append((a, b))
        if xs[i][1] < ys[j][1]:
            i += 1
        else:
            j += 1
    return out


def build_speech_spans(raw_speech, coverage, seq_end, frame_ticks, params, protected=()):
    """Apply silence/speech filters, word protection, padding, and frame alignment."""
    s = TICKS_PER_SECOND
    speech = merge_intervals(raw_speech)

    # 1. Silences shorter than minSilence are bridged into surrounding speech.
    bridged = []
    for a, b in speech:
        if bridged and a - bridged[-1][1] < params["minSilence"] * s:
            bridged[-1] = (bridged[-1][0], b)
        else:
            bridged.append((a, b))

    # 2. Brief speech blips (clicks, bumps) shorter than minSpeech are discarded.
    kept = [(a, b) for a, b in bridged if b - a >= params["minSpeech"] * s]

    # 2b. Protected Whisper word bodies are merged back so quiet short words are never lost.
    if protected:
        kept = merge_intervals(list(kept) + list(protected))

    # 3. Padding before and after speech.
    padded = merge_intervals(
        (max(0, a - round(params["padBefore"] * s)), min(seq_end, b + round(params["padAfter"] * s)))
        for a, b in kept
    )

    # 4. Snap to frame boundaries conservatively (floor start, ceil end).
    aligned = merge_intervals(
        ((a // frame_ticks) * frame_ticks, min(seq_end, -(-b // frame_ticks) * frame_ticks))
        for a, b in padded
    )

    # 5. Clamp to regions that actually contain media on the analysis tracks.
    return intersect_intervals(aligned, coverage)


# ---------------------------------------------------------------- Tight cut ("al ras")
#
# Refines each kept speech span's edges against the local voice envelope so cuts land right
# where speech begins and ends without clipping syllables:
#   - Local reference level: 90th percentile of the first/last 1.0 s of the span (capped by
#     the first/last Whisper word peak when available, so quiet words are measured against
#     themselves rather than louder surrounding words).
#   - Onset: walks backward from sustained clear speech (-12 dB from reference) while voiced
#     audio continues (-18 dB full-band or -23 dB in 80–1000 Hz low band, or -30 dB when the
#     first word starts with an unvoiced fricative/affricate). Short isolated mouth clicks
#     (< 40 ms separated by a gap) are skipped, and short attack ramps (<= 20 ms) snap right
#     to the first clear frame.
#   - Offset: walks forward while level stays within 26 dB of reference across <= 80 ms gaps,
#     preserving soft final syllables and stop consonants.
#   - Never trims past a recognized Whisper word core.

ENV_STEP_S = 0.01

TIGHT_CUT = {
    "window_s": 1.0,
    "max_trim_s": 0.3,
    "strong_db": 12.0,
    "onset_db": 18.0,
    "low_band_db": 23.0,
    "fricative_db": 30.0,
    "offset_db": 26.0,
    "offset_low_band_db": None,
    "gap_s": 0.06,
    "offset_gap_s": 0.08,
    "ceil_onset_frame": True,
    "attack_s": 0.02,
    "lead_s": 0.005,
    "syllable_s": 0.04,
}


def voice_edge(total, low_band, db_total, db_low, gap_s, word_core=None, cfg=None, is_onset=False):
    """Find the first 10 ms window belonging to speech near a cut edge, or None to leave untouched."""
    import numpy as np

    cfg = cfg or TIGHT_CUT
    n = len(total)
    v = min(n, int(round(cfg["window_s"] / ENV_STEP_S)))
    if v < 6:
        return None
    ref = float(np.percentile(total[:v], 90))
    if word_core is not None:
        n0, n1 = max(0, word_core[0]), min(n, max(word_core[1], word_core[0] + 1))
        if n0 >= n:
            return None
        ref = min(ref, float(total[n0:n1].max()))
    strong = total >= ref - cfg["strong_db"]
    limit = min(n, int(round(cfg["max_trim_s"] / ENV_STEP_S)))
    k = next((i for i in range(limit) if strong[i] and int(strong[i:i + 5].sum()) >= 3), None)
    if k is None:
        return None
    voiced = total >= ref - db_total
    if db_low is not None and low_band is not None and len(low_band) == n:
        voiced = voiced | (low_band >= float(np.percentile(low_band[:v], 90)) - db_low)
    max_gap = int(round(gap_s / ENV_STEP_S))
    i, gap = k, 0
    for j in range(k - 1, -1, -1):
        if voiced[j]:
            i, gap = j, 0
        else:
            gap += 1
            if gap > max_gap:
                break
    if is_onset and cfg.get("attack_s") is not None:
        c = k
        while c > 0 and voiced[c - 1]:
            c -= 1
        if i < c and int(voiced[i:c].sum()) * ENV_STEP_S < cfg["syllable_s"] - 1e-9:
            i = c  # isolated mouth click before speech
        if word_core is not None and i > word_core[0] + 1:
            return None
        lead = cfg["lead_s"] / ENV_STEP_S
        if i == c and (k - c) * ENV_STEP_S <= cfg["attack_s"] + 1e-9 and (word_core is None or k <= word_core[0] + 1):
            return k - lead
        return i - lead
    if word_core is not None and i > word_core[0] + 1:
        return None
    return i


def starts_with_fricative(text):
    """Whether `text` begins with a gradual unvoiced fricative/affricate or digit/symbol."""
    t = unicodedata.normalize("NFD", (text or "").lower())
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn").lstrip(" ¿¡\"'«([-—…")
    if not t:
        return False
    return not t[0].isalpha() or t[0] in "szfjx" or t[:2] in ("ch", "sh", "th", "ph", "ce", "ci", "ge", "gi")


def sequence_sound_profile(analysis_clips, envelope_fn=None):
    """Return `profile(t0, t1, anchor) -> (total, low_band, tick0)` for sequence tick range `[t0, t1]`."""
    import numpy as np

    s = TICKS_PER_SECOND
    by_file = {}
    for c in analysis_clips:
        by_file.setdefault(c["file"], []).append(c)
    loaded = {}

    def envelopes(file_path):
        if file_path not in loaded:
            if envelope_fn:
                base_s = 0.0
                duration_s = max((c["inPoint"] + c["end"] - c["start"]) / s for c in by_file[file_path])
                total, low = envelope_fn(file_path, base_s, duration_s)
            else:
                import audio

                base_s, duration_s = audio.file_span(file_path, by_file[file_path], s)
                total = audio.rms_envelope(ffmpeg_path(), file_path, base_s, duration_s)
                low = audio.low_band_envelope(ffmpeg_path(), file_path, base_s, duration_s)
            loaded[file_path] = (base_s, total, low if low is not None and len(low) == len(total) else None)
        return loaded[file_path]

    def profile(t0, t1, anchor):
        best = None
        for c in analysis_clips:
            if not (c["start"] <= t0 < c["end"] if anchor == "start" else c["start"] < t1 <= c["end"]):
                continue
            x, y = max(t0, c["start"]), min(t1, c["end"])
            base_s, total, low = envelopes(c["file"])
            i = int(np.ceil(((c["inPoint"] + x - c["start"]) / s - base_s) / ENV_STEP_S - 1e-6))
            j = int(np.floor(((c["inPoint"] + y - c["start"]) / s - base_s) / ENV_STEP_S + 1e-6))
            i, j = max(0, i), min(len(total), j)
            if j - i < 6:
                continue
            tick0 = c["start"] + round((base_s + i * ENV_STEP_S) * s) - c["inPoint"]
            chunk = (total[i:j], low[i:j] if low is not None else None, tick0)
            if best is None:
                best = chunk
            elif len(chunk[0]) == len(best[0]):
                merged_low = None if best[1] is None or chunk[1] is None else np.maximum(best[1], chunk[1])
                best = (np.maximum(best[0], chunk[0]), merged_low, best[2])
        return best

    return profile


def apply_tight_cuts(spans, analysis_clips, frame_ticks, params, envelope_fn=None, words=None):
    """Trim each kept span inward to actual speech onset/offset plus `params` padding."""
    s = TICKS_PER_SECOND
    profile = sequence_sound_profile(analysis_clips, envelope_fn)
    win_ticks = round(TIGHT_CUT["window_s"] * s)
    step_ticks = round(ENV_STEP_S * s)
    pad_before, pad_after = round(params["padBefore"] * s), round(params["padAfter"] * s)
    cores = sorted(
        (w["coreStart"], w["coreEnd"], w.get("text", ""))
        for w in (words or ())
        if "coreStart" in w and w["coreEnd"] > w["coreStart"]
    )
    core_starts = [x[0] for x in cores]
    out = []
    for a, b in spans:
        x, y = a, b
        first_w = last_w = None
        if words is not None:
            inside = [
                w for w in cores[bisect.bisect_left(core_starts, a - win_ticks):bisect.bisect_left(core_starts, b)]
                if w[1] > a
            ]
            if not inside:
                out.append((a, b))
                continue
            first_w, last_w = inside[0], max(inside, key=lambda w: w[1])
        chunk = profile(a, min(b, a + win_ticks), "start")
        if chunk:
            total, low, tick0 = chunk
            core = first_w and ((first_w[0] - tick0) // step_ticks, -(-(first_w[1] - tick0) // step_ticks))
            db_key = "fricative_db" if first_w and starts_with_fricative(first_w[2]) else "onset_db"
            i = voice_edge(total, low, TIGHT_CUT[db_key], TIGHT_CUT["low_band_db"], TIGHT_CUT["gap_s"], core, is_onset=True)
            if i is not None:
                voice_at = tick0 + round(i * step_ticks) - pad_before
                x = max(a, (-(-voice_at // frame_ticks) if TIGHT_CUT["ceil_onset_frame"] else voice_at // frame_ticks) * frame_ticks)
        chunk = profile(max(a, b - win_ticks), b, "end")
        if chunk:
            total, low, tick0 = chunk
            n = len(total)
            core = last_w and (n - (-(-(last_w[1] - tick0) // step_ticks)), n - (last_w[0] - tick0) // step_ticks)
            i = voice_edge(
                total[::-1],
                low[::-1] if low is not None else None,
                TIGHT_CUT["offset_db"],
                TIGHT_CUT["offset_low_band_db"],
                TIGHT_CUT["offset_gap_s"],
                core,
            )
            if i is not None:
                y = min(b, -(-(tick0 + (n - i) * step_ticks + pad_after) // frame_ticks) * frame_ticks)
        out.append((x, y) if y - x >= frame_ticks else (a, b))
    return out


# ---------------------------------------------------------------- Planning

def _to_int(value, name):
    try:
        return int(str(value))
    except (TypeError, ValueError):
        raise AnalysisError(f"Invalid integer value for {name}: {value!r}")


def _normalize_clips(clips):
    out = []
    for c in clips:
        out.append({
            "id": str(c["id"]),
            "type": c["type"],
            "track": int(c["track"]),
            "file": c.get("file") or None,
            "name": c.get("name") or c.get("file") or str(c["id"]),
            "start": _to_int(c["start"], "start"),
            "end": _to_int(c["end"], "end"),
            "inPoint": _to_int(c["inPoint"], "inPoint"),
            "speed": float(c.get("speed", 1) or 1),
        })
    return out


def _validate_clips(clips):
    issues = []
    for c in clips:
        if not c["file"]:
            issues.append(f"\"{c['name']}\" ({c['type']} {c['track'] + 1}) has no source file (graphic, title, or nested sequence)")
        elif abs(c["speed"] - 1) > 1e-6:
            issues.append(f"\"{c['name']}\" ({c['type']} {c['track'] + 1}) has playback speed {c['speed']:g}x")
    if issues:
        raise AnalysisError(
            "Unsupported clips found on timeline (remove or render & replace them before analyzing):\n- "
            + "\n- ".join(issues)
        )


def _pair_av_clips(clips):
    """Pair each video clip with its linked audio clip (matching source file, timeline bounds, and in-point)."""
    audios = [c for c in clips if c["type"] == "audio"]
    used = set()
    pairs = []
    for v in (c for c in clips if c["type"] == "video"):
        match = None
        for a in audios:
            if a["id"] in used:
                continue
            if (a["file"], a["start"], a["end"], a["inPoint"]) == (v["file"], v["start"], v["end"], v["inPoint"]):
                match = a
                break
        if match:
            used.add(match["id"])
        pairs.append((v, match))
    for a in audios:
        if a["id"] not in used:
            pairs.append((None, a))
    return pairs


# ---- Single-pass scan per source file

MAX_GAP_PER_CLIP_S = 4.0
REMEMBERED_SPANS = 64
CLIP_EDGE_S = 0.0005
_scanned_spans = {}  # (file, mtime, size, threshold_db) -> [(from_s, to_s, silences_in_file_time)]


def _file_key(file_path, threshold_db):
    try:
        st = os.stat(file_path)
    except OSError:
        raise AnalysisError(f"Source media file not found: {file_path}")
    return (file_path, st.st_mtime, st.st_size, float(threshold_db))


def _slice_silences(silences, from_s, to_s):
    out = []
    for a, b in silences:
        x, y = max(a, from_s), min(b, to_s)
        if y - x >= FFMPEG_SILENCE_S - 1e-6:
            out.append((x - from_s, y - from_s))
    return out


def span_silences(file_path, from_s, to_s, threshold_db, detector=None, remember=True):
    """Silences in `[from_s, to_s]` relative to `from_s`, reusing any broader already-scanned span."""
    key = _file_key(file_path, threshold_db)
    with _cache_lock:
        for a, b, sil in _scanned_spans.get(key, ()):
            if a <= from_s + 1e-6 and b >= to_s - 1e-6:
                return _slice_silences(sil, from_s, to_s)
    rel = (detector or detect_silences)(file_path, from_s, to_s - from_s, threshold_db)
    if remember:
        with _cache_lock:
            entries = _scanned_spans.setdefault(key, [])
            entries.append((from_s, to_s, [(from_s + x, from_s + y) for x, y in rel]))
            del entries[:-REMEMBERED_SPANS]
    return rel


def analyze_speech(analysis_clips, threshold_db, workers=4, detector=None):
    """Detect raw speech intervals (in sequence ticks) across `analysis_clips`."""
    s = TICKS_PER_SECOND
    by_file = {}
    for c in analysis_clips:
        by_file.setdefault(c["file"], []).append(c)

    def clip_range(c):
        return c["inPoint"] / s, (c["inPoint"] + c["end"] - c["start"]) / s

    def preload_file(item):
        file_path, clips = item
        if len(clips) < 3:
            return
        lo, hi = min(clip_range(c)[0] for c in clips), max(clip_range(c)[1] for c in clips)
        used = sum(b - a for a, b in merge_intervals(clip_range(c) for c in clips))
        if (hi - lo) - used <= MAX_GAP_PER_CLIP_S * len(clips):
            span_silences(file_path, lo, hi, threshold_db, detector)

    def scan_clip(c):
        e0, e1 = clip_range(c)
        silences = span_silences(c["file"], e0, e1, threshold_db, detector, remember=len(by_file[c["file"]]) < 3)
        silences = [(0.0 if a < CLIP_EDGE_S else a, e1 - e0 if b > e1 - e0 - CLIP_EDGE_S else b) for a, b in silences]
        speech_rel = complement_intervals(merge_intervals(silences), 0.0, e1 - e0)
        return [(c["start"] + round(a * s), c["start"] + round(b * s)) for a, b in speech_rel]

    speech = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(preload_file, by_file.items()))
        for spans in pool.map(scan_clip, analysis_clips):
            speech.extend(spans)
    return speech


def protected_word_spans(analysis_clips, words_fn=None, words=None, language=None):
    """Return `(start_tick, end_tick)` word bodies from Whisper so quiet words are never cut."""
    if words is None:
        import words as W

        if words_fn is not None:
            words, _ = words_fn(analysis_clips)
        else:
            words, _ = W.sequence_words(analysis_clips, language=language)
    return [
        (w.get("bodyStart", w["coreStart"]), w.get("bodyEnd", w["coreEnd"]))
        for w in words
        if "coreStart" in w and w["coreEnd"] > w["coreStart"]
    ]


BASE_ONSET_PAD_S = 0.010


def _span_params(params, tight_active):
    return dict(params, padBefore=max(params["padBefore"], BASE_ONSET_PAD_S)) if tight_active else params


def _use_tight_cut(data, detector, envelope_fn):
    return data.get("tightCut", True) is not False and (detector is None or envelope_fn is not None)


def _saved_spans(data, seq_end):
    saved = []
    for pair in data.get("saved") or []:
        try:
            a, b = max(0, int(pair[0])), min(seq_end, int(pair[1]))
        except (TypeError, ValueError, IndexError):
            continue
        if b > a:
            saved.append((a, b))
    return merge_intervals(saved)


def plan_cuts(data, detector=None, words_fn=None, envelope_fn=None):
    """Entry point for `POST /silences`."""
    params = dict(DEFAULT_PARAMS)
    params.update({k: float(v) for k, v in (data.get("params") or {}).items() if k in params})
    frame_ticks, seq_end, clips, analysis, n_video_tracks, n_audio_tracks = prepare_sequence(data)

    progress.set_status("Scanning audio levels…")
    speech = (detector or analyze_speech)(analysis, params["thresholdDb"])
    coverage = merge_intervals((c["start"], c["end"]) for c in analysis)
    words = None
    language = data.get("language")
    if data.get("protectWords"):
        import words as W

        if words_fn is not None:
            words, _ = words_fn(analysis)
        else:
            words, _ = W.sequence_words(analysis, language=language)
    protected = protected_word_spans(analysis, words=words, language=language) if words is not None else []
    tight = _use_tight_cut(data, detector, envelope_fn)
    sp = _span_params(params, tight)
    spans = build_speech_spans(speech, coverage, seq_end, frame_ticks, sp, protected)
    if protected:
        spans = [
            (a, b) for a, b in spans
            if b - a > MAX_NOISE_ISLAND_S * TICKS_PER_SECOND or any(x < b and y > a for x, y in protected)
        ] or spans
    unprotected = build_speech_spans(speech, coverage, seq_end, frame_ticks, sp) if protected else spans
    rescued = sum(
        1 for a, b in protected
        if sum(y - x for x, y in intersect_intervals([(a, b)], unprotected)) < 0.9 * (b - a)
    )
    if not spans:
        raise AnalysisError("No speech detected with these settings. Try lowering the threshold (e.g. -45 dB).")
    trimmed_ticks = 0
    if tight:
        progress.set_status("Refining voice boundaries…")
        before = sum(b - a for a, b in spans)
        spans = apply_tight_cuts(spans, analysis, frame_ticks, params, envelope_fn, words)
        trimmed_ticks = before - sum(b - a for a, b in spans)
    spans = _with_outside_scope(spans, data, seq_end, frame_ticks)
    saved = _saved_spans(data, seq_end)
    if saved:
        spans = merge_intervals(list(spans) + saved)
    silences = complement_intervals(spans, 0, seq_end)
    placements, warnings = build_placements(clips, spans, n_video_tracks, n_audio_tracks)

    removed_total = sum(b - a for a, b in silences)
    return {
        "ok": True,
        "speechSpans": [[str(a), str(b)] for a, b in spans],
        "silences": [[str(a), str(b)] for a, b in silences],
        "summary": {
            "cuts": len(silences),
            "removedSeconds": round(removed_total / TICKS_PER_SECOND, 3),
            "originalDuration": round(seq_end / TICKS_PER_SECOND, 3),
            "newDuration": round((seq_end - removed_total) / TICKS_PER_SECOND, 3),
            "spans": len(spans),
            "placements": len(placements),
            "protectedWords": len(protected),
            "rescuedWords": rescued,
            "tightTrimmedSeconds": round(trimmed_ticks / TICKS_PER_SECOND, 3),
            "saved": len(saved),
        },
        "params": params,
        "placements": placements,
        "warnings": warnings,
    }


def prepare_sequence(data):
    """Validate sequence payload and return `(frame_ticks, seq_end, clips, analysis_clips, n_video, n_audio)`."""
    frame_ticks = _to_int(data["ticksPerFrame"], "ticksPerFrame")
    seq_end = _to_int(data["sequenceEnd"], "sequenceEnd")
    analysis_tracks = {int(x) for x in data.get("analysisTracks") or [0]}
    clips = _normalize_clips(data.get("clips") or [])
    if not clips:
        raise AnalysisError("The active sequence has no clips.")
    _validate_clips(clips)
    analysis = [c for c in clips if c["type"] == "audio" and c["track"] in analysis_tracks]
    if not analysis:
        raise AnalysisError("No audio clips found on the tracks selected for analysis.")
    scope = parse_scope(data, seq_end, frame_ticks)
    if scope is not None:
        analysis = [
            dict(c, start=x, end=y, inPoint=c["inPoint"] + (x - c["start"]))
            for c in analysis
            for a, b in scope
            for x, y in [(max(a, c["start"]), min(b, c["end"]))]
            if y > x
        ]
        if not analysis:
            raise AnalysisError("No audio found within the selected range on the analysis tracks.")
    return frame_ticks, seq_end, clips, analysis, int(data.get("videoTracks", 0)), int(data.get("audioTracks", 0))


def parse_scope(data, seq_end, frame_ticks=1):
    """Return merged frame-aligned scope spans, or None for full sequence."""
    raw = data.get("scope")
    if not raw:
        return None
    spans = merge_intervals(
        (
            max(0, (_to_int(a, "scope") // frame_ticks) * frame_ticks),
            min(seq_end, -(-_to_int(b, "scope") // frame_ticks) * frame_ticks),
        )
        for a, b in raw
    )
    if not spans:
        raise AnalysisError("Selected range is empty. Select clips or set In/Out points on the timeline.")
    return spans


def _outside_scope(data, seq_end, frame_ticks=1):
    scope = parse_scope(data, seq_end, frame_ticks)
    return [] if scope is None else complement_intervals(scope, 0, seq_end)


def _with_outside_scope(spans, data, seq_end, frame_ticks=1):
    outside = _outside_scope(data, seq_end, frame_ticks)
    return merge_intervals(list(spans) + outside) if outside else spans


def restore_sequence(data):
    """Entry point for `POST /restore`: rebuild full `[0, seq_end]` placements from backup sequence."""
    seq_end = _to_int(data["sequenceEnd"], "sequenceEnd")
    clips = _normalize_clips(data.get("clips") or [])
    if not clips:
        raise AnalysisError("Backup sequence has no clips.")
    _validate_clips(clips)
    placements, warnings = build_placements(
        clips, [(0, seq_end)], int(data.get("videoTracks", 0)), int(data.get("audioTracks", 0))
    )
    return {"ok": True, "placements": placements, "warnings": warnings}


def build_placements(clips, spans, n_video_tracks, n_audio_tracks):
    """Build ripple-cut timeline placements keeping `spans` back-to-back starting at tick 0."""
    destinations = []
    removed = 0
    cursor = 0
    for a, b in spans:
        removed += a - cursor
        destinations.append(a - removed)
        cursor = b

    placements = []
    warnings = []
    for video, audio in _pair_av_clips(clips):
        base = video or audio
        if video and not audio:
            audio_track = n_audio_tracks
            warnings.append(
                f"\"{base['name']}\" (video {video['track'] + 1}) has no linked audio: "
                "keeping only existing timeline audio tracks."
            )
        else:
            audio_track = audio["track"]
        if audio and not video:
            video_track = n_video_tracks
        else:
            video_track = video["track"]
        for (a, b), dest in zip(spans, destinations):
            x, y = max(a, base["start"]), min(b, base["end"])
            if x >= y:
                continue
            placements.append({
                "videoClip": video["id"] if video else None,
                "audioClip": audio["id"] if audio else None,
                "file": base["file"],
                "inPoint": str(base["inPoint"] + (x - base["start"])),
                "outPoint": str(base["inPoint"] + (y - base["start"])),
                "dest": str(dest + (x - a)),
                "videoTrack": video_track,
                "audioTrack": audio_track,
            })
    placements.sort(key=lambda g: (int(g["dest"]), g["videoTrack"], g["audioTrack"]))
    return placements, warnings

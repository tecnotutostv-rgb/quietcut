"""QuietCut — acoustic word cores, bodies, and sequence-to-clip mapping."""

from concurrent.futures import ThreadPoolExecutor

import audio
import silences as S
import transcription as T

TPS = S.TICKS_PER_SECOND
CLIP_EDGE_S = 0.3
BODY_CFG = {"drop_db": 25.0, "above_floor_db": 15.0, "gap_s": 0.12, "before_s": 0.05, "after_s": 0.20}


def word_body(env, base_s, core, start, end, e0, e1, floor_db, prev_core_end):
    """Expand a word's core outward across soft syllables while level stays above floor."""
    import numpy as np

    drop_db, above_floor_db, gap_s, before_s, after_s = (
        BODY_CFG[k] for k in ("drop_db", "above_floor_db", "gap_s", "before_s", "after_s")
    )
    step = audio.ENVELOPE_WINDOW_S
    n = len(env)
    if n == 0:
        return core
    i_n0 = min(n - 1, max(0, int((core[0] - base_s) / step)))
    i_n1 = min(n, max(i_n0 + 1, int(np.ceil((core[1] - base_s) / step))))
    threshold = max(float(env[i_n0:i_n1].max()) - drop_db, floor_db + above_floor_db)
    lim0 = max(0, int(np.floor((max(start - before_s, e0, prev_core_end) - base_s) / step)))
    lim1 = min(n - 1, int(np.ceil((min(end + after_s, e1) - base_s) / step)) - 1)
    max_gap = max(1, int(round(gap_s / step)))

    def extend(from_i, step_i, limit):
        last, gap, i = from_i, 0, from_i + step_i
        while (i >= limit if step_i < 0 else i <= limit):
            if env[i] >= threshold:
                last, gap = i, 0
            else:
                gap += 1
                if gap > max_gap:
                    break
            i += step_i
        return last

    i0 = extend(i_n0, -1, lim0) if i_n0 > lim0 else i_n0
    i1 = extend(i_n1 - 1, 1, lim1) if i_n1 - 1 < lim1 else i_n1 - 1
    return (min(core[0], base_s + i0 * step), max(core[1], base_s + (i1 + 1) * step))


def analyze_word_acoustics(env, base_s, src_words, e0, e1):
    """Measure real audio pauses, cut points, core, and full audible body for each word."""
    import numpy as np

    step = audio.ENVELOPE_WINDOW_S
    n = len(env)
    if n == 0:
        return [(0.0, s, s, s, f, s, f) for s, f in src_words]
    smooth = np.convolve(env, np.ones(3) / 3, mode="same")

    def idx(t):
        return min(n - 1, max(0, int(round((t - base_s) / step))))

    def span(a, b):
        i, j = idx(a), idx(b)
        return (i, j) if j > i else (i, min(n, i + 1))

    i_e0, i_e1 = span(e0, e1)
    floor_db = float(np.percentile(env[i_e0:i_e1], 10)) if i_e1 > i_e0 else float(env.min())
    out = []
    prev_core_end = e0
    for k, (start, end) in enumerate(src_words):
        prev_start = src_words[k - 1][0] if k else e0
        core = word_core(env, base_s, start, end, e0, e1)
        i0, i1 = span(max(e0, start - 1.5), min(e1, start + 1.5))
        ref = float(np.percentile(env[i0:i1], 90))
        threshold = ref - 20.0
        a, b = span(max(prev_start + 0.05, start - 0.30, e0), min(start + 0.15, max(start + 0.02, end - 0.02), e1))
        below = env[a:b] < threshold
        best = cur = 0
        for v in below:
            cur = cur + 1 if v else 0
            best = max(best, cur)
        pause = best * step
        limit = min(start + 0.05, e1, core[0])
        a, b = span(min(max(prev_start + 0.05, start - 0.25, e0, prev_core_end), limit), limit)
        early = base_s + (a + int(np.argmin(smooth[a:b]))) * step
        a, b = span(max(prev_start + 0.05, start - 0.10, e0, prev_core_end), min(start + 0.15, max(start + 0.02, end - 0.02), e1))
        win = smooth[a:b]
        late = base_s + (a + int(np.flatnonzero(win <= win.min() + 3.0)[0])) * step
        body = word_body(env, base_s, core, start, end, e0, e1, floor_db, prev_core_end)
        out.append((pause, early, late) + core + body)
        prev_core_end = max(prev_core_end, core[1])
    return out


def word_core(env, base_s, start, end, e0, e1, drop_db=10.0, max_s=1.0, gap_s=0.12):
    """Continuous loud core around the word's peak, excluding stretched pauses."""
    import numpy as np

    step = audio.ENVELOPE_WINDOW_S
    a = max(0, int((max(start, e0) - base_s) / step))
    b = min(len(env), int(np.ceil((min(end, e1) - base_s) / step)))
    if b - a < 2:
        return (max(start, e0), min(end, e1))
    seg = env[a:b]
    strong = seg >= seg.max() - drop_db
    peak = int(np.argmax(seg))
    max_gap = max(1, int(round(gap_s / step)))

    def extend(from_i, step_i):
        last, gap, i = from_i, 0, from_i + step_i
        while 0 <= i < len(seg):
            if strong[i]:
                last, gap = i, 0
            else:
                gap += 1
                if gap > max_gap:
                    break
            i += step_i
        return last

    i0, i1 = extend(peak, -1), extend(peak, 1)
    c_start = base_s + (a + i0) * step
    c_end = base_s + (a + i1 + 1) * step
    if c_end - c_start > max_s:
        center = base_s + (a + peak + 0.5) * step
        c_start = max(c_start, min(center - max_s / 2, c_end - max_s))
        c_end = c_start + max_s
    return (c_start, c_end)


def sequence_words(analysis_clips, transcriber=None, envelope_fn=None, language=None):
    """Map transcribed words of source files onto timeline clips in sequence ticks."""
    if transcriber is None:
        transcriber = lambda f, s, d: T.transcribe(S.ffmpeg_path(), f, s, d, language=language)  # noqa: E731
        envelope_fn = envelope_fn or (lambda f, s, d: audio.rms_envelope(S.ffmpeg_path(), f, s, d))
    by_file = {}
    for c in analysis_clips:
        by_file.setdefault(c["file"], []).append(c)

    def process_file(item):
        file_path, clips = item
        start_s, duration_s = audio.file_span(file_path, clips, TPS)
        words, from_cache = transcriber(file_path, start_s, duration_s)
        env = envelope_fn(file_path, start_s, duration_s) if envelope_fn else None
        return file_path, clips, start_s, duration_s, words, from_cache, env

    out = []
    stats = {"files": 0, "transcribedSeconds": 0.0, "fromCache": 0}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for _file_path, clips, base_s, duration_s, words, from_cache, env in pool.map(process_file, by_file.items()):
            stats["files"] += 1
            stats["transcribedSeconds"] += duration_s
            stats["fromCache"] += 1 if from_cache else 0
            ranges = [(c["inPoint"] / TPS, c["inPoint"] / TPS + (c["end"] - c["start"]) / TPS) for c in clips]
            assigned = {k: [] for k in range(len(clips))}
            for w in words:
                s0, s1 = base_s + w["start"], base_s + w["end"]
                overlaps = [max(0.0, min(s1, r1) - max(s0, r0)) for r0, r1 in ranges]
                k = max(range(len(clips)), key=lambda x: overlaps[x]) if clips else None
                if k is not None and overlaps[k] >= min(0.04, max(0.0, s1 - s0) / 2) and (overlaps[k] > 0 or s0 == s1):
                    assigned[k].append(w)
            for kc, c in enumerate(clips):
                e0, e1 = ranges[kc]
                inside = assigned[kc]
                acoustics = (
                    analyze_word_acoustics(env, base_s, [(base_s + w["start"], base_s + w["end"]) for w in inside], e0, e1)
                    if env is not None else None
                )
                to_ticks = lambda sec: c["start"] + round((min(max(sec, e0), e1) - e0) * TPS)  # noqa: E731
                for k, w in enumerate(inside):
                    src0 = base_s + w["start"]
                    src1 = base_s + w["end"]
                    t0 = to_ticks(src0)
                    item = {"text": w["text"], "start": t0, "end": max(to_ticks(src1), t0), "clip": c["id"]}
                    if acoustics:
                        pause, early, late, core0, core1, body0, body1 = acoustics[k]
                        if k == 0 and src0 - e0 <= CLIP_EDGE_S:
                            early = late = e0
                        item.update(
                            pause=pause,
                            earlySilence=to_ticks(early),
                            lateSilence=to_ticks(late),
                            coreStart=to_ticks(core0),
                            coreEnd=to_ticks(core1),
                            bodyStart=to_ticks(body0),
                            bodyEnd=to_ticks(body1),
                        )
                    out.append(item)
    out.sort(key=lambda w: (w["start"], w["end"]))
    for i, w in enumerate(out):
        w["id"] = i
    stats["transcribedSeconds"] = round(stats["transcribedSeconds"], 1)
    return out, stats

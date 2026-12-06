"""QuietCut — automatic silence threshold suggestion using Whisper word protection."""

from concurrent.futures import ThreadPoolExecutor

import silences as S
import words as W

COARSE_DBS = list(range(-46, -12, 4))
MAX_RESCUED_FRACTION = 0.01


def suggest_threshold(data, detector=None, words_fn=None):
    """Entry point for `POST /silences/auto`.

    Tests candidate thresholds against the real silence planner and picks the highest
    threshold where Whisper word protection has to rescue at most 1% of words (minimum 2).
    """
    _frame, _end, _clips, analysis, _nv, _na = S.prepare_sequence(data)
    params = dict(S.DEFAULT_PARAMS)
    params.update({k: float(v) for k, v in (data.get("params") or {}).items() if k in params})
    language = data.get("language")
    words_result = words_fn(analysis) if words_fn is not None else W.sequence_words(analysis, language=language)
    cached_words = lambda _an: words_result  # noqa: E731

    results = {}

    def evaluate(db):
        if db not in results:
            r = S.plan_cuts(
                dict(data, params=dict(params, thresholdDb=db), protectWords=True),
                detector=detector,
                words_fn=cached_words,
            )
            results[db] = {
                "threshold": db,
                "rescuedWords": r["summary"]["rescuedWords"],
                "seconds": r["summary"]["removedSeconds"],
                "cuts": r["summary"]["cuts"],
            }
        return results[db]

    if detector is None:
        cur_db = float(params["thresholdDb"])
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(lambda db: S.analyze_speech(analysis, float(db)), [db for db in COARSE_DBS if db != cur_db]))

    n_words = len([w for w in words_result[0] if "coreStart" in w]) or len(words_result[0])
    limit = max(2, int(round(MAX_RESCUED_FRACTION * n_words)))
    valid = [db for db in COARSE_DBS if evaluate(db)["rescuedWords"] <= limit]
    best = max(valid) if valid else min(COARSE_DBS)
    for db in range(best + 1, best + 4):
        if evaluate(db)["rescuedWords"] <= limit:
            best = db
        else:
            break
    chosen = results[best]
    return {
        "ok": True,
        "threshold": best,
        "words": n_words,
        "limit": limit,
        "rescuedWords": chosen["rescuedWords"],
        "estimatedSeconds": chosen["seconds"],
        "cuts": chosen["cuts"],
        "table": [results[db] for db in sorted(results)],
    }

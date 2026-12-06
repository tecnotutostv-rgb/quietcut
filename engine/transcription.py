"""QuietCut — optional local Whisper transcription for word-level silence protection.

Selects backend automatically:
  - Windows/Linux with NVIDIA GPU → faster-whisper on CUDA (float16)
  - Windows/Linux CPU             → faster-whisper on CPU (int8)
  - macOS Apple Silicon           → mlx-whisper (GPU)

Models download on first use into `models/` inside the project folder.
"""

import glob
import hashlib
import json
import os
import platform
import sys
import threading
import time

import progress
from audio import ENVELOPE_WINDOW_S, SAMPLE_RATE, compute_peak_envelope, extract_audio, save_envelopes
from silences import run_quiet

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(ROOT_DIR, "models")
CACHE_DIR = os.path.join(ROOT_DIR, "cache", "transcriptions")

os.environ.setdefault("HF_HOME", os.path.join(MODELS_DIR, "hf"))
os.environ.setdefault("HF_HUB_CACHE", os.path.join(MODELS_DIR, "hf", "hub"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

try:
    import truststore

    truststore.inject_into_ssl()
except ImportError:
    pass

FASTER_MODEL = "large-v3-turbo"
MLX_MODEL = "mlx-community/whisper-large-v3-turbo"

INITIAL_PROMPTS = {
    "es": "Transcripción literal, con vacilaciones, frases cortadas y muletillas.",
    "en": "Verbatim transcription, including hesitations, pauses, and cut-off words.",
}


class TranscriptionError(Exception):
    """User-facing error message suitable for displaying directly in the panel."""


# ---------------------------------------------------------------- Hardware detection

def _is_apple_silicon():
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _setup_nvidia_dlls():
    if sys.platform != "win32":
        return
    import site

    bases = site.getsitepackages() + [site.getusersitepackages()]
    for base in bases:
        for folder in glob.glob(os.path.join(base, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(folder)
            except (OSError, AttributeError):
                pass
            os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")


def detect_backend():
    """Return Whisper backend descriptor (`backend` is None if Whisper is not installed)."""
    if _is_apple_silicon():
        try:
            import mlx_whisper  # noqa: F401

            return {"backend": "mlx", "device": "gpu", "description": "Apple Silicon (MLX)"}
        except ImportError:
            return {
                "backend": None,
                "description": "Whisper not installed (optional): run install.command with Whisper to enable Protect Words.",
            }
    try:
        _setup_nvidia_dlls()
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return {
                "backend": "faster",
                "device": "cuda",
                "computeType": "float16",
                "description": "GPU " + (_gpu_name() or "NVIDIA"),
            }
        return {
            "backend": "faster",
            "device": "cpu",
            "computeType": "int8",
            "description": "CPU (" + (platform.processor() or platform.machine()) + ")",
        }
    except ImportError:
        return {
            "backend": None,
            "description": "Whisper not installed (optional): run install.bat with Whisper to enable Protect Words.",
        }


def _gpu_name():
    try:
        r = run_quiet(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True, timeout=10)
        return r.stdout.strip().splitlines()[0]
    except Exception:  # noqa: BLE001
        return ""


_backend = None
_model = None
_model_lock = threading.Lock()


def backend_info():
    global _backend
    if _backend is None:
        _backend = detect_backend()
    return _backend


def is_model_downloaded():
    if backend_info()["backend"] is None:
        return False
    pattern = "models--mlx-community--whisper-large-v3-turbo" if backend_info()["backend"] == "mlx" else "*large-v3-turbo*"
    return bool(glob.glob(os.path.join(os.environ["HF_HUB_CACHE"], pattern)))


def _download(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as ex:  # noqa: BLE001
        raise TranscriptionError(
            "Could not download Whisper model (~1.6 GB). Check your internet connection. Detail: "
            + str(ex).splitlines()[0]
        )


def _load_model():
    global _model
    if _model is not None:
        return _model
    info = backend_info()
    if info["backend"] == "faster":
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model

        path = _download(download_model, FASTER_MODEL, cache_dir=os.environ["HF_HUB_CACHE"])
        try:
            _model = WhisperModel(path, device=info["device"], compute_type=info["computeType"])
        except Exception as ex:  # noqa: BLE001
            if info["device"] != "cuda":
                raise
            print(f"[engine] CUDA unavailable ({ex}); falling back to CPU.")
            info.update({"device": "cpu", "computeType": "int8", "description": "CPU (CUDA fallback)"})
            _model = WhisperModel(path, device="cpu", compute_type="int8")
    elif info["backend"] == "mlx":
        from huggingface_hub import snapshot_download

        _model = _download(snapshot_download, MLX_MODEL)
    else:
        raise TranscriptionError(info["description"])
    return _model


def _release_mlx():
    try:
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder
    except ImportError:
        return
    ModelHolder.model = None
    ModelHolder.model_path = None
    import gc

    gc.collect()
    clear_fn = getattr(mx, "clear_cache", None) or getattr(getattr(mx, "metal", None), "clear_cache", None)
    if clear_fn:
        clear_fn()


def _low_vram_warning():
    if backend_info().get("device") != "cuda":
        return ""
    try:
        r = run_quiet(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            text=True,
            timeout=5,
        )
        used, total = (int(x) for x in r.stdout.strip().splitlines()[0].split(","))
    except Exception:  # noqa: BLE001
        return ""
    if total - used >= 2600:
        return ""
    print(f"[engine] low free VRAM: {used}/{total} MB in use before loading Whisper")
    return " · GPU memory is nearly full, transcription may run slower"


# ---------------------------------------------------------------- Span-anchored transcription

TRANSCRIPTION_MODE = os.environ.get("QUIETCUT_TRANSCRIPTION", "spans")
TIMING_VERSION = "spans-1" if TRANSCRIPTION_MODE == "spans" else ""
SPAN_MERGE_GAP_S = 0.15
SPAN_MAX_S = 25.0
SPAN_PAD_S = 0.3
MIN_STRETCH_TRIM_S = 0.15


def _normalize_lang(language):
    if not language or language == "auto":
        return None
    return str(language).strip().lower()


def _cache_key(file_path, start_s, duration_s, language):
    st = os.stat(file_path)
    info = backend_info()
    model_name = MLX_MODEL if info["backend"] == "mlx" else FASTER_MODEL
    lang = _normalize_lang(language) or "auto"
    payload = [file_path, st.st_mtime, st.st_size, round(start_s, 3), round(duration_s, 3), model_name, lang, TIMING_VERSION]
    return hashlib.sha1(json.dumps(payload).encode("utf-8")).hexdigest()


def voice_thresholds(peaks):
    """Return `(speech_threshold_db, silence_threshold_db)` from 10 ms peak dB array."""
    import numpy as np

    if len(peaks) == 0:
        return -35.0, -45.0
    noise, speech = float(np.percentile(peaks, 10)), float(np.percentile(peaks, 95))
    threshold = min(-20.0, max(-55.0, (noise + speech) / 2))
    return threshold, (noise + threshold) / 2


def speech_chunks(peaks, duration_s):
    """Split audio into voiced `[start_s, end_s]` chunks <= 25 s so Whisper timestamps stay anchored."""
    import numpy as np

    threshold, _ = voice_thresholds(peaks)
    active = np.asarray(peaks) > threshold
    step = ENVELOPE_WINDOW_S
    runs, start = [], None
    for i, flag in enumerate(active.tolist() + [False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            runs.append((start * step, i * step))
            start = None

    grouped = []
    for a, b in runs:
        if grouped and a - grouped[-1][-1][1] < SPAN_MERGE_GAP_S:
            grouped[-1].append((a, b))
        else:
            grouped.append([(a, b)])

    def split_long(group):
        if group[-1][1] - group[0][0] <= SPAN_MAX_S or len(group) < 2:
            return [group]
        k = max(range(1, len(group)), key=lambda j: group[j][0] - group[j - 1][1])
        return split_long(group[:k]) + split_long(group[k:])

    spans = [(g[0][0], g[-1][1]) for group in grouped for g in split_long(group)]
    out = []
    for i, (a, b) in enumerate(spans):
        left = (spans[i - 1][1] + a) / 2 if i else 0.0
        right = (b + spans[i + 1][0]) / 2 if i + 1 < len(spans) else duration_s
        out.append((max(left, a - SPAN_PAD_S), min(right, b + SPAN_PAD_S)))
    return out


def trim_words_to_sound(words, peaks):
    """Trim Whisper word timestamps that stretch into surrounding silence."""
    import numpy as np

    _, silence_db = voice_thresholds(peaks)
    audible = np.asarray(peaks) > silence_db
    n = len(audible)
    for w in words:
        i0, i1 = int(w["start"] / ENVELOPE_WINDOW_S), min(n, int(np.ceil(w["end"] / ENVELOPE_WINDOW_S)))
        idx = np.flatnonzero(audible[i0:i1]) if i1 > i0 else []
        if len(idx) == 0:
            continue
        a, b = (i0 + idx[0]) * ENVELOPE_WINDOW_S, (i0 + idx[-1] + 1) * ENVELOPE_WINDOW_S
        if a - w["start"] > MIN_STRETCH_TRIM_S:
            w["start"] = round(a, 3)
        if w["end"] - b > MIN_STRETCH_TRIM_S:
            w["end"] = round(b, 3)
    return words


def _detect_language(model, samples, spans):
    """Detect language once from the longest speech chunk when `language` is auto."""
    import numpy as np

    if not spans:
        return None
    best = max(spans, key=lambda ab: ab[1] - ab[0])
    probe = samples[int(best[0] * SAMPLE_RATE):int(min(best[1], best[0] + 25.0) * SAMPLE_RATE)]
    if len(probe) < SAMPLE_RATE // 2:
        probe = np.asarray(samples[:SAMPLE_RATE * 25], dtype=np.float32)
    info = backend_info()
    try:
        if info["backend"] == "faster":
            _segs, meta = model.transcribe(probe, word_timestamps=False, vad_filter=True, temperature=TEMPERATURE)
            return getattr(meta, "language", None)
        if info["backend"] == "mlx":
            import mlx_whisper

            r = mlx_whisper.transcribe(probe, path_or_hf_repo=model, word_timestamps=False, temperature=TEMPERATURE)
            return r.get("language")
    except Exception:  # noqa: BLE001
        return None
    return None


def _transcribe_by_spans(transcribe_fn, model, samples, language=None, on_progress=None):
    peaks = compute_peak_envelope(samples)
    duration = len(samples) / SAMPLE_RATE
    words = []
    spans = speech_chunks(peaks, duration)
    lang = _normalize_lang(language)
    if lang is None and model is not None:
        lang = _detect_language(model, samples, spans)
    for k, (a, b) in enumerate(spans):
        chunk = samples[int(a * SAMPLE_RATE):int(b * SAMPLE_RATE)]
        if len(chunk) >= SAMPLE_RATE * 0.2:
            for w in transcribe_fn(model, chunk, is_chunk=True, language=lang):
                words.append(dict(w, start=round(a + w["start"], 3), end=round(a + w["end"], 3)))
        if on_progress:
            on_progress((k + 1) / len(spans))
    return trim_words_to_sound(words, peaks)


TEMPERATURE = 0.0
WHISPER_NOISE_TOKENS = {"cough", "gracias", "coccoo", "music", "musica", "aplausos", "risas", "subtitulos", "amaraorg"}


def _normalize_tokens(text):
    import unicodedata

    t = unicodedata.normalize("NFKD", text.lower()).encode("ascii", "ignore").decode()
    return "".join(c if c.isalnum() or c == " " else " " for c in t).split()


_PROMPT_TOKENS = {tok for prompt in INITIAL_PROMPTS.values() for tok in _normalize_tokens(prompt)}
HALLUCINATION_PHRASES = (
    "gracias por ver el video",
    "gracias por ver",
    "suscribete al canal",
    "subtitulos realizados por",
    "subtitulado por",
    "amara org",
    "sincronizacion",
    "see you next time",
    "see you",
    "convert",
    "thank you for watching",
    "thanks for watching",
    "mas informacion www",
)


def is_hallucination(texts, probs, no_speech=0.0, logprob=0.0):
    """Filter common Whisper subtitle hallucinations on short noisy chunks."""
    tokens = [t for x in texts for t in _normalize_tokens(x)]
    if not tokens:
        return True
    if no_speech > 0.6 and logprob < -1.0:
        return True
    if all(t in WHISPER_NOISE_TOKENS for t in tokens):
        return True
    joined = " ".join(tokens)
    if any(f" {p} " in f" {joined} " and len(tokens) <= len(p.split()) + 2 for p in HALLUCINATION_PHRASES):
        return True
    echo = sum(t in _PROMPT_TOKENS for t in tokens)
    if echo >= 3 and echo >= 0.6 * len(tokens):
        return True
    mean_prob = sum(probs) / max(len(probs), 1)
    if len(tokens) <= 2 and (all(t in WHISPER_NOISE_TOKENS for t in tokens) or mean_prob < 0.4):
        return True
    return len(tokens) <= 4 and mean_prob < 0.25


def _transcribe_faster(model, samples, is_chunk=False, language=None):
    lang = _normalize_lang(language)
    segments, _info = model.transcribe(
        samples,
        language=lang,
        word_timestamps=True,
        vad_filter=not is_chunk,
        condition_on_previous_text=False,
        initial_prompt=INITIAL_PROMPTS.get(lang),
        temperature=TEMPERATURE,
    )
    words = []
    for s in segments:
        ws = s.words or []
        if is_chunk and is_hallucination([w.word for w in ws], [w.probability for w in ws], s.no_speech_prob, s.avg_logprob):
            continue
        for w in ws:
            words.append({"text": w.word.strip(), "start": w.start, "end": w.end, "prob": w.probability})
    return words


def _transcribe_mlx(repo, samples, is_chunk=False, language=None):
    import mlx_whisper

    lang = _normalize_lang(language)
    opts = {
        "path_or_hf_repo": repo,
        "word_timestamps": True,
        "condition_on_previous_text": False,
        "temperature": TEMPERATURE,
    }
    if lang:
        opts["language"] = lang
    if INITIAL_PROMPTS.get(lang):
        opts["initial_prompt"] = INITIAL_PROMPTS[lang]
    if not is_chunk:
        opts["hallucination_silence_threshold"] = 2.0

    r = mlx_whisper.transcribe(samples, **opts)
    words = []
    for s in r.get("segments", []):
        ws = s.get("words", []) or []
        if is_chunk and is_hallucination(
            [str(w["word"]) for w in ws],
            [float(w.get("probability", 1.0)) for w in ws],
            float(s.get("no_speech_prob", 0.0)),
            float(s.get("avg_logprob", 0.0)),
        ):
            continue
        for w in ws:
            words.append({
                "text": str(w["word"]).strip(),
                "start": float(w["start"]),
                "end": float(w["end"]),
                "prob": float(w.get("probability", 1.0)),
            })
    return words


def transcribe(ffmpeg, file_path, start_s, duration_s, language=None):
    """Return `(words, from_cache)` for `[start_s, start_s + duration_s]` of `file_path`."""
    if not os.path.exists(file_path):
        raise TranscriptionError(f"Source media file not found: {file_path}")
    if backend_info()["backend"] is None:
        raise TranscriptionError(backend_info()["description"])
    key = _cache_key(file_path, start_s, duration_s, language)
    cache_path = os.path.join(CACHE_DIR, key + ".json")
    if os.path.exists(cache_path):
        with open(cache_path, encoding="utf-8") as f:
            return json.load(f)["words"], True

    name = os.path.basename(file_path)
    progress.set_status(f"Reading audio from {name}…")
    samples = extract_audio(ffmpeg, file_path, start_s, duration_s)
    save_envelopes(file_path, start_s, duration_s, samples)
    with _model_lock:
        vram_note = _low_vram_warning() if _model is None else ""
        progress.set_status(f"Loading Whisper…{vram_note}")
        model = _load_model()
        fn = _transcribe_mlx if backend_info()["backend"] == "mlx" else _transcribe_faster
        msg = f"Transcribing {name} (cached after first run){vram_note}"
        progress.set_status(msg, 0.0)
        t0 = time.time()
        words = (
            _transcribe_by_spans(fn, model, samples, language=language, on_progress=lambda f: progress.set_status(msg, f))
            if TRANSCRIPTION_MODE == "spans"
            else fn(model, samples, language=language)
        )
        print(f"[engine] Whisper: {name}, {duration_s:.0f}s audio in {time.time() - t0:.1f}s{vram_note}")
    progress.set_status("Measuring word boundaries…")
    words = [
        dict(w, start=max(0.0, min(w["start"], duration_s)), end=max(0.0, min(w["end"], duration_s)))
        for w in words
        if w["text"]
    ]
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = cache_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"file": file_path, "start": start_s, "duration": duration_s, "words": words}, f, ensure_ascii=False)
    os.replace(tmp, cache_path)
    _schedule_unload()
    return words, False


IDLE_UNLOAD_S = 60
_unload_timer = None


def _schedule_unload():
    global _unload_timer
    if _unload_timer is not None:
        _unload_timer.cancel()
    _unload_timer = threading.Timer(IDLE_UNLOAD_S, _unload_if_idle)
    _unload_timer.daemon = True
    _unload_timer.start()


def _unload_if_idle():
    global _model
    if backend_info()["backend"] not in ("faster", "mlx") or _model is None or not _model_lock.acquire(blocking=False):
        return
    try:
        if backend_info()["backend"] == "mlx":
            _release_mlx()
        else:
            _model = None
    finally:
        _model_lock.release()
    import gc

    gc.collect()
    print("[engine] Whisper unloaded after idle timeout to free GPU memory")

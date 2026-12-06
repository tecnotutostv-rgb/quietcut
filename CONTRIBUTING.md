# Contributing to QuietCut

Thanks for your interest in improving QuietCut!

## Project Structure

- `engine/` — Local Python 3.10+ HTTP engine (`localhost:47620`):
  - `server.py` — HTTP server (`GET /health`, `GET /progress`, `POST /silences`, `POST /silences/auto`, `POST /waveform`, `POST /restore`).
  - `silences.py` — FFmpeg `silencedetect` wrapper, interval math, tight voice boundary detection (`voice_edge` / `apply_tight_cuts`), and Premiere placement planner.
  - `audio.py` — 16 kHz mono PCM extraction and cached 10 ms RMS, peak, and 80–1000 Hz low-band envelopes.
  - `waveform.py` — 20 ms peak dB timeline envelope for the panel graph.
  - `transcription.py`, `words.py`, `auto_threshold.py` — Optional offline Whisper integration (`faster-whisper` / `mlx-whisper`) for word-body protection and automatic threshold selection.
  - `test_*.py` — Unit and FFmpeg integration test suite.
- `panel/` — Adobe Premiere Pro UXP extension (`manifest.json`, `index.html`, `index.js`). Zero build step or bundler required.

## Development Workflow

1. Create a virtual environment and install dependencies:
   ```bash
   python -m venv .venv
   .venv/bin/python engine/install_deps.py --whisper   # or .venv\Scripts\python on Windows
   ```
2. Run the unit test suite before and after making engine changes:
   ```bash
   .venv/bin/python -m unittest discover -s engine -v
   ```
3. Check panel syntax:
   ```bash
   node --check panel/index.js
   ```
4. Load `panel/manifest.json` via **Adobe UXP Developer Tool** during development, or rebuild and install the `.ccx` bundle with `package-panel.ps1` (Windows) / `zip -X` (macOS).

## Premiere Pro UXP Guidelines

- **Transactions:** Every timeline mutation must happen inside `project.lockedAccess()` and `project.executeTransaction()` with **no `await`** inside the callback.
- **Clip In/Out points:** `createOverwriteItemAction` reads the source `ClipProjectItem` In/Out points that existed *before* the current transaction began. Always keep `verifyPlacements()` active when changing placement batching.
- **UI performance:** Avoid redundant DOM writes during playback; use `setStyle`, `setText`, and `setHtml` helpers in `panel/index.js` and avoid unsupported UXP CSS properties (`gap`, `position: sticky`).

## Scope

QuietCut focuses strictly on **local, privacy-respecting silence detection and cutting** without cloud AI services or API keys. Pull requests improving accuracy, Premiere compatibility, performance, accessibility, or translations are very welcome!

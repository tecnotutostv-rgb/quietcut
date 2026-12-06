# QuietCut

**English** · [Español](README.es.md) · [Latest Release](https://github.com/tecnotutostv-rgb/quietcut/releases/latest)

**QuietCut** is a fast, 100% local silence cutter for **Adobe Premiere Pro** (Windows & macOS). It detects and removes dead air from your timeline with frame-accurate voice boundary detection, an interactive waveform preview, and optional offline Whisper word protection — with **zero subscriptions, zero cloud uploads, and zero API keys**.

---

## Features

- **Tight Voice Cuts** — Goes beyond a flat dB threshold: QuietCut inspects full-band RMS and voiced low-band energy (80–1000 Hz) around every cut so edits land right where speech begins and ends, stripping breaths and mouth clicks without clipping soft consonants or trailing syllables.
- **Interactive Waveform Preview** — Inspect 20 ms peak dB levels directly inside Premiere:
  - Drag the yellow threshold line to re-analyze automatically.
  - Boosted subtle-audio bars and amber alerts highlight cuts that contain faint sounds (laughs, whispers, quiet words).
  - Click any cut to jump Premiere's playhead there, and click **Save** on individual cuts to keep them.
  - Minimap navigation, scroll-wheel zoom, and live playhead sync.
- **Optional Local Whisper** — During installation, choose whether to install local Whisper (`faster-whisper` on Windows/Linux with automatic NVIDIA CUDA acceleration or CPU fallback; `mlx-whisper` on Apple Silicon Macs):
  - **Protect words**: guarantees no recognized word is ever cut, even if spoken below the dB threshold.
  - **Auto threshold**: tests candidate thresholds against your sequence and picks the highest cut level that keeps words safe.
  - Prefer a tiny install? Skip Whisper in the installer and QuietCut runs purely on FFmpeg + NumPy.
- **Safe In-Place Editing & Undo** — Cuts are applied directly to your active sequence (full sequence, selected clips, or In/Out range) after cloning an exact backup sequence in your project (`Sequence (QuietCut backup)`) for one-click **Undo**.
- **Custom Presets & Bilingual UI** — Save named presets (e.g., *Podcast*, *Lav Mic*, *Screen Recording*) and switch the panel between **English** and **Español** in Settings (`⚙`).

---

## Requirements

- **Adobe Premiere Pro 25.6 or newer** (2025 / 2026 / 2027+)
- **Python 3.10 or newer** ([python.org/downloads](https://www.python.org/downloads/) — on Windows, check **"Add Python to PATH"**)
- **Windows 10/11** or **macOS 13+** (Intel or Apple Silicon)
- *FFmpeg is installed automatically inside `.venv` via `imageio-ffmpeg` if not already on your system `PATH`.*

---

## Quick Install

### Windows

1. Clone or download this repository to a permanent folder (e.g., `C:\Tools\QuietCut`).
2. Double-click **`install.bat`**.
3. Follow the prompts:
   - Choose **`y`** to install optional local Whisper (~1.6 GB model downloads on first use into `models\`), or **`N`** for a lightweight FFmpeg-only setup.
   - Choose **`Y`** to start the QuietCut Engine automatically in the background when you sign in to Windows (or run `start-engine.bat` manually whenever you edit).
4. Restart Premiere Pro and open **Window → Extensions (UXP) → QuietCut**.

### macOS

1. Clone or download this repository to your home folder (e.g., `~/QuietCut` — *avoid `Documents`, `Desktop`, or `Downloads` if you want background LaunchAgent autostart, as macOS restricts background processes in those folders*).
2. In Terminal, make scripts executable once if needed (`chmod +x *.command`), then double-click **`install.command`**.
3. Choose whether to include local Whisper (`mlx-whisper` on Apple Silicon) and background autostart.
4. Restart Premiere Pro and open **Window → Extensions (UXP) → QuietCut**.

> **Manual `.ccx` installation:** If Adobe's Unified Plugin Installer Agent is not in its default location, double-click `panel/io.github.tecnotutostv.quietcut_premierepro.ccx` to install the panel via Creative Cloud Desktop, or load `panel/manifest.json` in **Adobe UXP Developer Tool**.

---

## Usage

1. Open your sequence in Premiere Pro and click **Read active sequence** (or go straight to **Analyze**).
2. Choose **Apply to** (*Full sequence*, *Selected clips*, or *In / Out range*) and check the audio track(s) containing dialogue.
3. Pick a preset or adjust:
   - **Silence threshold (dB)** — Audio below this level is treated as silence (default `-27 dB`), or click **Auto threshold** (with Whisper installed).
   - **Remove silences longer than (ms)** — Shorter pauses are bridged naturally (default `200 ms`).
   - **Keep speech longer than (ms)** — Discards brief mic bumps/clicks (default `100 ms`).
   - **Padding before / after speech (ms)** — Extra breathing room added around voice edges (`0 / 0 ms` with Tight Voice Cuts).
4. Click **Analyze**, preview cuts on the waveform (click **Save** on any cut you want to keep), and click **Apply cuts**.
5. Audition the edited sequence: click **↶ Undo** at the bottom bar to revert, or **✓ Keep changes** to delete the backup sequence.

---

## Architecture

QuietCut splits work into two local components communicating strictly over loopback (`http://localhost:47620`):

- **`panel/`** — Premiere Pro UXP panel (`manifest.json`, `index.html`, `index.js`). Reads sequence tracks/clips, renders the interactive waveform, and executes non-destructive ripple placements.
- **`engine/`** — Local Python HTTP server (`server.py`, `silences.py`, `audio.py`, `waveform.py`, plus optional `transcription.py`, `words.py`, `auto_threshold.py`). Performs fast multi-threaded FFmpeg analysis and caches envelopes/transcriptions in `cache/`.

### Running Tests

```bash
# Windows
.venv\Scripts\python -m unittest discover -s engine -v

# macOS / Linux
.venv/bin/python -m unittest discover -s engine -v
```

---

## Troubleshooting

- **`engine offline` in the panel:** Run `start-engine.bat` (Windows) or `./start-engine.command` (macOS), or check `cache/engine.log` if using background autostart.
- **`CERTIFICATE_VERIFY_FAILED` during install:** Some antivirus tools inspect HTTPS traffic with a custom root certificate. QuietCut upgrades `pip >= 24.2` and injects `truststore` so OS certificate stores are respected; temporarily pause TLS inspection if `pip` bootstrap fails.
- **Port conflict (`47620`):** Set `QUIETCUT_PORT` if running a custom development instance.
- **Disable background autostart:** Run `uninstall-autostart.bat` (Windows) or `./uninstall-autostart.command` (macOS).

---

## License

Released under the [MIT License](LICENSE).

"""QuietCut — local HTTP engine for Premiere Pro silence cutting.

Listens strictly on loopback (`127.0.0.1` and `::1`). Both IPv4 and IPv6 are bound so
`localhost` resolves with zero fallback delay on Windows and macOS.

Endpoints:
  GET  /health          engine, FFmpeg, and optional Whisper status
  GET  /progress        live progress message & fraction
  POST /echo            connectivity check
  POST /silences        analyze active sequence and return cut plan
  POST /silences/auto   suggest optimal dB threshold (requires Whisper)
  POST /waveform        20 ms peak dB waveform for interactive preview
  POST /restore         rebuild original sequence from backup (Undo)
"""

import json
import os
import platform
import socket
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import transcription  # noqa: E402  (first: configures TLS truststore & local HF cache)
import silences  # noqa: E402
import waveform  # noqa: E402
import auto_threshold  # noqa: E402
import progress  # noqa: E402

HOST_IPV4 = "127.0.0.1"
HOST_IPV6 = "::1"
PORT = int(os.environ.get("QUIETCUT_PORT", "47620"))
VERSION = "0.1.0"


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "QuietCut/" + VERSION

    def _reply(self, status_code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        return json.loads(raw.decode("utf-8")) if raw else None

    def do_OPTIONS(self):  # noqa: N802
        self._reply(200, {"ok": True})

    def do_GET(self):  # noqa: N802
        route = self.path.split("?")[0]
        if route == "/progress":
            self._reply(200, progress.read())
            return
        if route == "/health":
            self._reply(
                200,
                {
                    "ok": True,
                    "engine": VERSION,
                    "python": sys.version.split()[0],
                    "os": f"{platform.system()} {platform.release()}",
                    "ffmpeg": silences.ffmpeg_info(),
                    "whisper": {
                        "device": transcription.backend_info()["description"],
                        "available": transcription.backend_info()["backend"] is not None,
                        "modelDownloaded": transcription.is_model_downloaded(),
                    },
                },
            )
        else:
            self._reply(404, {"ok": False, "error": "route not found"})

    def do_POST(self):  # noqa: N802
        route = self.path.split("?")[0]
        try:
            data = self._read_json()
        except ValueError:
            self._reply(400, {"ok": False, "error": "invalid JSON"})
            return
        if route == "/echo":
            self._reply(200, {"ok": True, "received": data})
            return
        try:
            self._dispatch(route, data)
        finally:
            progress.clear()

    def _dispatch(self, route, data):
        if route == "/silences":
            t0 = time.time()
            try:
                result = silences.plan_cuts(data or {})
                result["analysisSeconds"] = round(time.time() - t0, 2)
                s = result["summary"]
                print(
                    f"[engine] silences: {s['cuts']} cuts, {s['removedSeconds']}s removed, "
                    f"{result['analysisSeconds']}s analysis"
                )
                self._reply(200, result)
            except (silences.AnalysisError, transcription.TranscriptionError) as e:
                self._reply(200, {"ok": False, "error": str(e)})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._reply(500, {"ok": False, "error": f"Internal engine error: {e}"})
        elif route in ("/waveform", "/silences/auto", "/restore"):
            try:
                if route == "/waveform":
                    self._reply(200, waveform.sequence_waveform(data or {}))
                elif route == "/restore":
                    self._reply(200, silences.restore_sequence(data or {}))
                else:
                    result = auto_threshold.suggest_threshold(data or {})
                    print(
                        f"[engine] auto-threshold: {result['threshold']} dB "
                        f"({result['rescuedWords']} words rely on protection)"
                    )
                    self._reply(200, result)
            except (silences.AnalysisError, transcription.TranscriptionError) as e:
                self._reply(200, {"ok": False, "error": str(e)})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._reply(500, {"ok": False, "error": f"Internal engine error: {e}"})
        else:
            self._reply(404, {"ok": False, "error": "route not found"})

    def log_message(self, fmt, *args):
        if any(x in (fmt % args) for x in ("/health", "/progress")):
            return
        print("[engine] " + (fmt % args))


class ExclusiveHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class ExclusiveHTTPServerV6(ExclusiveHTTPServer):
    address_family = socket.AF_INET6


def _setup_log_file():
    if "--log" not in sys.argv:
        return None
    i = sys.argv.index("--log")
    path = sys.argv[i + 1] if i + 1 < len(sys.argv) else os.path.join("cache", "engine.log")
    if not os.path.isabs(path):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path) and os.path.getsize(path) > 5 * 1024 * 1024:
        os.replace(path, path + ".prev")
    fh = open(path, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = fh
    print(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====")
    return path


def main():
    headless = _setup_log_file()
    try:
        server = ExclusiveHTTPServer((HOST_IPV4, PORT), RequestHandler)
    except OSError as e:
        print(f"Could not bind port {PORT}: {e}")
        print("Is QuietCut Engine already running? If autostart is enabled, it runs in the background.")
        sys.exit(1)
    servers = [server]
    try:
        servers.append(ExclusiveHTTPServerV6((HOST_IPV6, PORT), RequestHandler))
    except OSError as e:
        print(f"Warning: could not listen on [::1]:{PORT} ({e}); IPv4 only.")

    print(f"QuietCut Engine v{VERSION} listening on http://localhost:{PORT}")
    ff = silences.ffmpeg_info()
    print("FFmpeg: " + (f"{ff['version']} ({ff['path']})" if ff else "NOT found. Run install script again."))
    wb = transcription.backend_info()
    if wb["backend"] is None:
        print("Whisper: not installed (optional — run installer with Whisper to enable Protect Words)")
    else:
        dl_note = "" if transcription.is_model_downloaded() else " (~1.6 GB model downloads on first use)"
        print(f"Whisper: {wb['description']}{dl_note}")
    print("Running headless in background." if headless else "Keep this window open while using QuietCut. Press Ctrl+C to stop.")
    for srv in servers[1:]:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nQuietCut Engine stopped.")


if __name__ == "__main__":
    main()

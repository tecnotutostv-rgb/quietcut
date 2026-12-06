"""Install or update QuietCut Engine dependencies inside the active virtualenv.

Whisper is optional: pass `--whisper` (or create `.venv/quietcut-whisper`) to install
faster-whisper / mlx-whisper (plus CUDA libraries on NVIDIA GPUs), or `--no-whisper`
to keep a lightweight FFmpeg-only install.
"""

import hashlib
import os
import platform
import shutil
import subprocess
import sys

ENGINE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(ENGINE_DIR)
STAMP_FILE = os.path.join(sys.prefix, "quietcut-requirements.sha1")
WHISPER_FLAG_FILE = os.path.join(sys.prefix, "quietcut-whisper")


def has_nvidia():
    if sys.platform == "darwin" or not shutil.which("nvidia-smi"):
        return False
    try:
        return subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=15).returncode == 0
    except Exception:  # noqa: BLE001
        return False


def main():
    if "--whisper" in sys.argv:
        os.makedirs(sys.prefix, exist_ok=True)
        with open(WHISPER_FLAG_FILE, "w", encoding="utf-8") as f:
            f.write("1\n")
    elif "--no-whisper" in sys.argv and os.path.exists(WHISPER_FLAG_FILE):
        os.remove(WHISPER_FLAG_FILE)

    want_whisper = os.path.exists(WHISPER_FLAG_FILE)
    req_files = [os.path.join(ENGINE_DIR, "requirements.txt")]
    nvidia = False
    if want_whisper:
        req_files.append(os.path.join(ENGINE_DIR, "requirements-whisper.txt"))
        nvidia = has_nvidia()
        if nvidia:
            req_files.append(os.path.join(ENGINE_DIR, "requirements-nvidia.txt"))

    h = hashlib.sha1()
    for path in req_files:
        with open(path, "rb") as f:
            h.update(f.read())
    h.update(f"{sys.platform}-{platform.machine()}-{sys.version}-whisper={want_whisper}".encode())
    digest = h.hexdigest()
    if os.path.exists(STAMP_FILE) and open(STAMP_FILE, encoding="utf-8").read().strip() == digest:
        return 0

    tmp = os.path.join(ROOT_DIR, ".tmp")
    os.makedirs(tmp, exist_ok=True)
    env = dict(os.environ, TMP=tmp, TEMP=tmp, TMPDIR=tmp, PIP_NO_CACHE_DIR="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    extra = " + Whisper (NVIDIA GPU)" if (want_whisper and nvidia) else (" + Whisper" if want_whisper else "")
    print(f"Installing QuietCut Engine dependencies{extra}. First run may take a few minutes...")

    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--upgrade", "pip>=24.2"], env=env)
    cmd = [sys.executable, "-m", "pip", "install", "-q"]
    for path in req_files:
        cmd += ["-r", path]
    r = subprocess.run(cmd, env=env)
    if r.returncode != 0:
        print("\nFailed to install dependencies. If you see CERTIFICATE_VERIFY_FAILED, check your antivirus TLS inspection settings.")
        return 1
    with open(STAMP_FILE, "w", encoding="utf-8") as f:
        f.write(digest)
    return 0


if __name__ == "__main__":
    sys.exit(main())

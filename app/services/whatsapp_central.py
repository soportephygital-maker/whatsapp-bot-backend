"""Server-owned worker; opt-in, no credentials returned to browsers."""
import os
import shutil
import subprocess
import threading
from pathlib import Path

_lock = threading.RLock()
_process = None
ROOT = Path(__file__).resolve().parents[2] / "whatsapp-worker"

def available():
    return bool(shutil.which("node") and (ROOT / "node_modules" / "whatsapp-web.js").is_dir())

def running():
    with _lock:
        return _process is not None and _process.poll() is None

def exit_code():
    with _lock:
        return _process.poll() if _process is not None else None

def launch(key):
    global _process
    with _lock:
        if running():
            raise RuntimeError("Worker ya iniciado")
        if not available():
            raise RuntimeError("Node o dependencias del worker no instalados")
        env = {k:v for k,v in os.environ.items() if k in {"PATH","HOME","LANG","LD_LIBRARY_PATH","PUPPETEER_CACHE_DIR","PUPPETEER_EXECUTABLE_PATH","TMPDIR"}}
        env.update(PHYGITAL_WORKER_KEY=key, PHYGITAL_SERVER="http://127.0.0.1:"+os.getenv("PORT","10000"), PHYGITAL_CENTRAL_WORKER="1")
        _process = subprocess.Popen(["node",str(ROOT / "worker.js")],cwd=str(ROOT),env=env,stdout=None,stderr=None)

def stop():
    global _process
    with _lock:
        if running():
            _process.terminate()
            try:
                _process.wait(timeout=8)
            except subprocess.TimeoutExpired:
                _process.kill()
                _process.wait(timeout=3)
        _process=None

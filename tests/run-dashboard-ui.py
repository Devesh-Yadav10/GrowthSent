"""Start disposable local services, exercise both dashboard controllers, tear them down.

Run from the checkout with python tests/run-dashboard-ui.py. Requires Node >=18,
installed Python app dependencies and permission to bind loopback. No public delivery.
"""
from contextlib import ExitStack
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from growthsent_workspace.catalog import Catalog


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def service(stack, module, *args):
    proc = subprocess.Popen([sys.executable, "-u", "-m", module, *map(str, args)], cwd=ROOT,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    def close():
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stderr.close()
    stack.callback(close)
    return proc


def ready(proc, check):
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(proc.stderr.read(2000).decode())
        try:
            with check():
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Loopback test service was not ready")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="growthsent-ui-") as temp, ExitStack() as stack:
        data = Path(temp) / "workspace"
        # In the hardened build a fresh store is explicitly initialized once.
        if (ROOT / "growthsent_workspace" / "recovery.py").is_file():
            subprocess.run([sys.executable, "-m", "growthsent_workspace.recovery", "init", str(data)], cwd=ROOT, check=True)
        c = Catalog(data)
        c.add_user("ui-check@example.test", "isolated-test-pass-2x")
        c.add_user("mail-ui@example.test", "Synthetic-only mail UI fixture")
        http_port = free_port()
        app = service(stack, "growthsent_workspace.main", "--data", data, "serve", "--port", http_port)
        origin = f"http://127.0.0.1:{http_port}"
        ready(app, lambda: urlopen(origin + "/", timeout=2))
        smtp_port = free_port()
        smtp = service(stack, "growthsent_workspace.mail_inbound", "--data-dir", data, "--port", smtp_port)
        ready(smtp, lambda: socket.create_connection(("127.0.0.1", smtp_port), timeout=2))
        env = dict(os.environ, GROWTHSENT_TEST_ORIGIN=origin, GROWTHSENT_TEST_DATA=str(data),
                   GROWTHSENT_TEST_SMTP=str(smtp_port), GROWTHSENT_TEST_PYTHON=sys.executable,
                   GROWTHSENT_TEST_HARDENED="0" if os.environ.get("GROWTHSENT_BASELINE_UI")=="1" else "1")
        for name in ["dashboard-keyboard.cjs", "dashboard-smoke.cjs", "dashboard-mail-smoke.cjs"]:
            subprocess.run(["node", str(ROOT / "tests" / name)], env=env, cwd=ROOT, timeout=180, check=True)

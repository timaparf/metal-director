"""Run the real first-install and restart flow in an isolated, disposable copy."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check_stopped():
    for port in (8765, 8766):
        with socket.socket() as sock:
            sock.settimeout(.5)
            assert sock.connect_ex(("127.0.0.1", port)) != 0, f"Port {port} is occupied"


def exercise(folder, choice, live=False, first=False):
    check_stopped()
    cmd = (["cmd.exe", "/d", "/c", "Start Metal Director.cmd", "--no-browser"]
           if os.name == "nt" else ["bash", "Start Metal Director.command", "--no-browser"])
    # Deliberately invalid. Setup must discard the address without contacting hardware.
    env = dict(os.environ, ATEM_IP="invalid", ATEM_MODE="physical", ATEM_TRANSITION="verified")
    if not first:
        env.update(HTTPS_PROXY="http://127.0.0.1:1", HTTP_PROXY="http://127.0.0.1:1",
                   npm_config_offline="true")
    log = folder / "test.log"
    with log.open("wb") as output:
        process = subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.PIPE,
                                   stdout=output, stderr=subprocess.STDOUT, text=True)
        try:
            process.stdin.write(choice)
            process.stdin.flush()
            deadline = time.monotonic() + (600 if first else 60)
            while time.monotonic() < deadline:
                assert process.poll() is None, "Launcher exited during startup"
                if b"Metal Director is ready" in log.read_bytes():
                    with HTTP.open("http://127.0.0.1:8765/api/state", timeout=3) as response:
                        state = json.load(response)
                    if live or state["detection"]["status"] == "Current":
                        break
                time.sleep(.25)
            else:
                raise TimeoutError("Launcher did not become ready")
            assert state["production_setup"] == live
            assert state["switcher"]["simulated"] != live
            assert state["director"]["mode"] == "off"
            assert state["switcher"]["ip"] is None
            if live:
                assert not state["switcher"]["connected"] and state["capture_index"] is None
            else:
                assert state["capture"]["live"] and len(state["detection"]["shots"]) == 5
                assert state["framing_demo"] == first
            assert (b"Installing and building" in log.read_bytes()) == first
            process.communicate("q\n", timeout=20)
            assert process.returncode == 0
        except BaseException:
            print(log.read_text(errors="replace")[-2500:])
            if process.poll() is None:
                process.communicate("q\n", timeout=30)
            raise
    check_stopped()
    print("Passed", "first install + demo" if first else "live setup" if live else "replay", flush=True)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / "Metal Director"
        folder.mkdir()
        for name in ("Start Metal Director.cmd", "Start Metal Director.command", "launch.py", "requirements.txt"):
            shutil.copy2(ROOT / name, folder)
        for name in ("director", "control", "models", "demo"):
            shutil.copytree(ROOT / name, folder / name,
                            ignore=shutil.ignore_patterns("__pycache__", "node_modules", "dist"))
        exercise(folder, "\n", first=True)
        exercise(folder, '3\n"demo/multiview.mp4"\n')
        exercise(folder, "2\n", live=True)


if __name__ == "__main__":
    main()

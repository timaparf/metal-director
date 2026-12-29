"""Local installer and supervisor used by the two Start Metal Director files."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "local" / "launcher"
CONTROL = CACHE / "control"
WINDOWS = sys.platform == "win32"
NODE_VERSION = "24.24.0"
# https://nodejs.org/dist/v24.24.0/SHASUMS256.txt
NODE_SHA256 = {
    "darwin-arm64": "a729e07b7a04780eaf657544ab0a6d6c25a64a06f835cbc4caf50d9fe4126e14",
    "darwin-x64": "584e8ea7a28ae61bd74d550c23883026b6febf7c0def35588a0ff62128875272",
    "linux-arm64": "b6f6681e3560e4d61ffbcd6686e25640624276f4b6b28015647bbeee0fb9a5a8",
    "linux-x64": "dde10a3a9dc4b3a942ecd0aef322dd9ed3ad869eebe7988cfba8101efd6ea937",
    "win-arm64": "e182bd1026a6811c5ef22d8380dcc0bbb78006f752ee911f830f9b418e0da22f",
    "win-x64": "97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc",
}
URL = "http://127.0.0.1:8765/"
BRIDGE = "http://127.0.0.1:8766/state"
LOCAL_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def install_node():
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    target = f"{'win' if WINDOWS else sys.platform}-{arch}"
    name = f"node-v{NODE_VERSION}-{target}"
    home = CACHE / name
    node = home / ("node.exe" if WINDOWS else "bin/node")
    if not node.is_file():
        print("Downloading and verifying Node.js...")
        filename = name + (".zip" if WINDOWS else ".tar.gz")
        url = f"https://nodejs.org/dist/v{NODE_VERSION}/{filename}"
        with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
            archive = Path(tmp) / filename
            subprocess.run(["curl.exe" if WINDOWS else "curl", "-fL", "--progress-bar", "--retry", "2",
                            "--connect-timeout", "20", "-o", archive, url], check=True)
            with archive.open("rb") as src:
                if hashlib.file_digest(src, "sha256").hexdigest() != NODE_SHA256[target]:
                    raise RuntimeError("Node.js download failed verification. Please retry.")
            shutil.unpack_archive(archive, tmp)
            (Path(tmp) / name).rename(home)
    npm = (home if WINDOWS else home / "lib") / "node_modules/npm/bin/npm-cli.js"
    return node, npm


def install():
    # Only install into the private, portable Python supplied by the launcher.
    python = Path(sys.executable)
    if not python.resolve().is_relative_to(CACHE):
        raise RuntimeError("Open the Start Metal Director file for your computer.")
    node, npm = install_node()
    os.environ["PATH"] = str(node.parent) + os.pathsep + os.environ.get("PATH", "")
    requirements = ROOT / "requirements.txt"
    manifests = [Path(n) for n in ("package.json", "package-lock.json", "tsconfig.json")]
    manifests.extend(sorted(p.relative_to("control") for p in Path("control/src").rglob("*.ts")))
    fingerprint = hashlib.sha256(str((python, node)).encode())
    for path in [requirements, *(ROOT / "control" / p for p in manifests)]:
        fingerprint.update(path.name.encode())
        fingerprint.update(path.read_bytes())
    marker = CACHE / "installed.txt"
    server = CONTROL / "dist/server.js"
    if (marker.exists() and marker.read_text() == fingerprint.hexdigest()
            and server.is_file() and (CONTROL / "node_modules/atem-connection").is_dir()):
        return node, server
    marker.unlink(missing_ok=True)
    print("Installing dashboard and vision packages. This can take a few minutes...")
    subprocess.run([python, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
                    "install", "--quiet", "--no-warn-script-location", "--only-binary=:all:", "-r", requirements], check=True)
    print("Installing and building ATEM controls...")
    for path in manifests:
        (CONTROL / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "control" / path, CONTROL / path)
    # The lockfile includes prebuilt native bindings for the supported targets.
    subprocess.run([node, npm, "ci", "--include=dev", "--ignore-scripts", "--no-audit",
                    "--no-fund", "--silent"], cwd=CONTROL, check=True)
    subprocess.run([node, npm, "run", "build", "--silent"], cwd=CONTROL, check=True)
    marker.write_text(fingerprint.hexdigest())
    return node, server


def choose_mode():
    print("\n  1   Demo - try it without a switcher (default)"
          "\n  2   Live setup - choose your ATEM and capture device in the browser"
          "\n  3   Replay a Multiview recording with a simulated switcher"
          "\n  Q   Quit\n")
    while True:
        choice = input("Type a number and press Enter, or press Enter for Demo: ").strip().lower()
        if choice in ("", "1"):
            return ["--demo", "--settings", "local/demo-presets.json"]
        if choice == "2":
            backend = {"darwin": "avfoundation", "win32": "dshow", "linux": "v4l2"}[sys.platform]
            return ["--setup", "--backend", backend, "--settings", "local/atem-hd-presets.json"]
        if choice == "3":
            path = Path(input("Recording file path: ").strip().strip("\"'")).expanduser()
            if path.is_file():
                return ["--playback", str(path.resolve()), "--settings", "local/playback-presets.json"]
            print("File not found. Choose 3 to try again.")
        if choice == "q":
            return None


def lock_launcher(lock):
    # The OS releases this lock even if the terminal is closed during installation.
    try:
        if WINDOWS:
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        raise RuntimeError("Metal Director is already starting or running. "
                           "Return to the first launcher window.") from exc


def check_ports():
    for port in (8765, 8766):
        with socket.socket() as sock:
            if WINDOWS:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError(f"Port {port} is busy. If Metal Director is already running, "
                                   f"return to its window or visit {URL}") from exc


def check_children(children):
    for name, process in children.items():
        if process.poll() is not None:
            raise RuntimeError(f"{name} stopped unexpectedly. See the messages above.")


def wait_for(url, children, ready):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        check_children(children)
        try:
            with LOCAL_HTTP.open(url, timeout=1) as response:
                if ready(json.load(response)):
                    return
        except OSError:
            pass
        time.sleep(.2)
    raise RuntimeError(f"Timed out waiting for {url}.")


def run(node, server, args, browser):
    live = args[0] == "--setup"
    env = dict(os.environ, OPENCV_LOG_LEVEL="ERROR", ATEM_MODE="physical" if live else "simulated", ATEM_PORT="8766")
    for key in ("ATEM_IP", "ATEM_TRANSITION"):
        env.pop(key, None)
    children = {}
    try:
        print("Starting Metal Director...")
        children["ATEM bridge"] = subprocess.Popen([node, server], env=env)
        wait_for(BRIDGE, children, lambda s: s["simulated"] == (not live))
        children["Dashboard"] = subprocess.Popen([sys.executable, "-E", "-s", "-m", "director", "--quiet", *args], env=env)
        wait_for(URL + "api/state", children,
                 lambda s: s["switcher"]["guard"] and s["switcher"]["simulated"] == (not live))
        print(f"\nMetal Director is ready at {URL}")
        print("Keep this window open. To stop Metal Director, type Q here and press Enter.")
        if browser:
            webbrowser.open(URL)
        stopped = threading.Event()

        def read_stop():
            while (line := sys.stdin.readline()) and line.strip().lower() != "q":
                print("Type Q and press Enter to stop.")
            stopped.set()

        threading.Thread(target=read_stop, daemon=True).start()
        while not stopped.wait(.3):
            check_children(children)
    finally:
        print("Stopping Metal Director...")
        for process in reversed(children.values()):
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true")
    options = parser.parse_args()
    os.chdir(ROOT)
    if not CACHE.is_dir():
        raise RuntimeError("Open the Start Metal Director file for your computer.")
    check_ports()
    with (CACHE / "launcher.lock").open("a+b") as lock:
        lock_launcher(lock)
        args = choose_mode()
        if args:
            node, server = install()
            check_ports()
            run(node, server, args, not options.no_browser)


if __name__ == "__main__":
    for sig in (signal.SIGTERM, getattr(signal, "SIGHUP", None)):
        if sig is not None:
            signal.signal(sig, signal.default_int_handler)
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        pass
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(f"\n{error}\nIf setup keeps failing, see Troubleshoot in README.md.")

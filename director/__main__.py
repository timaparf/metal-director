"""Run the local dashboard with demo, recorded, or captured Multiview."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import struct
import time
from typing import Literal
from urllib.parse import urlsplit

import cv2
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

from .bridge import Bridge
from .config import MAX_CAMERAS, Preset, PresetStore, Rect, Settings, demo_preset, eight_cameras, sermon
from .detect import Inference, OpenCVDetector, ROOT, ScriptedDetector
from .runtime import Runtime
from .video import Capture, OpenCVSource, crop, signal_fingerprint

WEB = Path(__file__).with_name("web")
DEMO_SCENES = {
    "podium": ("multiview.mp4", "Bundled Multiview demo"),
    "stability": ("stability.mp4", "Camera shake demo"),
    "seminar": ("seminar.mp4", "Seminar demo"),
    "lectern": ("lectern.mp4", "Lectern demo"),
}


class CommandBody(Settings):
    action: Literal["preview", "cut", "transition", "direct"]
    source: int | None = None


class SimulatorBody(Settings):
    action: Literal["panel", "connection", "capture", "inference", "confirm"]
    source: int | None = None


class ModeBody(Settings):
    mode: Literal["off", "suggest", "auto"]


class SermonTimerBody(Settings):
    enabled: bool


class AutoPreviewBody(Settings):
    enabled: bool


class AtemSetupBody(Settings):
    ip: IPv4Address


class CaptureSetupBody(Settings):
    index: int = Field(ge=0, le=255)
    backend: int | None = None
    name: str | None = None


class NameBody(Settings):
    name: str


class CameraCrop(Settings):
    crop: Rect


class SaveBody(Settings):
    preset: Preset
    epoch: int


def create_app(args):
    demo_file, demo_label = DEMO_SCENES[args.demo_scene]
    source_file = args.playback or (ROOT / "demo" / demo_file if args.demo else None)
    if source_file and not source_file.is_file():
        raise ValueError(f"Video not found: {source_file}")
    if args.record and args.record.suffix.lower() != ".mp4":
        raise ValueError("Diagnostic recording path must end in .mp4")
    if args.record and args.record.exists():
        raise ValueError("Diagnostic recording path already exists")
    detector = ScriptedDetector() if args.scripted_detectors else OpenCVDetector()
    backends = {"auto": cv2.CAP_ANY, "avfoundation": cv2.CAP_AVFOUNDATION,
                "v4l2": cv2.CAP_V4L2, "dshow": cv2.CAP_DSHOW, "msmf": cv2.CAP_MSMF}
    source = OpenCVSource(source_file if source_file else args.device, backend=backends[args.backend],
                          width=args.width, height=args.height, fps=args.fps)
    if args.demo:
        source.label = demo_label
    capture = Capture(source, args.record)
    default = demo_preset(args.demo_scene) if args.demo else eight_cameras() if source_file is None else None
    store = PresetStore(args.settings, default)
    has_framing_demo = args.demo and args.demo_scene in ("podium", "stability")
    bridge = Bridge(f"http://127.0.0.1:{args.bridge_port}", time.monotonic)
    inference = Inference(capture, detector, lambda: runtime.inference_settings)
    runtime = Runtime(store, capture, inference, bridge, time.monotonic)
    demo_restart = asyncio.Lock()
    setup_change = asyncio.Lock()
    production_setup = source_file is None

    def enumerate_devices():
        if not production_setup:
            raise HTTPException(404, "Live setup is available with live capture")
        return [
            {"index": device.cam_idx, "backend": device.backend, "name": device.cam_name,
             "driver": cv2.videoio_registry.getBackendName(device.backend)}
            for device in cv2.videoio_registry.enumerateDevices(backends[args.backend])
        ]

    def check_setup():
        if not production_setup or runtime.switcher.simulated:
            raise HTTPException(404, "Production setup requires live capture and a physical ATEM bridge")
        if setup_change.locked() or runtime.pending or runtime.dispatch or runtime.switcher.busy:
            raise HTTPException(409, "Wait for the switcher or setup change to finish")

    def snapshot():
        return {**runtime.snapshot(), "framing_demo": has_framing_demo, "demo_restarting": demo_restart.locked(),
                "production_setup": production_setup, "setup_changing": setup_change.locked(),
                "capture_index": source.device_index}

    @asynccontextmanager
    async def lifespan(app):
        capture.start()
        inference.start()
        tasks = [asyncio.create_task(bridge.events(runtime.state_received)), asyncio.create_task(runtime.run())]
        try:
            yield
        finally:
            capture.stop()
            inference.stop()
            if runtime.dispatch:
                tasks.append(runtime.dispatch)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await bridge.close()

    app = FastAPI(title="Metal Director", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.mount("/assets", StaticFiles(directory=WEB), name="assets")

    @app.middleware("http")
    async def local_mutations(request: Request, call_next):
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if origin and origin != f"http://{request.headers.get('host')}":
                return JSONResponse({"detail": "Cross-origin control is disabled"}, status_code=403)
            if demo_restart.locked():
                return JSONResponse({"detail": "Framing demo is restarting"}, status_code=409)
            if setup_change.locked():
                return JSONResponse({"detail": "Production setup is changing"}, status_code=409)
        return await call_next(request)

    @app.get("/")
    async def dashboard():
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/state")
    async def state():
        return snapshot()

    @app.get("/api/events")
    async def events():
        async def stream():
            while True:
                yield f"data: {json.dumps(snapshot(), separators=(',', ':'))}\n\n"
                await asyncio.sleep(.10)
        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store"})

    @app.websocket("/video")
    async def video(ws: WebSocket):
        origin = ws.headers.get("origin")
        if origin and urlsplit(origin).netloc != ws.headers.get("host"):
            await ws.close(code=1008)
            return
        await ws.accept()
        last = 0
        try:
            while True:
                # Pull protocol keeps only one frame in flight per browser.
                await ws.receive_text()
                for _ in range(8):
                    packet = capture.jpeg
                    if packet is not None and packet[0] > last:
                        last, jpeg = packet
                        await ws.send_bytes(struct.pack(">Q", last) + jpeg)
                        break
                    await asyncio.sleep(.035)
                else:
                    await ws.send_bytes(b"")
        except (WebSocketDisconnect, RuntimeError):
            pass

    @app.get("/api/setup/devices")
    async def setup_devices():
        return {"devices": await asyncio.to_thread(enumerate_devices), "selected": source.device_index}

    @app.post("/api/setup/atem")
    async def setup_atem(body: AtemSetupBody):
        check_setup()
        async with setup_change:
            runtime.director.set_mode("off")
            try:
                await bridge.connect(str(body.ip))
            except RuntimeError as exc:
                raise HTTPException(409, str(exc)) from exc
            runtime.add("state", f"Connecting to ATEM at {body.ip}")
        return {"ok": True}

    @app.post("/api/setup/capture")
    async def setup_capture(body: CaptureSetupBody):
        check_setup()
        async with setup_change:
            backend = backends[args.backend]
            label = f"Capture device {body.index}"
            if body.backend is not None:
                devices = await asyncio.to_thread(enumerate_devices)
                selected = next((entry for entry in devices if entry["index"] == body.index
                                 and entry["backend"] == body.backend and entry["name"] == body.name), None)
                if selected is None:
                    raise HTTPException(409, "Capture device list changed. Refresh it and select again.")
                backend, label = selected["backend"], selected["name"]
            runtime.director.set_mode("off")
            runtime.director.clear_observations()
            source.select_device(body.index, backend, label, capture.clear_input)
            runtime.add("state", f"Selected capture device {label}")
        return {"ok": True}

    @app.post("/api/command")
    async def command(body: CommandBody):
        try:
            runtime.send(body.action, body.source)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/mode")
    async def mode(body: ModeBody):
        runtime.director.set_mode(body.mode)
        runtime.last_proposal = None
        runtime.add("state", f"Mode set to {body.mode.title()}")
        return {"ok": True}

    @app.post("/api/arm")
    async def arm():
        try:
            runtime.arm()
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/pause")
    async def pause():
        runtime.director.pause(runtime.director.fault)
        runtime.add("state", "Auto paused by operator")
        return {"ok": True}

    @app.post("/api/sermon-timer")
    async def sermon_timer(body: SermonTimerBody):
        if runtime.director.sermon_timer != body.enabled:
            runtime.director.set_sermon_timer(body.enabled)
            runtime.add("state", f"Sermon timer {'enabled' if body.enabled else 'disabled'}")
        return {"ok": True}

    @app.post("/api/auto-preview")
    async def auto_preview(body: AutoPreviewBody):
        runtime.set_auto_preview(body.enabled)
        return {"ok": True}

    @app.post("/api/simulate")
    async def simulate(body: SimulatorBody):
        if not runtime.switcher.simulated:
            raise HTTPException(404, "Simulation is disabled")
        if body.action == "capture":
            capture.paused = not capture.paused
        elif body.action == "inference":
            inference.paused = not inference.paused
        else:
            try:
                await bridge.simulate(body.action, body.source)
            except RuntimeError as exc:
                raise HTTPException(409, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/demo/framing")
    async def framing_demo():
        if not has_framing_demo or not runtime.switcher.simulated:
            raise HTTPException(404, "This walkthrough requires the Podium or Camera shake demo and a simulated ATEM")
        if demo_restart.locked():
            raise HTTPException(409, "Framing demo is restarting")
        async with demo_restart:
            if runtime.pending or runtime.dispatch or runtime.switcher.busy:
                raise HTTPException(409, "Wait for the switcher to finish")
            health = runtime.atem_health() or runtime.video_health()
            if health or capture.paused or inference.paused or runtime.switcher.suppress_next:
                raise HTTPException(409, health or "Restore capture, detection, and cut confirmation before replaying")
            preset = store.active
            preferred = next((cam for cam in preset.cameras if cam.role == "preferred" and cam.active and cam.enabled), None)
            if not preset.timing.framing or preferred is None:
                raise HTTPException(409, "Enable framing protection and a preferred camera in the active preset")

            runtime.director.set_mode("off")
            try:
                if runtime.switcher.program != preferred.source:
                    await bridge.simulate("panel", preferred.source)
                rewind_at = runtime.clock()
                source.rewind()
                for _ in range(80):
                    frame, detections = capture.latest, inference.latest
                    if (runtime.switcher.simulated and runtime.switcher.program == preferred.source and frame and detections
                            and frame.position < 2 and detections.captured >= rewind_at
                            and frame.captured >= rewind_at and not runtime.video_health()):
                        runtime.director.reset_for_replay()
                        runtime.director.set_sermon_timer(False)
                        runtime.director.set_mode("auto")
                        runtime.arm()
                        runtime.add("state", "Framing demo restarted from the preferred shot", preferred.source)
                        return {"ok": True}
                    await asyncio.sleep(.04)
            except (RuntimeError, ValueError) as exc:
                runtime.director.set_mode("off")
                raise HTTPException(409, str(exc)) from exc
            raise HTTPException(503, "Could not synchronize the demo video and simulator")

    @app.get("/api/presets")
    async def presets():
        return preset_snapshot()

    def preset_snapshot():
        return {"names": list(store.library.presets), "preset": store.active, "epoch": runtime.epoch,
                "camera_limit": MAX_CAMERAS}

    def check_preset_change():
        if runtime.pending or runtime.dispatch:
            raise HTTPException(409, "Wait for the switch to finish before changing presets")

    def updated():
        runtime.change_settings()
        return preset_snapshot()

    @app.put("/api/presets/active")
    async def save(body: SaveBody):
        check_preset_change()
        if body.epoch != runtime.epoch or body.preset.name != store.active.name:
            raise HTTPException(409, "The active preset changed. Reload calibration before saving.")
        store.save(body.preset)
        return updated()

    @app.post("/api/presets/activate")
    async def activate(body: NameBody):
        check_preset_change()
        try:
            store.activate(body.name)
        except KeyError as exc:
            raise HTTPException(404, "Preset not found") from exc
        return updated()

    def add_preset(preset):
        try:
            store.save(preset, replace=False)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return updated()

    @app.post("/api/presets/new")
    async def create(body: NameBody, duplicate: bool = False):
        check_preset_change()
        base = store.active if duplicate else sermon()
        try:
            preset = Preset.model_validate({**base.model_dump(), "name": body.name.strip()})
        except ValidationError as exc:
            raise HTTPException(422, "Enter a nonempty preset name up to 60 characters") from exc
        return add_preset(preset)

    @app.post("/api/presets/import")
    async def import_preset(preset: Preset):
        check_preset_change()
        return add_preset(preset)

    @app.get("/api/presets/export")
    async def export_preset():
        return JSONResponse(store.active.model_dump(),
                            headers={"Content-Disposition": 'attachment; filename="metal-director-preset.json"'})

    @app.post("/api/calibration/signal")
    async def learn_signal(region: CameraCrop):
        frame = capture.latest
        if frame is None or runtime.clock() - frame.captured > store.active.timing.frame_stale:
            raise HTTPException(409, "Wait for current capture")
        return {"hash": signal_fingerprint(crop(frame.pixels, region.crop))}

    return app


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--demo", action="store_true", help="Bundled Multiview with real person and face detection")
    inputs.add_argument("--playback", type=Path, help="Loop a recorded Multiview with the CPU detectors")
    inputs.add_argument("--device", type=int, help="OpenCV capture device index")
    inputs.add_argument("--setup", action="store_true", help="Open production setup without selecting a capture device")
    parser.add_argument("--demo-scene", choices=DEMO_SCENES, default="podium")
    detectors = parser.add_mutually_exclusive_group()
    detectors.add_argument("--scripted-detectors", action="store_true",
                           help="Use deterministic observations for the bundled demo tests")
    detectors.add_argument("--real-detectors", dest="scripted_detectors", action="store_false",
                           help=argparse.SUPPRESS)
    parser.set_defaults(scripted_detectors=False)
    parser.add_argument("--backend", choices=["auto", "avfoundation", "v4l2", "dshow", "msmf"], default="auto")
    parser.add_argument("--width", type=int, default=0)
    parser.add_argument("--height", type=int, default=0)
    parser.add_argument("--fps", type=float, default=0)
    parser.add_argument("--record", type=Path, help="Opt-in diagnostic Multiview recording (MP4, no audio)")
    parser.add_argument("--settings", type=Path, default=Path("local/presets.json"))
    parser.add_argument("--bridge-port", type=int, default=8766)
    parser.add_argument("--quiet", action="store_true", help="Only print warnings and errors")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.scripted_detectors and not args.demo:
        parser.error("--scripted-detectors requires --demo")
    if args.demo_scene != "podium" and (not args.demo or args.scripted_detectors):
        parser.error("Additional scenes require --demo with real detection")
    return args


def main():
    args = parse_args()
    level = logging.WARNING if args.quiet else logging.INFO
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        app = create_app(args)
    except (ValueError, OSError, cv2.error) as exc:
        raise SystemExit(str(exc)) from exc
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False, log_level=level)


if __name__ == "__main__":
    main()

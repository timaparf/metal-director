"""Optional Chrome smoke test of the simulator, UI calibration, and pre-air scenarios."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def await_value(reader, predicate, timeout=8):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = reader()
            if predicate(last):
                return last
        except httpx.HTTPError:
            pass
        time.sleep(.08)
    raise AssertionError(f"Condition not met. Last value: {last}")


@contextmanager
def process(args, env=None):
    with tempfile.TemporaryFile(mode="w+") as output:
        task = subprocess.Popen(args, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            yield
        except Exception:
            output.seek(0)
            print(output.read()[-7000:])
            raise
        finally:
            task.terminate()
            try:
                task.wait(timeout=6)
            except subprocess.TimeoutExpired:
                task.kill()
                task.wait()


def move(page, element, dx, dy):
    element.evaluate("(el) => el.scrollIntoView({block: 'center', inline: 'center'})")
    bounds = element.bounding_box()
    x = bounds["x"] + bounds["width"] / 2
    y = bounds["y"] + bounds["height"] / 2
    # Grab the part of a corner handle that lies within the video, even at an outer edge.
    if "handle" in (element.get_attribute("class") or ""):
        x, y = x - 2, y - 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y + dy, steps=5)
    page.mouse.up()


def calibrate(page):
    expect(page.locator(".camera .has-video")).to_have_count(5, timeout=12000)
    expect(page.locator("#program-pane .output-foot")).to_contain_text("Center Close")
    expect(page.locator("#preview-pane .output-foot")).to_contain_text("Stage Left")
    page.get_by_role("button", name="Calibration", exact=True).click()
    page.get_by_label("Camera", exact=True).select_option("4")
    active = page.locator("#regions .region.active")
    before = active.bounding_box()["width"]
    move(page, active.locator(".handle.se"), -15, -9)
    assert active.bounding_box()["width"] < before
    page.get_by_label("ATEM input ID").fill("6")
    page.get_by_label("Camera name").fill("Rear Room")
    page.get_by_role("checkbox", name="Check for images that are too bright or too dark").check()
    page.get_by_label("Face darkness cutoff").fill("60")
    page.get_by_label("Edit", exact=True).select_option("select")
    left = page.get_by_label("Left", exact=True)
    before = float(left.input_value())
    move(page, active, 14, 0)
    assert float(left.input_value()) > before
    move(page, active.locator(".handle.se"), -10, -10)
    expect(page.locator("#program-pane")).to_be_in_viewport()
    expect(page.locator("#preview-pane")).to_be_in_viewport()
    page.get_by_role("button", name="Save changes", exact=True).first.click()
    expect(page.get_by_role("status")).to_contain_text("Preset saved")


def person_overlay(page):
    toggle = page.get_by_role("checkbox", name="Person tracking")
    has_tracking_box = """(expected) => {
        const canvas = document.querySelector('.camera:nth-child(2) canvas')
        const pixels = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data
        for (let i = 0; i < pixels.length; i += 4) {
            if (pixels[i] === 88 && pixels[i + 1] === 231 && pixels[i + 2] === 255) return expected
        }
        return !expected
    }"""
    expect(toggle).to_be_checked()
    page.wait_for_function(has_tracking_box, arg=True)
    toggle.uncheck()
    page.wait_for_function(has_tracking_box, arg=False)
    page.reload()
    expect(page.locator(".camera .has-video")).to_have_count(5, timeout=12000)
    expect(toggle).not_to_be_checked()
    toggle.check()
    page.wait_for_function(has_tracking_box, arg=True)


def auto_start_feedback(page):
    page.get_by_role("button", name="Auto", exact=True).click()
    arm = page.locator("#arm")
    expect(arm).to_be_enabled()
    requests = []

    def intercept(route):
        requests.append(route.request.method)
        expect(arm).to_have_text("Starting Auto…")
        expect(arm).to_be_disabled()
        expect(arm).to_have_attribute("aria-busy", "true")
        expect(page.locator("#arm-state")).to_have_text("Starting")
        arm.evaluate("(button) => button.click()")
        if len(requests) == 1:
            route.fulfill(status=409, json={"detail": "Wait for the switcher to finish"})
        else:
            route.continue_()

    page.route("**/api/arm", intercept)
    arm.click()
    expect(page.locator("#director-detail")).to_have_text("Wait for the switcher to finish")
    expect(arm).to_be_enabled()
    arm.click()
    expect(arm).to_have_text("Auto armed")
    expect(arm).to_be_disabled()
    assert requests == ["POST", "POST"]
    page.unroute("**/api/arm", intercept)
    page.get_by_role("button", name="Pause Auto", exact=True).click()
    expect(arm).to_be_enabled()
    page.get_by_role("button", name="Off", exact=True).click()
    expect(arm).to_be_disabled()


def person_box_center(page):
    return page.locator(".camera:first-child canvas").evaluate("""canvas => {
        const {width, height} = canvas
        const pixels = canvas.getContext('2d').getImageData(0, 0, width, height).data
        let left = width, right = -1
        for (let i = 0; i < pixels.length; i += 4) {
            if (pixels[i] !== 88 || pixels[i + 1] !== 231 || pixels[i + 2] !== 255) continue
            const x = (i / 4) % width
            left = Math.min(left, x)
            right = Math.max(right, x)
        }
        return right < 0 ? null : (left + right) / (2 * width)
    }""")


def set_shot_timer(page, mode, minimum=None, duration=None, interval=None, wide_spacing=None):
    form = page.locator("#shot-timer-form")
    if not form.is_visible():
        page.locator(".shot-timer > summary").click()
    form.get_by_label("Interval").select_option(mode)
    if minimum is not None:
        form.get_by_label("Minimum on air (s)").fill(str(minimum))
    if duration is not None:
        form.get_by_label("Duration (s)").fill(str(duration))
    if interval is not None:
        form.get_by_label("From (s)").fill(str(interval[0]))
        form.get_by_label("To (s)").fill(str(interval[1]))
    if wide_spacing is not None:
        form.get_by_label("Wide shot spacing").select_option(wide_spacing)
    form.get_by_role("button", name="Save timer").click()
    expect(page.get_by_role("status")).to_contain_text("Shot timer saved")


def manual(page, view):
    page.get_by_role("button", name="Select Stage Right on Preview").click()
    expect(page.locator("#preview-pane .output-foot")).to_contain_text("Stage Right")
    expect(page.locator("#program-pane .output-foot")).to_contain_text("Center Close")
    page.get_by_role("button", name="CUT Preview → Program", exact=True).click()
    expect(page.locator("#program-pane .output-foot")).to_contain_text("Stage Right")
    page.locator("#transition").click()
    expect(page.locator("#program-pane .output-foot")).to_contain_text("Center Close")
    page.locator("#direct-source").select_option("3")
    page.get_by_role("button", name="Cut direct").click()
    expect(page.locator("#program-pane .output-foot")).to_contain_text("Stage Wide")
    page.locator("#simulator").locator("summary").click()
    page.locator("#panel-source").select_option("1")
    page.get_by_role("button", name="Panel cut").click()
    expect(page.locator("#program-pane .output-foot")).to_contain_text("Center Close")
    assert view()["director"]["manual_left"] > 0


def main():
    port, bridge_port = free_port(), free_port()
    while port == bridge_port:
        bridge_port = free_port()
    base = f"http://127.0.0.1:{port}"
    bridge_url = f"http://127.0.0.1:{bridge_port}"
    env = {**os.environ, "ATEM_PORT": str(bridge_port), "ATEM_MODE": "simulated"}
    with ExitStack() as stack:
        work = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        saved = work / "presets.json"
        stack.enter_context(process(["node", "control/dist/server.js"], env))
        client = stack.enter_context(httpx.Client(base_url=base, trust_env=False))
        control = stack.enter_context(httpx.Client(base_url=bridge_url, trust_env=False))
        playwright = stack.enter_context(sync_playwright())
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROME_EXECUTABLE"), headless=True)
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))

        def view():
            response = client.get("/api/state")
            response.raise_for_status()
            return response.json()

        def post(path, value=None, method="POST"):
            print_errors = client.request(method, "/api/" + path, json=value)
            print_errors.raise_for_status()
            return print_errors.json()

        def set_timing(**kwargs):
            payload = client.get("/api/presets").json()
            payload["preset"]["timing"].update(kwargs)
            post("presets/active", {"preset": payload["preset"], "epoch": payload["epoch"]}, "PUT")

        def mode(which):
            post("mode", {"mode": which})

        def sim(action, source=None):
            post("simulate", {"action": action, "source": source})

        def open_dashboard(*source, scripted=True, settings_file=None):
            detector_flags = ["--scripted-detectors"] if scripted else []
            return process([sys.executable, "-m", "director", "--port", str(port), "--bridge-port",
                            str(bridge_port), "--settings", str(settings_file or saved), *source, *detector_flags])

        def ready():
            return await_value(view, lambda s: s["health"] is None, timeout=15)

        def fault(message):
            state = await_value(view, lambda s: s["director"]["fault"] == message)
            assert not state["director"]["armed"]
            return state

        with open_dashboard("--demo"):
            ready()
            page.goto(base)
            expect(page.locator(".camera .has-video")).to_have_count(5, timeout=12000)
            presets = page.get_by_label("Active preset")
            presets.select_option("ATEM Mini Pro / Pro ISO")
            expect(page.locator(".camera")).to_have_count(4)
            expect(page.get_by_role("button", name="Select HDMI 4 on Preview")).to_contain_text("IN 04")
            presets.select_option("ATEM Mini Extreme (10 views)")
            expect(page.locator(".camera")).to_have_count(8)
            expect(page.get_by_role("button", name="Select HDMI 8 on Preview")).to_contain_text("IN 08")
            presets.select_option("Sermon")
            expect(page.locator(".camera .has-video")).to_have_count(5)
            print("PASS ATEM Mini layouts: four and eight HDMI tiles selectable in the dashboard")
            auto_start_feedback(page)
            print("PASS Auto controls: pending feedback, blocked repeat clicks, reason on rejection, confirmed arm")
            person_overlay(page)
            set_shot_timer(page, "random", minimum=3, interval=(11, 17), wide_spacing="fallback")
            expect(page.locator("#shot-timer-summary")).to_have_text("11–17 s")
            calibrate(page)
            print("PASS monitor and calibration: five tiles, person box toggle, crop resize, return move/resize, mapping, save")

        with open_dashboard("--demo"):
            ready()
            page.goto(base)
            expect(page.get_by_role("button", name="Select Rear Room on Preview")).to_contain_text("IN 06")
            page.get_by_role("button", name="Calibration", exact=True).click()
            page.get_by_label("Camera", exact=True).select_option("4")
            expect(page.get_by_role("checkbox", name="Check for images that are too bright or too dark")).to_be_checked()
            expect(page.get_by_label("Face darkness cutoff")).to_have_value("60")
            page.get_by_role("button", name="Monitor", exact=True).click()
            expect(page.locator("#shot-timer-summary")).to_have_text("11–17 s")
            page.locator(".shot-timer > summary").click()
            expect(page.get_by_label("Wide shot spacing")).to_have_value("fallback")
            manual(page, view)
            print("PASS manual: restart reload, Preview, CUT, transition, direct cut, panel takeover")
            post("presets/new", {"name": "Rehearsal"}, "POST")
            assert client.get("/api/presets/export").json()["name"] == "Rehearsal"
            duplicate = post("presets/new?duplicate=true", {"name": "Rehearsal copy"})
            assert duplicate["preset"]["name"] == "Rehearsal copy"
            imported = duplicate["preset"]
            imported["name"] = "Imported"
            post("presets/import", imported)
            imported["name"] = "Invalid"
            imported["cameras"][4]["source"] = imported["cameras"][0]["source"]
            assert client.post("/api/presets/import", json=imported).status_code == 422
            set_timing(manual_hold=.5, min_gap=.1, frame_stale=.5, detection_stale=.65,
                       confirm_timeout=.6)
            guard = control.get("/state").json()
            assert control.post("/command", json={"action": "direct", "source": 2, "expectedProgram": 4,
                                                "guard": guard["guard"]}).status_code == 409
            print("PASS presets and bridge: create, duplicate, export, import, invalid import, stale Program guard")

        with open_dashboard("--demo"):
            ready()
            page.goto(base)
            page.get_by_role("button", name="Suggest", exact=True).click()
            expect(page.locator("#proposal")).to_contain_text("Stage Wide", timeout=14000)
            await_value(view, lambda s: s["capture"]["position"] > 14, timeout=16)
            log = view()["log"]
            assert view()["switcher"]["program"] == 1
            assert len([entry for entry in log if entry["kind"] == "suggested"]) == 1
            assert not any(entry["kind"] == "executed" for entry in log)
            print("PASS Suggest: one framing recommendation through exit and brief re-entry, zero cuts")

        with open_dashboard("--demo"):
            ready()
            assert view()["director"]["mode"] == "off"
            page.goto(base)
            set_timing(manual_hold=12)
            await_value(view, lambda s: s["capture"]["position"] > 8, timeout=12)
            sim("panel", 2)
            state = await_value(view, lambda s: s["switcher"]["program"] == 2)
            assert state["director"]["manual_left"] > 10
            page.get_by_role("button", name="Run framing demo", exact=True).click()
            state = await_value(view, lambda s: s["director"]["armed"])
            assert state["switcher"]["program"] == 1
            assert state["capture"]["position"] < 2
            assert state["director"]["manual_left"] == 0
            expect(page.locator("#program-pane .output-foot")).to_contain_text("Stage Wide", timeout=13000)
            assert view()["capture"]["position"] < 7.3
            await_value(view, lambda s: 12.25 < s["capture"]["position"] < 14)
            assert view()["switcher"]["program"] == 3
            expect(page.locator("#program-pane .output-foot")).to_contain_text("Center Close", timeout=13000)
            cuts = [entry["source"] for entry in reversed(view()["log"]) if entry["kind"] == "executed"]
            assert cuts == [3, 1]
            set_timing(framing=False, manual_hold=.5)
            ready()
            post("arm")
            set_shot_timer(page, "fixed", minimum=1.1, duration=1.2)
            expect(page.locator("#shot-timer-summary")).to_have_text("1.2 s")
            sermon_timer = page.get_by_role("switch", name="Sermon timer", exact=True)
            expect(sermon_timer).not_to_be_checked()
            await_value(view, lambda s: s["director"]["shot_age"] > 1.3)
            assert view()["switcher"]["program"] == 1
            sermon_timer.check()
            await_value(view, lambda s: s["switcher"]["program"] == 2, timeout=5)
            assert view()["director"]["armed"]
            sermon_timer.uncheck()
            await_value(view, lambda s: not s["director"]["sermon_timer"])
            assert view()["director"]["armed"]
            sermon_timer.check()
            sim("panel", 1)
            await_value(view, lambda s: s["director"]["reason"] == "Manual Program hold")
            sim("capture")
            fault("Capture is stale")
            sim("capture")
            ready()
            assert not view()["director"]["armed"]
            post("arm")
            sim("inference")
            fault("Detections are stale")
            sim("inference")
            ready()
            assert not view()["director"]["armed"]
            post("arm")
            sim("connection")
            fault("ATEM disconnected")
            sim("connection")
            ready()
            assert not view()["director"]["armed"]
            post("arm")
            sim("confirm")
            fault("Cut confirmation timed out")
            assert view()["switcher"]["program"] == 1
            print("PASS Auto: restart from alternate, early wide cut, stable return, live shot timer, recovery")

        with open_dashboard("--demo", scripted=False):
            state = ready()
            assert state["detection"]["label"] == "YOLOX-Nano + YuNet"
            post("presets/new", {"name": "Detector demo"})
            ready()
            page.goto(base)
            expect(page.locator(".camera .has-video")).to_have_count(5)
            page.get_by_role("button", name="Auto", exact=True).click()
            expect(page.locator("#director-detail")).to_have_text("Press Resume Auto to enable framing protection")
            page.get_by_role("button", name="Run framing demo", exact=True).click()
            expect(page.get_by_role("status")).to_contain_text("Framing demo started")
            centered = await_value(lambda: person_box_center(page), lambda x: x is not None and .32 < x < .65, timeout=3)
            at_edge = await_value(lambda: person_box_center(page), lambda x: x is not None and x > centered + .18)
            expect(page.locator("#program-pane .output-foot")).to_contain_text("Stage Wide")
            await_value(view, lambda s: 8 < s["capture"]["position"] < 10)
            await_value(lambda: person_box_center(page), lambda x: x is None)
            expect(page.locator("#program-pane .output-foot")).to_contain_text("Center Close", timeout=14000)
            print(f"PASS real detector: rendered box moved from {centered:.2f} to {at_edge:.2f}, vanished off-shot, followed cut and return")

        with open_dashboard("--demo", "--demo-scene", "stability", scripted=False, settings_file=work / "shake.json"):
            ready()
            page.goto(base)
            page.get_by_role("button", name="Run framing demo", exact=True).click()
            expect(page.locator(".camera:first-child .shot-checks")).to_contain_text("Camera moving", timeout=9000)
            expect(page.locator("#program-pane .output-foot")).to_contain_text("Stage Wide")
            state = view()
            assert any(entry["kind"] == "executed" and entry["reason"] == "Camera shake or fast movement"
                       for entry in state["log"])
            expect(page.locator("#program-pane .output-foot")).to_contain_text("Center Close", timeout=11000)
            print("PASS camera shake demo: movement warning, confirmed fallback, and confirmed steady return")
        assert not errors, errors


if __name__ == "__main__":
    main()

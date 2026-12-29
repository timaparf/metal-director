"""Measure a loop of real-detector playback through the running dashboard."""
import argparse
import json
import time

import httpx
import numpy as np


def percentile(values):
    return {f"p{q}": round(float(np.percentile(values, q)), 1) for q in (50, 95)} if values else {}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--duration", type=float, default=18)
    parser.add_argument("--wide-source", type=int, default=3)
    args = parser.parse_args()
    with httpx.Client(base_url=args.url, trust_env=False) as client:
        deadline = time.monotonic() + 85
        while True:
            try:
                response = client.get("/api/state")
                response.raise_for_status()
                state = response.json()
            except httpx.HTTPError:
                if time.monotonic() > deadline:
                    raise SystemExit("Dashboard did not become reachable")
                time.sleep(.12)
                continue
            capture, detect = state["capture"], state["detection"]
            if "Scripted" in detect["label"]:
                raise SystemExit("Start recorded playback with the actual detectors")
            if state["health"] is None and (capture["position"] or 0) < 2:
                break
            if time.monotonic() > deadline:
                raise SystemExit("Waiting for current playback near the start timed out")
            time.sleep(.12)

        response = client.post("/api/mode", json={"mode": "suggest"})
        response.raise_for_status()
        start_position = capture["position"]
        stop = time.monotonic() + args.duration + 3
        processing_ms, frame_ms, detect_age_ms, fps = [], [], [], []
        wide_person, wide_face, wide_eligible = [], [], 0
        observations = set()
        proposals = {}
        first_edge = None
        wide_source = str(args.wide_source)
        wide_size = []
        while time.monotonic() < stop:
            state = client.get("/api/state").json()
            capture, detect, auto = state["capture"], state["detection"], state["director"]
            position = capture["position"]
            if position >= start_position + args.duration or position < start_position:
                break
            if capture["live"]:
                frame_ms.append(capture["age"] * 1000)
                fps.append(capture["fps"])
            if detect["status"] == "Current" and detect["frame_seq"] not in observations:
                observations.add(detect["frame_seq"])
                processing_ms.append(detect["elapsed"] * 1000)
                detect_age_ms.append(detect["age"] * 1000)
                wide = detect["shots"].get(wide_source, {})
                if wide.get("person"):
                    wide_person.append(wide["person"]["h"])
                if wide.get("face"):
                    wide_face.append(wide["face"]["h"])
                if auto["eligibility"].get(wide_source, {}).get("eligible"):
                    wide_eligible += 1
                if not wide_size:
                    preset = client.get("/api/presets").json()["preset"]
                    cam = next(cam for cam in preset["cameras"] if cam["source"] == args.wide_source)
                    wide_size = [round(capture["width"] * cam["crop"]["w"]), round(capture["height"] * cam["crop"]["h"])]
            if first_edge is None and "exit boundary" in auto["reason"]:
                first_edge = position
            if auto["proposal"]:
                proposal = auto["proposal"]
                proposals.setdefault(proposal["kind"], {**proposal, "position_s": round(position, 3)})
            time.sleep(.04)

        client.post("/api/mode", json={"mode": "off"}).raise_for_status()
        print(json.dumps({
            "detectors": detect["label"], "format": [capture["width"], capture["height"]],
            "wide_crop": wide_size, "observations": len(observations), "median_capture_fps": round(float(np.median(fps)), 1),
            "capture_frame_age_ms": percentile(frame_ms), "inference_ms": percentile(processing_ms),
            "detection_age_at_probe_ms": percentile(detect_age_ms), "wide_person_count": len(wide_person),
            "wide_face_count": len(wide_face), "wide_eligible_count": wide_eligible,
            "median_wide_person_height_px": round(float(np.median(wide_person) * wide_size[1]), 1) if wide_person else None,
            "median_wide_face_height_px": round(float(np.median(wide_face) * wide_size[1]), 1) if wide_face else None,
            "first_edge_s": first_edge, "first_proposals": list(proposals.values()),
            "program_source": state["switcher"]["program"],
        }, indent=2))


if __name__ == "__main__":
    main()

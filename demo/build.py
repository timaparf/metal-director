"""Assemble a five-camera demo from a source clip. See README for the source."""
import argparse
from pathlib import Path
import subprocess

import cv2
import numpy as np


def close_center(t):
    points = [(0, .254), (5, .254), (6, .128), (7, .055), (7.6, .548),
              (11, .548), (11.15, .254), (11.9, .254), (12.15, .548),
              (15, .548), (15.4, .254), (69, .254)]
    return float(np.interp(t, *zip(*points)))


def view(image, cx, fy, width):
    h, w = image.shape[:2]
    samples = round(width * w)
    x = max(0, min(w - samples, round(cx * w - samples / 2)))
    y = max(0, min(h - samples, round(fy * h)))
    return cv2.resize(image[y:y + samples, x:x + samples], (480, 270), interpolation=cv2.INTER_AREA)


def balanced_view(image, cx, top, width):
    h, w = image.shape[:2]
    sw = round(width * w)
    sh = min(h, round(sw * 9 / 16))
    x = max(0, min(w - sw, round(cx * w - sw / 2)))
    y = max(0, min(h - sh, round(top * h)))
    return cv2.resize(image[y:y + sh, x:x + sw], (480, 270), interpolation=cv2.INTER_AREA)


def demo_angles(frame, t, scene):
    if scene == "podium":
        return [view(frame, close_center(t), .04, .27), view(frame, .275, .04, .36),
                view(frame, .5, 0, 1), view(frame, .25, .02, .42), view(frame, .58, 0, .80)]
    if scene == "seminar":
        return [balanced_view(frame, *angle) for angle in [
            (.29, .10, .30), (.29, .07, .41), (.5, 0, 1), (.34, .18, .37), (.5, .10, .8),
        ]]
    if scene == "lectern":
        return [balanced_view(frame, *angle) for angle in [
            (.56, .005, .59), (.53, 0, .73), (.5, 0, 1), (.58, .095, .64), (.5, .08, .85),
        ]]
    angles = [balanced_view(frame, *angle) for angle in [
        (.34, .03, .63), (.36, .04, .70), (.5, 0, 1), (.36, .015, .74), (.5, .1, .8),
    ]]
    if 4 <= t < 8:
        # Oscillate the entire close tile while the other four angles stay untouched.
        x = 15 * np.sin(2 * np.pi * 2.4 * t)
        y = 10 * np.cos(2 * np.pi * 2.4 * t)
        matrix = np.float32([[1, 0, x], [0, 1, y]])
        angles[0] = cv2.warpAffine(angles[0], matrix, (480, 270), borderMode=cv2.BORDER_REFLECT_101)
    return angles


def build(source, output, scene="podium"):
    device = cv2.VideoCapture(str(source))
    total = int(device.get(cv2.CAP_PROP_FRAME_COUNT))
    fps = 15
    if not device.isOpened() or total < fps:
        raise RuntimeError("Could not open the demo source video")
    source_fps = device.get(cv2.CAP_PROP_FPS)
    duration = {"podium": 68, "stability": 14, "seminar": 14, "lectern": 16}[scene]
    source_index = -1
    args = ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", "1920x1080", "-r", str(fps), "-i", "-", "-an", "-c:v", "libx264", "-threads", "4",
            "-preset", "fast", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
        for index in range(fps * duration):
            if scene == "podium":
                ok, frame = device.read()
                if not ok:
                    device.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    ok, frame = device.read()
            else:
                target = min(total - 1, round(index * source_fps / fps))
                while source_index < target:
                    if not device.grab():
                        raise RuntimeError("Could not advance the demo source")
                    source_index += 1
                ok, frame = device.retrieve()
            if not ok:
                raise RuntimeError("Could not decode the demo source")
            t = index / fps
            angles = demo_angles(frame, t, scene)
            canvas = np.full((1080, 1920, 3), (20, 18, 17), dtype=np.uint8)
            canvas[:540, :960] = cv2.resize(angles[1], (960, 540))
            canvas[:540, 960:] = cv2.resize(angles[0], (960, 540))
            for idx, tile in enumerate(angles):
                x, y = (idx % 4) * 480, 540 + (idx // 4) * 270
                canvas[y:y + 270, x:x + 480] = tile
            for x, y, label in [(0, 0, "PREVIEW"), (960, 0, "PROGRAM")] + [
                ((i % 4) * 480, 540 + (i // 4) * 270, f"CAM {i + 1}") for i in range(5)
            ]:
                cv2.rectangle(canvas, (x + 7, y + 9), (x + 108, y + 32), (25, 24, 24), -1)
                cv2.putText(canvas, label, (x + 13, y + 26), cv2.FONT_HERSHEY_SIMPLEX,
                            .50, (235, 232, 228), 1, cv2.LINE_AA)
            cv2.line(canvas, (0, 539), (1919, 539), (17, 16, 16), 2)
            cv2.line(canvas, (959, 0), (959, 539), (17, 16, 16), 2)
            for edge in (480, 960, 1440):
                cv2.line(canvas, (edge, 540), (edge, 1079), (17, 16, 16), 2)
            cv2.line(canvas, (0, 810), (1919, 810), (17, 16, 16), 2)
            encoder.stdin.write(canvas.tobytes())
        encoder.stdin.close()
        if encoder.wait() != 0:
            raise RuntimeError("ffmpeg failed while encoding the demo")
    device.release()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, nargs="?")
    parser.add_argument("--scene", choices=["podium", "stability", "seminar", "lectern"], default="podium")
    args = parser.parse_args()
    default = Path("demo/multiview.mp4" if args.scene == "podium" else f"demo/{args.scene}.mp4")
    build(args.source, args.output or default, args.scene)

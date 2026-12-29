"""Estimate coherent camera movement from background features outside the subject."""
from collections import deque

import cv2
import numpy as np


class CameraMotion:
    width, height = 256, 144
    diagonal = float(np.hypot(width, height))
    window = .24
    still_dwell = .4

    def __init__(self):
        self.previous = None
        self.recent = deque()
        self._quiet_since = None
        self.background_still = False

    def reset(self):
        self.previous = None
        self.recent.clear()
        self._clear_stillness()

    def _clear_stillness(self):
        self._quiet_since = None
        self.background_still = False

    def measure(self, pixels, person, captured, position, crop):
        w, h = self.width, self.height
        gray = cv2.cvtColor(cv2.resize(pixels, (w, h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        mask = np.zeros_like(gray)
        # Multiview borders, tallies and input-name graphics can be stationary over a moving picture.
        mask[round(.13 * h):round(.87 * h), round(.06 * w):round(.94 * w)] = 255
        mask[round(.73 * h):, round(.27 * w):round(.73 * w)] = 0  # ATEM's centered input label.
        if person:
            x0, x1 = max(0, round((person.x - .035) * w)), min(w, round((person.x + person.w + .035) * w))
            y0, y1 = max(0, round((person.y - .035) * h)), min(h, round((person.y + person.h + .035) * h))
            mask[y0:y1, x0:x1] = 0

        previous = self.previous
        self.previous = gray, mask, captured, position, crop
        if previous is None:
            return None
        old, old_mask, old_time, old_position, old_crop = previous
        age = captured - old_time
        if crop != old_crop or position < old_position or not 0 < age <= .35:
            self.recent.clear()
            self._clear_stillness()
            return None
        background = old_mask & mask
        movement = self._motion(old, gray, background)
        while self.recent and self.recent[0][0] < captured - self.window:
            self.recent.popleft()
        if movement is not None:
            self.recent.append((captured, movement / (age * self.diagonal)))
            self._clear_stillness()
        elif self._background_matches(old, gray, background):
            if self._quiet_since is None:
                self._quiet_since = old_time
            self.background_still = captured - self._quiet_since >= self.still_dwell
        else:
            self._clear_stillness()
        return max((value for _, value in self.recent), default=None)

    @staticmethod
    def _background_matches(old, current, mask):
        exposed = mask != 0
        if np.count_nonzero(exposed) < old.size * .12:
            return False
        # A plain wall can lack corners while still having enough tonal variation to compare.
        contrast = cv2.meanStdDev(old, mask=mask)[1][0, 0]
        if contrast < 4:
            return False
        difference = cv2.absdiff(old, current)[exposed]
        return np.mean(difference) <= 1.2 and np.mean(difference > 3) <= .05

    def _motion(self, old, current, mask):
        points = cv2.goodFeaturesToTrack(old, 80, .004, 5, mask=mask)
        if points is None or len(points) < 8:
            return None
        moved, status, _ = cv2.calcOpticalFlowPyrLK(old, current, points, None, winSize=(19, 19), maxLevel=2)
        if moved is None or status is None:
            return None
        valid = status.ravel() == 1
        before, after = points[valid, 0], moved[valid, 0]
        if len(before) < 8:
            return None
        affine, inliers = cv2.estimateAffinePartial2D(before, after, method=cv2.RANSAC,
                                                     ransacReprojThreshold=1.7, maxIters=150)
        if affine is None or inliers is None:
            return None
        background = before[inliers.ravel() == 1]
        if (len(background) < max(8, len(before) * .62)
                or np.ptp(background[:, 0]) < self.width * .25
                or np.ptp(background[:, 1]) < self.height * .20):
            return None
        # Sample the tile, including edges where camera roll is most visible.
        grid = np.array([[.2, .2], [.8, .2], [.5, .5], [.2, .8], [.8, .8]]) * (self.width, self.height)
        displacement = grid @ affine[:, :2].T + affine[:, 2] - grid
        return float(np.median(np.linalg.norm(displacement, axis=1)))

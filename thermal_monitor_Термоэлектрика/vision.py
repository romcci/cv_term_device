from __future__ import annotations

import threading
import time
from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

import cv2
import numpy as np


def now_ts() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


@dataclass
class MarkerRuntime:
    state: str = 'unknown'
    metric: float = 0.0
    l_value: float = 0.0
    filtered_l_value: float = 0.0
    candidate_state: str | None = None
    candidate_count: int = 0
    last_change_at: str | None = None
    darkening_start_at: str | None = None
    blackening_at: str | None = None


class VisionEngine:
    def __init__(
        self,
        config: dict[str, Any],
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_sample: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.on_event = on_event
        self.on_sample = on_sample
        self.cap: cv2.VideoCapture | None = None
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.latest_jpeg: bytes | None = None
        self.status: dict[str, Any] = {
            'camera_ok': False,
            'fps': 0.0,
            'updated_at': None,
            'updated_monotonic': 0.0,
            'frame_width': 0,
            'frame_height': 0,
            'restart_count': 0,
            'consecutive_failures': 0,
        }
        self.config: dict[str, Any] = {}
        self.marker_cfg: dict[str, Any] = {}
        self.runtime = MarkerRuntime()
        self.history_l: deque[dict[str, Any]] = deque(maxlen=3600)
        self.history_metric: deque[dict[str, Any]] = deque(maxlen=3600)
        self.last_sample_at = 0.0
        self.update_config(config)

    def update_config(self, config: dict[str, Any]) -> None:
        with self.lock:
            self.config = deepcopy(config)
            self.marker_cfg = deepcopy(config.get('marker', {}))
            maxlen = int(config.get('history_max_samples', 3600))
            self.history_l = deque(list(self.history_l)[-maxlen:], maxlen=maxlen)
            self.history_metric = deque(list(self.history_metric)[-maxlen:], maxlen=maxlen)
            if self.cap is not None:
                self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(config.get('width', 1280)))
                self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(config.get('height', 720)))
                self.cap.set(cv2.CAP_PROP_FPS, int(config.get('fps', 15)))

    def get_config(self) -> dict[str, Any]:
        with self.lock:
            return deepcopy(self.config)

    def _open_capture(self) -> cv2.VideoCapture | None:
        with self.lock:
            cfg = deepcopy(self.config)
        cap = cv2.VideoCapture(int(cfg.get('camera_index', 0)), cv2.CAP_V4L2)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(cfg.get('width', 1280)))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(cfg.get('height', 720)))
        cap.set(cv2.CAP_PROP_FPS, int(cfg.get('fps', 15)))
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        return cap

    def start(self) -> None:
        self.cap = self._open_capture()
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=2)
        if self.cap is not None:
            self.cap.release()
            self.cap = None

    def get_latest_jpeg(self) -> bytes | None:
        with self.lock:
            return self.latest_jpeg

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                'camera': dict(self.status),
                'marker': {
                    'id': self.marker_cfg.get('id', 'MARKER'),
                    'roi': list(self.marker_cfg.get('roi', [0, 0, 100, 100])),
                    'state': self.runtime.state,
                    'metric': round(self.runtime.metric, 4),
                    'l_value': round(self.runtime.l_value, 2),
                    'filtered_l_value': round(self.runtime.filtered_l_value, 2),
                    'last_change_at': self.runtime.last_change_at,
                    'darkening_start_at': self.runtime.darkening_start_at,
                    'blackening_at': self.runtime.blackening_at,
                },
            }

    def history_snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {'lightness': list(self.history_l), 'metric': list(self.history_metric)}

    def get_health(self) -> dict[str, Any]:
        with self.lock:
            updated = float(self.status.get('updated_monotonic') or 0.0)
            return {
                'camera_ok': bool(self.status.get('camera_ok')),
                'updated_monotonic': updated,
                'stale_seconds': max(0.0, time.monotonic() - updated) if updated else None,
                'restart_count': int(self.status.get('restart_count', 0)),
                'consecutive_failures': int(self.status.get('consecutive_failures', 0)),
            }

    def _reopen_capture(self) -> None:
        old = self.cap
        try:
            if old is not None:
                old.release()
        except Exception:
            pass
        self.cap = self._open_capture()
        with self.lock:
            self.status['camera_ok'] = False
            self.status['updated_at'] = now_ts()
            self.status['restart_count'] = int(self.status.get('restart_count', 0)) + 1
            self.status['consecutive_failures'] = 0

    def _clamp_roi(self, x: int, y: int, w: int, h: int, frame_w: int, frame_h: int) -> tuple[int, int, int, int]:
        min_size = 20
        x = max(0, min(int(x), max(0, frame_w - min_size)))
        y = max(0, min(int(y), max(0, frame_h - min_size)))
        max_w = max(min_size, frame_w - x)
        max_h = max(min_size, frame_h - y)
        w = max(min_size, min(int(w), max_w))
        h = max(min_size, min(int(h), max_h))
        return x, y, w, h

    def _center_crop(self, frame: np.ndarray, x: int, y: int, w: int, h: int, crop_factor: float) -> np.ndarray:
        cx = x + w / 2.0
        cy = y + h / 2.0
        nw = max(4, int(w * crop_factor))
        nh = max(4, int(h * crop_factor))
        nx = int(cx - nw / 2.0)
        ny = int(cy - nh / 2.0)
        frame_h, frame_w = frame.shape[:2]
        nx, ny, nw, nh = self._clamp_roi(nx, ny, nw, nh, frame_w, frame_h)
        return frame[ny:ny + nh, nx:nx + nw]

    def _compute_progress(self, l_value: float) -> float:
        light = float(self.marker_cfg.get('light_l_ref', 210.0))
        dark = float(self.marker_cfg.get('dark_l_ref', 85.0))
        sensitivity_scale = float(self.marker_cfg.get('sensitivity_scale', 1.12))
        sensitivity_bias = float(self.marker_cfg.get('sensitivity_bias', 0.02))
        denom = max(1.0, light - dark)
        base = (light - l_value) / denom
        return max(0.0, min(1.0, base * sensitivity_scale + sensitivity_bias))

    def _emit_event(self, event_type: str, old_state: str, new_state: str, metric: float, l_value: float) -> None:
        if self.on_event is not None:
            self.on_event({
                'ts': now_ts(),
                'event_type': event_type,
                'old_state': old_state,
                'new_state': new_state,
                'metric': round(metric, 4),
                'l_value': round(l_value, 2),
            })

    def _transition(self, new_state: str, metric: float, l_value: float) -> None:
        old_state = self.runtime.state
        self.runtime.state = new_state
        self.runtime.metric = metric
        self.runtime.l_value = l_value
        self.runtime.last_change_at = now_ts()
        if old_state == 'unknown':
            self._emit_event('init', old_state, new_state, metric, l_value)
            return
        if old_state == 'light' and new_state == 'darkening':
            self.runtime.darkening_start_at = self.runtime.last_change_at
            self.runtime.blackening_at = None
            self._emit_event('darkening_start', old_state, new_state, metric, l_value)
        elif old_state == 'darkening' and new_state == 'black':
            self.runtime.blackening_at = self.runtime.last_change_at
            self._emit_event('blackening', old_state, new_state, metric, l_value)
        elif old_state == 'black' and new_state == 'recovering':
            self._emit_event('recovery_start', old_state, new_state, metric, l_value)
        elif old_state == 'recovering' and new_state == 'light':
            self.runtime.darkening_start_at = None
            self.runtime.blackening_at = None
            self._emit_event('recovery_end', old_state, new_state, metric, l_value)
        else:
            self._emit_event('state_change', old_state, new_state, metric, l_value)

    def _apply_state_machine(self, metric: float, l_value: float, stable_frames: int) -> None:
        start_thr = float(self.marker_cfg.get('start_threshold', 0.26))
        black_thr = float(self.marker_cfg.get('black_threshold', 0.68))
        recover_thr = float(self.marker_cfg.get('recover_threshold', 0.18))

        if self.runtime.state == 'unknown':
            self._transition('black' if metric >= black_thr else 'light', metric, l_value)
            return

        target_state = self.runtime.state
        if self.runtime.state == 'light' and metric >= start_thr:
            target_state = 'darkening'
        elif self.runtime.state == 'darkening' and metric >= black_thr:
            target_state = 'black'
        elif self.runtime.state == 'black' and metric <= start_thr:
            target_state = 'recovering'
        elif self.runtime.state == 'recovering' and metric <= recover_thr:
            target_state = 'light'
        elif self.runtime.state == 'darkening' and metric < recover_thr:
            target_state = 'light'
        elif self.runtime.state == 'recovering' and metric > black_thr:
            target_state = 'black'

        if target_state == self.runtime.state:
            self.runtime.candidate_state = None
            self.runtime.candidate_count = 0
            self.runtime.metric = metric
            self.runtime.l_value = l_value
            return

        if self.runtime.candidate_state != target_state:
            self.runtime.candidate_state = target_state
            self.runtime.candidate_count = 1
        else:
            self.runtime.candidate_count += 1

        self.runtime.metric = metric
        self.runtime.l_value = l_value

        if self.runtime.candidate_count >= stable_frames:
            self.runtime.candidate_state = None
            self.runtime.candidate_count = 0
            self._transition(target_state, metric, l_value)

    def _run(self) -> None:
        frame_counter = 0
        t0 = time.time()
        consecutive_failures = 0
        last_success = time.monotonic()
        failure_reopen_threshold = 8
        while not self.stop_event.is_set():
            if self.cap is None:
                self._reopen_capture()
                time.sleep(0.2)
                continue
            ok, frame = self.cap.read()
            if not ok or frame is None:
                consecutive_failures += 1
                with self.lock:
                    self.status['camera_ok'] = False
                    self.status['updated_at'] = now_ts()
                    self.status['consecutive_failures'] = consecutive_failures
                if consecutive_failures >= failure_reopen_threshold:
                    self._reopen_capture()
                    consecutive_failures = 0
                    time.sleep(0.3)
                else:
                    time.sleep(0.08)
                continue

            consecutive_failures = 0
            last_success = time.monotonic()

            with self.lock:
                cfg = deepcopy(self.config)
                stable_frames = int(cfg.get('stable_frames', 4))
                crop_factor = float(cfg.get('crop_factor', 0.6))
                jpeg_quality = int(cfg.get('jpeg_quality', 80))
                sample_interval = float(cfg.get('sample_interval_sec', 1.0))
                marker_cfg = deepcopy(self.marker_cfg)

            frame_h, frame_w = frame.shape[:2]
            x, y, w, h = self._clamp_roi(*marker_cfg.get('roi', [0, 0, 100, 100]), frame_w, frame_h)
            lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
            roi = self._center_crop(lab, x, y, w, h, crop_factor)
            if roi.size == 0:
                time.sleep(0.03)
                continue
            l_value = float(np.mean(roi[:, :, 0]))
            metric = self._compute_progress(l_value)
            self._apply_state_machine(metric, l_value, stable_frames)

            frame_counter += 1
            dt = time.time() - t0
            fps = frame_counter / max(dt, 1e-6)
            gray_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            display_frame = cv2.cvtColor(gray_frame, cv2.COLOR_GRAY2BGR)
            ok_jpg, jpg = cv2.imencode('.jpg', display_frame, [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_quality])
            with self.lock:
                self.status = {
                    'camera_ok': True,
                    'fps': round(fps, 1),
                    'updated_at': now_ts(),
                    'updated_monotonic': last_success,
                    'frame_width': frame_w,
                    'frame_height': frame_h,
                    'restart_count': int(self.status.get('restart_count', 0)),
                    'consecutive_failures': 0,
                }
                if ok_jpg:
                    self.latest_jpeg = jpg.tobytes()

            current_time = time.time()
            if current_time - self.last_sample_at >= sample_interval:
                sample_ts = now_ts()
                with self.lock:
                    self.history_l.append({'ts': sample_ts, 'value': round(l_value, 2)})
                    self.history_metric.append({'ts': sample_ts, 'value': round(metric, 4)})
                self.last_sample_at = current_time
                if self.on_sample is not None:
                    self.on_sample({'ts': sample_ts, 'state': self.runtime.state, 'metric': round(metric, 4), 'l_value': round(l_value, 2)})

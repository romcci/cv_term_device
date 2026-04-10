from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    'camera_index': 0,
    'width': 1280,
    'height': 720,
    'fps': 15,
    'crop_factor': 0.6,
    'stable_frames': 4,
    'jpeg_quality': 80,
    'sample_interval_sec': 1.0,
    'history_max_samples': 3600,
    'marker': {
        'id': 'MARKER',
        'roi': [420, 260, 420, 140],
        'light_l_ref': 210.0,
        'dark_l_ref': 85.0,
        'start_threshold': 0.35,
        'black_threshold': 0.78,
        'recover_threshold': 0.25,
    },
    'heater': {
        'serial_port': '/dev/ttyUSB0',
        'baudrate': 115200,
        'auto_target_default': 90,
        'manual_power_default': 25,
    },
    'watchdog': {
        'camera_stale_timeout_sec': 15,
        'exit_on_stale_camera': True,
    },
}

class ConfigManager:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if not self.path.exists():
            self.save(DEFAULT_CONFIG)

    def get(self) -> dict[str, Any]:
        if not self.path.exists():
            return deepcopy(DEFAULT_CONFIG)
        with self.path.open('r', encoding='utf-8') as f:
            data = json.load(f)
        merged = deepcopy(DEFAULT_CONFIG)
        self._deep_update(merged, data)
        return merged

    def save(self, cfg: dict[str, Any]) -> dict[str, Any]:
        merged = deepcopy(DEFAULT_CONFIG)
        self._deep_update(merged, cfg)
        self.path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding='utf-8')
        return merged

    def _deep_update(self, dst: dict[str, Any], src: dict[str, Any]) -> None:
        for k, v in src.items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                self._deep_update(dst[k], v)
            else:
                dst[k] = v

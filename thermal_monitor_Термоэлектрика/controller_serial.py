from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

try:
    import serial  # type: ignore
    from serial.tools import list_ports  # type: ignore
except Exception:  # pragma: no cover
    serial = None
    list_ports = None


def now_ts() -> str:
    return time.strftime('%Y-%m-%d %H:%M:%S')


def round_to_quarter(value: float | None) -> float | None:
    if value is None:
        return None
    try:
        return round(float(value) * 4.0) / 4.0
    except Exception:
        return None


def average_temperatures(temp1: float | None, temp2: float | None) -> float | None:
    values = [float(v) for v in (temp1, temp2) if v is not None]
    if not values:
        return None
    return round_to_quarter(sum(values) / len(values))


@dataclass
class HeaterState:
    connected: bool = False
    serial_available: bool = serial is not None
    port: Optional[str] = None
    mode: str = 'OFF'
    target: int = 90
    power: int = 0
    manual_power: int = 25
    temp_c: Optional[float] = None
    temp1_c: Optional[float] = None
    temp2_c: Optional[float] = None
    open: bool = False
    open2: Optional[bool] = None
    fault: Optional[str] = None
    last_line: Optional[str] = None
    last_update_ts: float = 0.0
    updated_at: Optional[str] = None


class ESP32HeaterController:
    def __init__(
        self,
        port: Optional[str] = None,
        baudrate: int = 115200,
        default_target: int = 90,
        default_manual_power: int = 25,
        on_update: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        self.requested_port = port
        self.baudrate = baudrate
        self.on_update = on_update
        self.state = HeaterState(target=default_target, manual_power=default_manual_power)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ser = None
        self._io_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._last_status_poll = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._close_serial()

    def _emit(self, kind: str, line: Optional[str] = None) -> None:
        if self.on_update is not None:
            self.on_update({'kind': kind, 'line': line, 'state': self.get_status()})

    def _find_port(self) -> Optional[str]:
        if self.requested_port:
            return self.requested_port
        if list_ports is None:
            return None
        ports = list(list_ports.comports())
        for p in ports:
            dev = p.device or ''
            desc = (p.description or '').lower()
            manufacturer = (getattr(p, 'manufacturer', '') or '').lower()
            if 'ttyUSB' in dev or 'ttyACM' in dev:
                if any(tok in desc for tok in ('cp210', 'ch340', 'usb serial', 'silicon labs', 'usb jtag')) or any(tok in manufacturer for tok in ('silicon labs', 'wch', 'espressif')):
                    return dev
        for p in ports:
            dev = p.device or ''
            if 'ttyUSB' in dev or 'ttyACM' in dev:
                return dev
        return None

    def _close_serial(self) -> None:
        with self._io_lock:
            try:
                if self._ser and self._ser.is_open:
                    self._ser.close()
            except Exception:
                pass
            self._ser = None
        with self._state_lock:
            self.state.connected = False
            self.state.port = None
            self.state.updated_at = now_ts()

    def _open_serial(self) -> bool:
        if serial is None:
            with self._state_lock:
                self.state.serial_available = False
                self.state.connected = False
                self.state.updated_at = now_ts()
            return False
        port = self._find_port()
        if not port:
            with self._state_lock:
                self.state.connected = False
                self.state.port = None
                self.state.updated_at = now_ts()
            return False
        try:
            ser = serial.Serial(port, self.baudrate, timeout=0.2, write_timeout=1.0)
            time.sleep(2.0)
            ser.reset_input_buffer()
            ser.reset_output_buffer()
            with self._io_lock:
                self._ser = ser
            with self._state_lock:
                self.state.connected = True
                self.state.port = port
                self.state.updated_at = now_ts()
            self._emit('connected')
            try:
                self.request_status()
            except Exception:
                pass
            return True
        except Exception:
            self._close_serial()
            return False

    def _send_line(self, cmd: str) -> None:
        if serial is None:
            raise RuntimeError('pyserial is not installed')
        with self._io_lock:
            if not self._ser or not self._ser.is_open:
                raise RuntimeError('ESP32 is not connected')
            self._ser.write((cmd.strip() + '\n').encode('utf-8'))
            self._ser.flush()

    def request_status(self) -> None:
        self._send_line('STATUS')

    def reconnect(self) -> bool:
        self._close_serial()
        return self._open_serial()

    def wait_until_connected(self, timeout_sec: float = 4.0) -> bool:
        deadline = time.time() + max(0.1, float(timeout_sec))
        if self.get_status().get('connected'):
            return True
        while time.time() < deadline and not self._stop.is_set():
            if self._open_serial():
                try:
                    self.request_status()
                except Exception:
                    pass
                return True
            time.sleep(0.25)
        return bool(self.get_status().get('connected'))

    def _worker(self) -> None:
        while not self._stop.is_set():
            if not self._ser or not self._ser.is_open:
                if not self._open_serial():
                    time.sleep(2.0)
                    continue
            try:
                now = time.time()
                if now - self._last_status_poll >= 1.5:
                    try:
                        self._send_line('STATUS')
                    except Exception:
                        self._close_serial()
                        time.sleep(1.0)
                        continue
                    self._last_status_poll = now
                with self._io_lock:
                    raw = self._ser.readline() if self._ser else b''
                if not raw:
                    continue
                line = raw.decode('utf-8', errors='replace').strip()
                if not line:
                    continue
                self._handle_line(line)
            except Exception:
                self._close_serial()
                time.sleep(1.0)

    def _parse_open2(self, parsed: dict[str, str]) -> Optional[bool]:
        if 'OPEN2' in parsed:
            return parsed.get('OPEN2', '0') == '1'
        if 'TEMP2_OPEN' in parsed:
            return parsed.get('TEMP2_OPEN', '0') == '1'
        return None

    def _handle_line(self, line: str) -> None:
        kind = 'status'
        with self._state_lock:
            self.state.last_line = line
            self.state.last_update_ts = time.time()
            self.state.updated_at = now_ts()
            if line.startswith('FAULT '):
                self.state.fault = line[6:].strip()
                self.state.mode = 'FAULT'
                self.state.power = 0
                kind = 'fault'
            elif not line.startswith('MODE='):
                kind = 'line'
            else:
                parts = line.split()
                parsed: dict[str, str] = {}
                for part in parts:
                    if '=' in part:
                        k, v = part.split('=', 1)
                        parsed[k] = v
                self.state.mode = parsed.get('MODE', self.state.mode)
                try:
                    self.state.target = int(float(parsed.get('TARGET', self.state.target)))
                except Exception:
                    pass
                try:
                    self.state.power = int(float(parsed.get('POWER', self.state.power)))
                except Exception:
                    pass
                temp1_val: float | None = None
                temp_raw = parsed.get('TEMP_C')
                if temp_raw and temp_raw.lower() != 'nan':
                    try:
                        temp1_val = float(temp_raw)
                    except Exception:
                        temp1_val = None
                temp2_val: float | None = None
                temp2_raw = parsed.get('TEMP2_C')
                if temp2_raw and temp2_raw.lower() != 'nan':
                    try:
                        temp2_val = float(temp2_raw)
                    except Exception:
                        temp2_val = None
                self.state.temp1_c = round_to_quarter(temp1_val)
                self.state.temp2_c = round_to_quarter(temp2_val)
                self.state.temp_c = average_temperatures(self.state.temp1_c, self.state.temp2_c)
                self.state.open = parsed.get('OPEN', '0') == '1'
                self.state.open2 = self._parse_open2(parsed)
                if self.state.mode != 'FAULT':
                    self.state.fault = None
        self._emit(kind, line)

    def get_status(self) -> dict[str, Any]:
        with self._state_lock:
            return asdict(self.state)

    def set_setpoint(self, value: float) -> dict[str, Any]:
        target = max(30, min(150, int(round(float(value)))))
        with self._state_lock:
            self.state.target = target
            self.state.mode = 'AUTO'
            self.state.updated_at = now_ts()
        self._send_line(f'AUTO {target}')
        return self.get_status()

    def set_manual_power(self, value: float) -> dict[str, Any]:
        power = max(0, min(100, int(round(float(value)))))
        with self._state_lock:
            self.state.manual_power = power
            self.state.power = power
            self.state.mode = 'MANUAL'
            self.state.updated_at = now_ts()
        self._send_line(f'MANUAL {power}')
        return self.get_status()

    def off(self) -> dict[str, Any]:
        with self._state_lock:
            self.state.mode = 'OFF'
            self.state.power = 0
            self.state.updated_at = now_ts()
        self._send_line('OFF')
        return self.get_status()

    def reset(self) -> dict[str, Any]:
        self._send_line('RESET')
        with self._state_lock:
            self.state.mode = 'OFF'
            self.state.power = 0
            self.state.fault = None
            self.state.updated_at = now_ts()
        return self.get_status()

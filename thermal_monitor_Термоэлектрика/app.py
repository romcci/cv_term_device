from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from config_manager import ConfigManager
from controller_serial import ESP32HeaterController
from db import Database
from vision import VisionEngine

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / 'config.json'


def now_ts() -> str:
    return time.strftime('%Y-%m-%d %H:%M:%S')


def parse_ts(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d %H:%M:%S').timestamp()
    except Exception:
        return None


class RoiPayload(BaseModel):
    roi: list[int]


class SetpointPayload(BaseModel):
    value: float


class PowerPayload(BaseModel):
    value: float


class ExperimentStartPayload(BaseModel):
    title: Optional[str] = None
    notes: Optional[str] = None
    start_temp: int = Field(..., ge=30, le=150)
    end_temp: int = Field(..., ge=30, le=150)
    duration_min: float = Field(..., gt=0.1, le=600)


class ExperimentRunner:
    def __init__(self, controller: ESP32HeaterController) -> None:
        self.controller = controller
        self._active = False
        self._session_id: Optional[int] = None
        self._title: Optional[str] = None
        self._notes: Optional[str] = None
        self._start_temp = 30
        self._end_temp = 150
        self._duration_min = 30.0
        self._started_monotonic = 0.0
        self._last_sent_target: Optional[int] = None
        self._last_sent_monotonic = 0.0
        self._last_error: Optional[str] = None
        self._ramp_completed = False
        self._completed_once = False

    def start(
        self,
        *,
        session_id: int,
        title: Optional[str],
        notes: Optional[str],
        start_temp: int,
        end_temp: int,
        duration_min: float,
        initial_target_sent: bool = False,
    ) -> dict[str, Any]:
        self._active = True
        self._session_id = session_id
        self._title = title
        self._notes = notes
        self._start_temp = int(start_temp)
        self._end_temp = int(end_temp)
        self._duration_min = float(duration_min)
        self._started_monotonic = time.monotonic()
        self._last_sent_target = self._start_temp if initial_target_sent else None
        self._last_sent_monotonic = time.monotonic() if initial_target_sent else 0.0
        self._last_error = None
        self._ramp_completed = False
        self._completed_once = False
        return self.snapshot()

    def resume(
        self,
        *,
        session_id: int,
        title: Optional[str],
        notes: Optional[str],
        start_temp: int,
        end_temp: int,
        duration_min: float,
        started_at: Optional[str],
    ) -> dict[str, Any]:
        started_epoch = parse_ts(started_at)
        elapsed = 0.0
        if started_epoch is not None:
            elapsed = max(0.0, time.time() - started_epoch)
        total = max(1.0, float(duration_min) * 60.0)
        self._active = True
        self._session_id = session_id
        self._title = title
        self._notes = notes
        self._start_temp = int(start_temp)
        self._end_temp = int(end_temp)
        self._duration_min = float(duration_min)
        self._started_monotonic = time.monotonic() - min(elapsed, total)
        self._last_sent_target = None
        self._last_sent_monotonic = 0.0
        self._last_error = None
        self._ramp_completed = elapsed >= total
        self._completed_once = False
        return self.snapshot()

    def stop(self) -> dict[str, Any]:
        snap = self.snapshot()
        self._active = False
        self._session_id = None
        self._title = None
        self._notes = None
        self._started_monotonic = 0.0
        self._last_sent_target = None
        self._last_sent_monotonic = 0.0
        self._last_error = None
        self._ramp_completed = False
        self._completed_once = False
        return snap

    def _target_for_now(self) -> int:
        if not self._active:
            return self._start_temp
        elapsed = max(0.0, time.monotonic() - self._started_monotonic)
        total = max(1.0, self._duration_min * 60.0)
        progress = min(1.0, elapsed / total)
        target = round(self._start_temp + (self._end_temp - self._start_temp) * progress)
        return max(30, min(150, int(target)))

    def _send_target(self, target: int) -> None:
        try:
            self.controller.set_setpoint(target)
            self._last_sent_target = target
            self._last_sent_monotonic = time.monotonic()
            self._last_error = None
        except Exception as exc:
            self._last_error = str(exc)

    def tick(self) -> bool:
        if not self._active:
            return False
        target = self._target_for_now()
        elapsed = max(0.0, time.monotonic() - self._started_monotonic)
        total = max(1.0, self._duration_min * 60.0)
        if elapsed >= total:
            self._ramp_completed = True
        now_m = time.monotonic()
        if not self._ramp_completed and (
            self._last_sent_target != target or (now_m - self._last_sent_monotonic) >= 10.0
        ):
            self._send_target(target)
        if self._ramp_completed and not self._completed_once:
            self._completed_once = True
            return True
        return False

    def snapshot(self) -> dict[str, Any]:
        if not self._active:
            return {
                'running': False,
                'session_id': None,
                'title': None,
                'notes': None,
                'start_temp': None,
                'end_temp': None,
                'duration_min': None,
                'elapsed_sec': 0.0,
                'progress': 0.0,
                'current_target': None,
                'ramp_completed': False,
                'last_error': None,
            }
        elapsed = max(0.0, time.monotonic() - self._started_monotonic)
        total = max(1.0, self._duration_min * 60.0)
        progress = min(1.0, elapsed / total)
        return {
            'running': True,
            'session_id': self._session_id,
            'title': self._title,
            'notes': self._notes,
            'start_temp': self._start_temp,
            'end_temp': self._end_temp,
            'duration_min': self._duration_min,
            'elapsed_sec': round(elapsed, 1),
            'progress': round(progress, 4),
            'current_target': self._target_for_now(),
            'ramp_completed': self._ramp_completed,
            'last_error': self._last_error,
        }


def make_app() -> FastAPI:
    db = Database(BASE_DIR / 'thermal_monitor.db')
    config_manager = ConfigManager(CONFIG_PATH)
    cfg = config_manager.get()
    watchdog_cfg = cfg.get('watchdog', {})
    camera_stale_timeout = float(watchdog_cfg.get('camera_stale_timeout_sec', 15.0))
    exit_on_stale_camera = bool(watchdog_cfg.get('exit_on_stale_camera', True))
    last_heater_sample_ts = 0.0

    heater_cfg = cfg.get('heater', {})
    controller = ESP32HeaterController(
        port=heater_cfg.get('serial_port'),
        baudrate=int(heater_cfg.get('baudrate', 115200)),
        default_target=int(heater_cfg.get('auto_target_default', 90)),
        default_manual_power=int(heater_cfg.get('manual_power_default', 25)),
    )
    runner = ExperimentRunner(controller)

    def on_vision_event(event: dict[str, Any]) -> None:
        controller_status = controller.get_status()
        active = db.get_active_session()
        db.insert_marker_event(
            ts=event['ts'],
            event_type=event['event_type'],
            old_state=event.get('old_state'),
            new_state=event.get('new_state'),
            metric=event.get('metric'),
            l_value=event.get('l_value'),
            heater_temp=controller_status.get('temp_c'),
            heater_temp2=controller_status.get('temp2_c'),
            session_id=active['id'] if active else None,
        )

    def on_vision_sample(sample: dict[str, Any]) -> None:
        controller_status = controller.get_status()
        active = db.get_active_session()
        db.insert_marker_sample(
            ts=sample['ts'],
            state=sample.get('state'),
            metric=sample.get('metric'),
            l_value=sample.get('l_value'),
            heater_temp=controller_status.get('temp_c'),
            heater_temp2=controller_status.get('temp2_c'),
            target=controller_status.get('target'),
            power=controller_status.get('power'),
            session_id=active['id'] if active else None,
        )

    vision = VisionEngine(cfg, on_event=on_vision_event, on_sample=on_vision_sample)

    def on_heater_update(payload: dict[str, Any]) -> None:
        nonlocal last_heater_sample_ts
        state = payload['state']
        active = db.get_active_session()
        kind = payload.get('kind')
        line = payload.get('line')
        now = time.time()
        if kind in {'status', 'fault'} and now - last_heater_sample_ts >= 0.8:
            db.insert_heater_sample(state.get('updated_at') or now_ts(), state, session_id=active['id'] if active else None)
            last_heater_sample_ts = now
        if kind == 'fault':
            db.insert_controller_event(state.get('updated_at') or now_ts(), 'heater_fault', line, session_id=active['id'] if active else None)

    controller.on_update = on_heater_update

    def auto_complete_active_session(reason: str = 'auto_complete') -> dict[str, Any] | None:
        active = db.get_active_session()
        runtime_before = runner.stop()
        try:
            controller.off()
        except Exception:
            pass
        if not active:
            return None
        session = db.stop_active_session(ts=now_ts())
        db.insert_controller_event(now_ts(), reason, json.dumps(runtime_before, ensure_ascii=False), session_id=active['id'])
        return session

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        vision.start()
        controller.start()
        active_on_boot = db.get_active_session()
        if active_on_boot:
            runner.resume(
                session_id=int(active_on_boot['id']),
                title=active_on_boot.get('title'),
                notes=active_on_boot.get('notes'),
                start_temp=int(active_on_boot.get('start_temp') or 30),
                end_temp=int(active_on_boot.get('end_temp') or 150),
                duration_min=float(active_on_boot.get('duration_min') or 30.0),
                started_at=active_on_boot.get('started_at'),
            )

        async def supervisor() -> None:
            while True:
                health = vision.get_health()
                stale = health.get('stale_seconds')
                if exit_on_stale_camera and stale is not None and stale > camera_stale_timeout:
                    print(f'[watchdog] camera stale for {stale:.1f}s, forcing restart')
                    os._exit(1)
                should_finish = runner.tick()
                if should_finish:
                    auto_complete_active_session('experiment_auto_stop')
                await asyncio.sleep(1.0)

        task = asyncio.create_task(supervisor())
        try:
            yield
        finally:
            task.cancel()
            vision.stop()
            controller.stop()

    app = FastAPI(title='Thermal Monitor Profile', lifespan=lifespan)
    app.mount('/static', StaticFiles(directory=str(BASE_DIR / 'static')), name='static')

    @app.get('/')
    async def index() -> FileResponse:
        return FileResponse(BASE_DIR / 'static' / 'index.html')

    @app.get('/report/{session_id}')
    async def report_page(session_id: int) -> FileResponse:
        return FileResponse(BASE_DIR / 'static' / 'report.html')

    @app.get('/api/status')
    async def api_status() -> dict[str, Any]:
        return {
            'vision': vision.snapshot(),
            'vision_health': vision.get_health(),
            'controller': controller.get_status(),
            'experiment_runtime': runner.snapshot(),
            'active_session': db.get_active_session(),
            'last_completed_session_id': db.get_last_completed_session_id(),
        }

    @app.get('/api/history/recent')
    async def api_history_recent(minutes: int = 30, session_id: int | None = None) -> dict[str, Any]:
        return db.get_recent_samples(minutes=minutes, session_id=session_id)

    @app.get('/api/events')
    async def api_events(limit: int = 100, session_id: int | None = None) -> list[dict[str, Any]]:
        return db.get_recent_events(limit=limit, session_id=session_id)

    @app.get('/api/config')
    async def api_config() -> dict[str, Any]:
        return config_manager.get()

    @app.post('/api/marker/roi')
    async def api_marker_roi(payload: RoiPayload) -> dict[str, Any]:
        if len(payload.roi) != 4:
            raise HTTPException(status_code=400, detail='roi must contain 4 integers')
        cfg_local = config_manager.get()
        cfg_local['marker']['roi'] = [int(v) for v in payload.roi]
        saved = config_manager.save(cfg_local)
        vision.update_config(saved)
        return {'ok': True, 'config': saved}

    @app.post('/api/control/setpoint')
    async def api_set_setpoint(payload: SetpointPayload) -> dict[str, Any]:
        try:
            status = controller.set_setpoint(payload.value)
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        active = db.get_active_session()
        db.insert_controller_event(now_ts(), 'set_setpoint', json.dumps(payload.model_dump(), ensure_ascii=False), session_id=active['id'] if active else None)
        return status

    @app.post('/api/control/power')
    async def api_set_power(payload: PowerPayload) -> dict[str, Any]:
        try:
            status = controller.set_manual_power(payload.value)
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        active = db.get_active_session()
        db.insert_controller_event(now_ts(), 'set_manual_power', json.dumps(payload.model_dump(), ensure_ascii=False), session_id=active['id'] if active else None)
        return status

    @app.post('/api/control/off')
    async def api_off() -> dict[str, Any]:
        try:
            status = controller.off()
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        active = db.get_active_session()
        db.insert_controller_event(now_ts(), 'off', None, session_id=active['id'] if active else None)
        return status

    @app.post('/api/control/reset')
    async def api_reset() -> dict[str, Any]:
        try:
            status = controller.reset()
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc))
        active = db.get_active_session()
        db.insert_controller_event(now_ts(), 'reset', None, session_id=active['id'] if active else None)
        return status

    @app.post('/api/control/reconnect')
    async def api_reconnect() -> dict[str, Any]:
        ok = controller.wait_until_connected(4.0)
        status = controller.get_status()
        active = db.get_active_session()
        db.insert_controller_event(now_ts(), 'reconnect', json.dumps({'ok': ok}, ensure_ascii=False), session_id=active['id'] if active else None)
        return status

    @app.get('/api/experiment/active')
    async def api_experiment_active() -> dict[str, Any] | None:
        return db.get_active_session()

    @app.get('/api/experiments')
    async def api_experiments(limit: int = 20) -> list[dict[str, Any]]:
        return db.get_sessions(limit=limit)

    @app.post('/api/experiment/start')
    async def api_experiment_start(payload: ExperimentStartPayload) -> dict[str, Any]:
        if payload.start_temp >= payload.end_temp:
            raise HTTPException(status_code=400, detail='Начальная температура должна быть ниже конечной')
        if payload.start_temp < 30 or payload.end_temp > 150:
            raise HTTPException(status_code=400, detail='Диапазон эксперимента: 30–150 °C')
        active_existing = db.get_active_session()
        if active_existing:
            raise HTTPException(status_code=409, detail='Эксперимент уже запущен. Сначала завершите текущий эксперимент.')
        status = controller.get_status()
        if not status.get('connected'):
            controller.wait_until_connected(4.0)
            status = controller.get_status()
        if not status.get('connected'):
            raise HTTPException(status_code=409, detail='Контроллер нагрева ESP32 не подключен')
        try:
            controller.set_setpoint(payload.start_temp)
            time.sleep(0.15)
            try:
                controller.request_status()
            except Exception:
                pass
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=f'Не удалось отправить начальную установку температуры: {exc}')
        session = db.start_session(
            ts=now_ts(),
            title=payload.title,
            notes=payload.notes,
            start_temp=int(payload.start_temp),
            end_temp=int(payload.end_temp),
            duration_min=float(payload.duration_min),
        )
        runtime = runner.start(
            session_id=session['id'],
            title=payload.title,
            notes=payload.notes,
            start_temp=int(payload.start_temp),
            end_temp=int(payload.end_temp),
            duration_min=float(payload.duration_min),
            initial_target_sent=True,
        )
        db.insert_controller_event(now_ts(), 'experiment_start', json.dumps(payload.model_dump(), ensure_ascii=False), session_id=session['id'])
        return {'ok': True, 'session': session, 'runtime': runtime}

    @app.post('/api/experiment/stop')
    async def api_experiment_stop() -> dict[str, Any]:
        active = db.get_active_session()
        if not active:
            raise HTTPException(status_code=404, detail='Нет активного эксперимента')
        session = auto_complete_active_session('experiment_stop')
        return {
            'ok': True,
            'session': session,
            'report_url': f'/report/{active["id"]}',
            'csv': {
                'events': f'/api/experiment/{active["id"]}/events.csv',
                'marker': f'/api/experiment/{active["id"]}/marker.csv',
                'heater': f'/api/experiment/{active["id"]}/heater.csv',
            },
        }

    @app.post('/api/data/clear')
    async def api_data_clear() -> dict[str, Any]:
        active = db.get_active_session()
        if active:
            try:
                controller.off()
            except Exception:
                pass
            runner.stop()
        db.clear_all_experiment_data()
        return {'ok': True}

    @app.get('/api/experiment/{session_id}/report')
    async def api_experiment_report(session_id: int) -> dict[str, Any]:
        try:
            return db.get_session_report(session_id)
        except ValueError:
            raise HTTPException(status_code=404, detail='Session not found')

    @app.get('/api/experiment/{session_id}/events.csv')
    async def api_experiment_events_csv(session_id: int) -> PlainTextResponse:
        return PlainTextResponse(db.get_session_events_csv(session_id), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="session_{session_id}_events.csv"'})

    @app.get('/api/experiment/{session_id}/marker.csv')
    async def api_experiment_marker_csv(session_id: int) -> PlainTextResponse:
        return PlainTextResponse(db.get_session_marker_csv(session_id), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="session_{session_id}_marker.csv"'})

    @app.get('/api/experiment/{session_id}/heater.csv')
    async def api_experiment_heater_csv(session_id: int) -> PlainTextResponse:
        return PlainTextResponse(db.get_session_heater_csv(session_id), media_type='text/csv; charset=utf-8', headers={'Content-Disposition': f'attachment; filename="session_{session_id}_heater.csv"'})

    @app.post('/api/system/shutdown')
    async def api_system_shutdown() -> dict[str, Any]:
        active = db.get_active_session()
        try:
            controller.off()
        except Exception:
            pass
        db.insert_controller_event(now_ts(), 'system_shutdown', 'shutdown requested from UI', session_id=active['id'] if active else None)
        import subprocess
        try:
            subprocess.Popen(['sudo', '-n', '/usr/local/bin/thermal-monitor-poweroff'])
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f'Не удалось отправить команду выключения: {exc}')
        return {'ok': True, 'message': 'Команда выключения Raspberry Pi отправлена'}

    @app.get('/stream.mjpg')
    async def stream_mjpg() -> StreamingResponse:
        async def generator():
            boundary = b'--frame\r\n'
            while True:
                frame = vision.get_latest_jpeg()
                if frame is None:
                    await asyncio.sleep(0.05)
                    continue
                yield boundary
                yield b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n'
                await asyncio.sleep(0.06)
        return StreamingResponse(generator(), media_type='multipart/x-mixed-replace; boundary=frame')

    return app


app = make_app()

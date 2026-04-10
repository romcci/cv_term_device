from __future__ import annotations

import csv
import io
import sqlite3
from pathlib import Path
from typing import Any

EVENT_LABELS = {
    'darkening_start': 'Начало потемнения',
    'blackening': 'Конец потемнения (почернение)',
    'recovery_start': 'Начало восстановления',
    'recovery_end': 'Восстановление',
    'init': 'Инициализация',
    'state_change': 'Смена состояния',
}


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=2.0)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA busy_timeout=2000')
        return conn

    def _ensure_column(self, conn: sqlite3.Connection, table: str, column: str, ddl_tail: str) -> None:
        cols = {row['name'] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}
        if column not in cols:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {ddl_tail}')

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA synchronous=NORMAL')
            conn.execute('''
                CREATE TABLE IF NOT EXISTS experiment_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT,
                    notes TEXT,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    status TEXT NOT NULL DEFAULT 'active',
                    start_temp REAL,
                    end_temp REAL,
                    duration_min REAL
                )
            ''')
            conn.execute('''
                CREATE TABLE IF NOT EXISTS marker_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    old_state TEXT,
                    new_state TEXT,
                    metric REAL,
                    l_value REAL,
                    heater_temp REAL,
                    heater_temp2 REAL,
                    session_id INTEGER
                )
            ''')
            conn.execute('''
                CREATE TABLE IF NOT EXISTS marker_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    state TEXT,
                    metric REAL,
                    l_value REAL,
                    heater_temp REAL,
                    heater_temp2 REAL,
                    target REAL,
                    power REAL,
                    session_id INTEGER
                )
            ''')
            conn.execute('''
                CREATE TABLE IF NOT EXISTS heater_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    temp_c REAL,
                    temp2_c REAL,
                    target REAL,
                    power REAL,
                    mode TEXT,
                    open INTEGER,
                    open2 INTEGER,
                    fault TEXT,
                    connected INTEGER,
                    port TEXT,
                    session_id INTEGER
                )
            ''')
            conn.execute('''
                CREATE TABLE IF NOT EXISTS controller_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    action TEXT NOT NULL,
                    payload TEXT,
                    session_id INTEGER
                )
            ''')
            for table, col, ddl in [
                ('experiment_sessions', 'start_temp', 'REAL'),
                ('experiment_sessions', 'end_temp', 'REAL'),
                ('experiment_sessions', 'duration_min', 'REAL'),
                ('marker_events', 'heater_temp2', 'REAL'),
                ('marker_samples', 'heater_temp2', 'REAL'),
                ('heater_samples', 'temp2_c', 'REAL'),
                ('heater_samples', 'open2', 'INTEGER'),
            ]:
                self._ensure_column(conn, table, col, ddl)
            conn.commit()

    def start_session(self, ts: str, title: str | None = None, notes: str | None = None, start_temp: float | None = None, end_temp: float | None = None, duration_min: float | None = None) -> dict[str, Any]:
        active = self.get_active_session()
        if active:
            return active
        with self._conn() as conn:
            cur = conn.execute(
                'INSERT INTO experiment_sessions (title, notes, started_at, status, start_temp, end_temp, duration_min) VALUES (?, ?, ?, ?, ?, ?, ?)',
                (title, notes, ts, 'active', start_temp, end_temp, duration_min),
            )
            conn.commit()
            session_id = int(cur.lastrowid)
        return self.get_session(session_id)

    def stop_active_session(self, ts: str) -> dict[str, Any] | None:
        active = self.get_active_session()
        if not active:
            return None
        with self._conn() as conn:
            conn.execute('UPDATE experiment_sessions SET ended_at = ?, status = ? WHERE id = ?', (ts, 'completed', active['id']))
            conn.commit()
        return self.get_session(active['id'])

    def get_active_session(self) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute('SELECT id, title, notes, started_at, ended_at, status, start_temp, end_temp, duration_min FROM experiment_sessions WHERE status = ? ORDER BY id DESC LIMIT 1', ('active',)).fetchone()
        return dict(row) if row else None

    def get_last_completed_session_id(self) -> int | None:
        with self._conn() as conn:
            row = conn.execute("SELECT id FROM experiment_sessions WHERE status = 'completed' ORDER BY id DESC LIMIT 1").fetchone()
        return int(row['id']) if row else None

    def get_session(self, session_id: int) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute('SELECT id, title, notes, started_at, ended_at, status, start_temp, end_temp, duration_min FROM experiment_sessions WHERE id = ?', (int(session_id),)).fetchone()
        return dict(row) if row else None

    def get_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute('SELECT id, title, notes, started_at, ended_at, status, start_temp, end_temp, duration_min FROM experiment_sessions ORDER BY id DESC LIMIT ?', (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def insert_marker_event(self, ts: str, event_type: str, old_state: str | None, new_state: str | None, metric: float | None, l_value: float | None, heater_temp: float | None, heater_temp2: float | None, session_id: int | None) -> None:
        with self._conn() as conn:
            conn.execute('INSERT INTO marker_events (ts, event_type, old_state, new_state, metric, l_value, heater_temp, heater_temp2, session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (ts, event_type, old_state, new_state, metric, l_value, heater_temp, heater_temp2, session_id))
            conn.commit()

    def insert_marker_sample(self, ts: str, state: str | None, metric: float | None, l_value: float | None, heater_temp: float | None, heater_temp2: float | None, target: float | None, power: float | None, session_id: int | None) -> None:
        with self._conn() as conn:
            conn.execute('INSERT INTO marker_samples (ts, state, metric, l_value, heater_temp, heater_temp2, target, power, session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', (ts, state, metric, l_value, heater_temp, heater_temp2, target, power, session_id))
            conn.commit()

    def insert_heater_sample(self, ts: str, state: dict[str, Any], session_id: int | None = None) -> None:
        with self._conn() as conn:
            conn.execute(
                'INSERT INTO heater_samples (ts, temp_c, temp2_c, target, power, mode, open, open2, fault, connected, port, session_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    ts,
                    state.get('temp_c'),
                    state.get('temp2_c'),
                    state.get('target'),
                    state.get('power'),
                    state.get('mode'),
                    1 if state.get('open') else 0,
                    1 if state.get('open2') else 0,
                    state.get('fault'),
                    1 if state.get('connected') else 0,
                    state.get('port'),
                    session_id,
                ),
            )
            conn.commit()

    def insert_controller_event(self, ts: str, action: str, payload: str | None = None, session_id: int | None = None) -> None:
        with self._conn() as conn:
            conn.execute('INSERT INTO controller_events (ts, action, payload, session_id) VALUES (?, ?, ?, ?)', (ts, action, payload, session_id))
            conn.commit()

    def get_recent_events(self, limit: int = 100, session_id: int | None = None) -> list[dict[str, Any]]:
        query = 'SELECT ts, event_type, old_state, new_state, metric, l_value, heater_temp, heater_temp2, session_id FROM marker_events'
        params: list[Any] = []
        if session_id is not None:
            query += ' WHERE session_id = ?'
            params.append(int(session_id))
        query += ' ORDER BY id DESC LIMIT ?'
        params.append(int(limit))
        with self._conn() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def get_recent_samples(self, minutes: int = 30, session_id: int | None = None) -> dict[str, Any]:
        import time
        with self._conn() as conn:
            if session_id is not None:
                marker_rows = conn.execute('SELECT ts, state, metric, l_value, heater_temp, heater_temp2, target, power FROM marker_samples WHERE session_id = ? ORDER BY id ASC', (int(session_id),)).fetchall()
                heater_rows = conn.execute('SELECT ts, temp_c, temp2_c, target, power, mode, open, open2, fault, connected, port FROM heater_samples WHERE session_id = ? ORDER BY id ASC', (int(session_id),)).fetchall()
            else:
                cutoff_ts = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time() - int(minutes) * 60))
                marker_rows = conn.execute('SELECT ts, state, metric, l_value, heater_temp, heater_temp2, target, power FROM marker_samples WHERE ts >= ? ORDER BY id ASC', (cutoff_ts,)).fetchall()
                heater_rows = conn.execute('SELECT ts, temp_c, temp2_c, target, power, mode, open, open2, fault, connected, port FROM heater_samples WHERE ts >= ? ORDER BY id ASC', (cutoff_ts,)).fetchall()
        return {'marker': [dict(r) for r in marker_rows], 'heater': [dict(r) for r in heater_rows]}

    def get_session_data(self, session_id: int) -> dict[str, Any]:
        with self._conn() as conn:
            marker_rows = conn.execute('SELECT ts, state, metric, l_value, heater_temp, heater_temp2, target, power FROM marker_samples WHERE session_id = ? ORDER BY id ASC', (int(session_id),)).fetchall()
            heater_rows = conn.execute('SELECT ts, temp_c, temp2_c, target, power, mode, open, open2, fault, connected, port FROM heater_samples WHERE session_id = ? ORDER BY id ASC', (int(session_id),)).fetchall()
            event_rows = conn.execute('SELECT ts, event_type, old_state, new_state, metric, l_value, heater_temp, heater_temp2 FROM marker_events WHERE session_id = ? ORDER BY id ASC', (int(session_id),)).fetchall()
        return {'marker': [dict(r) for r in marker_rows], 'heater': [dict(r) for r in heater_rows], 'events': [dict(r) for r in event_rows]}

    def _first_event(self, events: list[dict[str, Any]], event_type: str) -> dict[str, Any] | None:
        for event in events:
            if event.get('event_type') == event_type:
                return event
        return None

    def _first_sample_by_predicate(self, samples: list[dict[str, Any]], predicate) -> dict[str, Any] | None:
        for sample in samples:
            try:
                if predicate(sample):
                    return {
                        'ts': sample.get('ts'),
                        'heater_temp': sample.get('heater_temp'),
                        'heater_temp2': sample.get('heater_temp2'),
                        'l_value': sample.get('l_value'),
                        'metric': sample.get('metric'),
                    }
            except Exception:
                continue
        return None

    def _resolve_transition_points(self, data: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        events = data['events']
        samples = data['marker']
        start_evt = self._first_event(events, 'darkening_start') or self._first_sample_by_predicate(samples, lambda s: (s.get('state') in {'darkening', 'black'}) or ((s.get('metric') or 0) >= 0.35))
        end_evt = self._first_event(events, 'blackening') or self._first_sample_by_predicate(samples, lambda s: (s.get('state') == 'black') or ((s.get('metric') or 0) >= 0.78))
        return start_evt, end_evt

    def _calc_tg_alpha(self, start_evt: dict[str, Any] | None, end_evt: dict[str, Any] | None) -> dict[str, Any]:
        if not start_evt or not end_evt:
            return {'dI': None, 'dT': None, 'tg_alpha': None}
        if start_evt.get('heater_temp') is None or end_evt.get('heater_temp') is None:
            return {'dI': None, 'dT': None, 'tg_alpha': None}
        if start_evt.get('l_value') is None or end_evt.get('l_value') is None:
            return {'dI': None, 'dT': None, 'tg_alpha': None}
        dI = abs(float(start_evt['l_value']) - float(end_evt['l_value']))
        dT = abs(float(end_evt['heater_temp']) - float(start_evt['heater_temp']))
        if dT <= 0:
            return {'dI': round(dI, 3), 'dT': round(dT, 3), 'tg_alpha': None}
        return {'dI': round(dI, 3), 'dT': round(dT, 3), 'tg_alpha': round(dI / dT, 5)}

    def get_session_report(self, session_id: int) -> dict[str, Any]:
        session = self.get_session(session_id)
        if not session:
            raise ValueError('Session not found')
        data = self.get_session_data(session_id)
        events = data['events']
        start_evt, end_evt = self._resolve_transition_points(data)
        tg = self._calc_tg_alpha(start_evt, end_evt)
        annotations = {'heater': [], 'lightness': [], 'lightness_temp': []}
        for evt in events:
            if evt['event_type'] not in {'darkening_start', 'blackening'}:
                continue
            is_start = evt['event_type'] == 'darkening_start'
            label = 'Начало потемнения' if is_start else 'Конец потемнения (почернение)'
            color = '#ffd166' if is_start else '#ff7b72'
            if evt.get('heater_temp') is not None:
                annotations['heater'].append({'ts': evt['ts'], 'value': evt['heater_temp'], 'label': f'{label} {evt["heater_temp"]:.1f}°C', 'color': color})
            if evt.get('l_value') is not None:
                temp_label = f' {evt["heater_temp"]:.1f}°C' if evt.get('heater_temp') is not None else ''
                annotations['lightness'].append({'ts': evt['ts'], 'value': evt['l_value'], 'label': f'{label}{temp_label}', 'color': color})
            if evt.get('heater_temp') is not None and evt.get('l_value') is not None:
                annotations['lightness_temp'].append({'x': evt['heater_temp'], 'y': evt['l_value'], 'label': f'{label} {evt["heater_temp"]:.1f}°C', 'color': color})
        summary = {
            'darkening_start_ts': start_evt.get('ts') if start_evt else None,
            'darkening_start_temp': start_evt.get('heater_temp') if start_evt else None,
            'darkening_start_l': start_evt.get('l_value') if start_evt else None,
            'darkening_end_ts': end_evt.get('ts') if end_evt else None,
            'darkening_end_temp': end_evt.get('heater_temp') if end_evt else None,
            'darkening_end_l': end_evt.get('l_value') if end_evt else None,
            **tg,
        }
        return {'session': session, 'summary': summary, 'data': data, 'annotations': annotations}

    def clear_all_experiment_data(self) -> None:
        with self._conn() as conn:
            conn.execute('DELETE FROM marker_events')
            conn.execute('DELETE FROM marker_samples')
            conn.execute('DELETE FROM heater_samples')
            conn.execute('DELETE FROM controller_events')
            conn.execute('DELETE FROM experiment_sessions')
            conn.commit()

    def get_session_events_csv(self, session_id: int) -> str:
        rows = self.get_session_data(session_id)['events']
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(['ts', 'event_type', 'label', 'old_state', 'new_state', 'metric', 'l_value', 'heater_temp', 'heater_temp2'])
        for row in rows:
            writer.writerow([row.get('ts'), row.get('event_type'), EVENT_LABELS.get(row.get('event_type'), row.get('event_type')), row.get('old_state'), row.get('new_state'), row.get('metric'), row.get('l_value'), row.get('heater_temp'), row.get('heater_temp2')])
        return buf.getvalue()

    def get_session_marker_csv(self, session_id: int) -> str:
        rows = self.get_session_data(session_id)['marker']
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(['ts', 'state', 'metric', 'l_value', 'heater_temp', 'heater_temp2', 'target', 'power'])
        for row in rows:
            writer.writerow([row.get('ts'), row.get('state'), row.get('metric'), row.get('l_value'), row.get('heater_temp'), row.get('heater_temp2'), row.get('target'), row.get('power')])
        return buf.getvalue()

    def get_session_heater_csv(self, session_id: int) -> str:
        rows = self.get_session_data(session_id)['heater']
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(['ts', 'temp_c', 'temp2_c', 'target', 'power', 'mode', 'open', 'open2', 'fault', 'connected', 'port'])
        for row in rows:
            writer.writerow([row.get('ts'), row.get('temp_c'), row.get('temp2_c'), row.get('target'), row.get('power'), row.get('mode'), row.get('open'), row.get('open2'), row.get('fault'), row.get('connected'), row.get('port')])
        return buf.getvalue()

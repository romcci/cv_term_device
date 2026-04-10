const overlay = document.getElementById('overlay');
const markerBody = document.getElementById('markerBody');
const eventsEl = document.getElementById('events');
const cameraStatus = document.getElementById('cameraStatus');
const controllerState = document.getElementById('controllerState');
const dragStatus = document.getElementById('dragStatus');
const experimentState = document.getElementById('experimentState');
const heaterChart = document.getElementById('heaterChart');
const lightnessChart = document.getElementById('lightnessChart');
const lightnessTempChart = document.getElementById('lightnessTempChart');
const tgAlphaInfo = document.getElementById('tgAlphaInfo');
const reportActions = document.getElementById('reportActions');
const reportLink = document.getElementById('reportLink');
const eventsCsvLink = document.getElementById('eventsCsvLink');
const markerCsvLink = document.getElementById('markerCsvLink');
const heaterCsvLink = document.getElementById('heaterCsvLink');
const reconnectBtn = document.getElementById('reconnectBtn');

let latestVision = null;
let activeSession = null;
let experimentRuntime = null;
let lastCompletedSessionId = null;
let previousCompletedSessionId = null;
let dragging = null;
let historyStore = { marker: [], heater: [] };
let recentEvents = [];
let currentSessionId = null;

const eventLabelMap = {
  darkening_start: 'Начало потемнения',
  blackening: 'Конец потемнения (почернение)',
  recovery_start: 'Начало восстановления',
  recovery_end: 'Восстановление',
  init: 'Инициализация',
  state_change: 'Смена состояния',
};

function fmt(v, digits = 2) {
  return v == null || Number.isNaN(Number(v)) ? '—' : Number(v).toFixed(digits);
}

async function fetchJson(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return await res.json();
}

async function postJson(url, payload) {
  const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch (_) {}
    throw new Error(detail);
  }
  return await res.json();
}

function smoothSeries(points, windowSize = 7) {
  if (!Array.isArray(points) || points.length < 3 || windowSize <= 1) return points || [];
  const half = Math.floor(windowSize / 2);
  return points.map((p, idx) => {
    let sum = 0;
    let count = 0;
    for (let i = Math.max(0, idx - half); i <= Math.min(points.length - 1, idx + half); i += 1) {
      const v = Number(points[i].value);
      if (!Number.isNaN(v)) {
        sum += v;
        count += 1;
      }
    }
    return { ...p, value: count ? sum / count : p.value };
  });
}

function smoothXY(points, windowSize = 7) {
  if (!Array.isArray(points) || points.length < 3 || windowSize <= 1) return points || [];
  const sorted = [...points].sort((a, b) => Number(a.x) - Number(b.x));
  const half = Math.floor(windowSize / 2);
  return sorted.map((p, idx) => {
    let sumX = 0, sumY = 0, count = 0;
    for (let i = Math.max(0, idx - half); i <= Math.min(sorted.length - 1, idx + half); i += 1) {
      const x = Number(sorted[i].x), y = Number(sorted[i].y);
      if (!Number.isNaN(x) && !Number.isNaN(y)) {
        sumX += x;
        sumY += y;
        count += 1;
      }
    }
    return count ? { ...p, x: sumX / count, y: sumY / count } : p;
  });
}

function setDragStatus(text, kind = '') {
  dragStatus.textContent = text;
  dragStatus.dataset.kind = kind;
}

function updateCameraStatus(vision, health) {
  const cam = vision.camera || {};
  const marker = vision.marker || {};
  const stale = health?.stale_seconds == null ? '—' : `${fmt(health.stale_seconds, 1)}s`;
  cameraStatus.textContent = `Камера ${cam.camera_ok ? 'OK' : 'OFF'} | FPS ${fmt(cam.fps, 1)} | stale=${stale} | ROI=${marker.state || '—'} | M=${fmt(marker.metric, 3)} | L*=${fmt(marker.l_value, 1)}`;
}

function renderController(controller) {
  controllerState.textContent = JSON.stringify(controller, null, 2);
  document.getElementById('heaterConnected').textContent = controller.connected ? 'online' : 'offline';
  document.getElementById('heaterPort').textContent = controller.port || '—';
  document.getElementById('heaterMode').textContent = controller.mode || '—';
  document.getElementById('heaterTemp').textContent = controller.temp_c == null ? '—' : `${fmt(controller.temp_c, 2)} °C`;
  document.getElementById('heaterTarget').textContent = controller.target == null ? '—' : `${controller.target} °C`;
  document.getElementById('heaterPower').textContent = controller.power == null ? '—' : `${controller.power} %`;
  document.getElementById('heaterOpen').textContent = controller.open ? 'обрыв / ошибка' : 'OK';
  document.getElementById('heaterOpen2').textContent = controller.open2 == null ? 'не подключен' : (controller.open2 ? 'обрыв / ошибка' : 'OK');
  document.getElementById('heaterFault').textContent = controller.fault || '—';
}

function renderExperimentState() {
  const lines = [];
  if (activeSession) {
    lines.push(`Активный эксперимент: #${activeSession.id}`);
    lines.push(`Название: ${activeSession.title || '—'}`);
    lines.push(`Профиль нагрева: ${activeSession.start_temp} → ${activeSession.end_temp} °C за ${activeSession.duration_min} мин`);
    lines.push(`Старт: ${activeSession.started_at || '—'}`);
  } else {
    lines.push('Активный эксперимент отсутствует');
  }
  if (experimentRuntime && experimentRuntime.running) {
    lines.push(`Текущая установка: ${experimentRuntime.current_target} °C`);
    lines.push(`Прогресс: ${(Number(experimentRuntime.progress || 0) * 100).toFixed(1)} %`);
    lines.push(`Прошло: ${fmt((experimentRuntime.elapsed_sec || 0) / 60, 1)} мин`);
    lines.push(`Авто-остановка по времени: ${experimentRuntime.ramp_completed ? 'выполнена' : 'ожидается'}`);
    if (experimentRuntime.last_error) lines.push(`Ошибка профиля: ${experimentRuntime.last_error}`);
  }
  lines.push(`Последний завершённый эксперимент: ${lastCompletedSessionId || '—'}`);
  experimentState.textContent = lines.join('\n');
}

function renderMarker(marker) {
  markerBody.innerHTML = '';
  const tr = document.createElement('tr');
  tr.innerHTML = `<td>${marker.state || '—'}</td><td>${fmt(marker.metric, 4)}</td><td>${fmt(marker.l_value, 2)}</td><td>${Array.isArray(marker.roi) ? marker.roi.join(', ') : '—'}</td><td>${marker.last_change_at || '—'}</td>`;
  markerBody.appendChild(tr);
}

function resetEventsList(events) {
  eventsEl.innerHTML = '';
  recentEvents = [];
  [...events].reverse().forEach((evt) => {
    recentEvents.unshift(evt);
    const div = document.createElement('div');
    div.className = 'event';
    const label = eventLabelMap[evt.event_type] || evt.event_type;
    const tPart = evt.heater_temp != null ? ` | Tср=${fmt(evt.heater_temp, 2)}°C` : '';
    div.textContent = `[${evt.ts}] ${label} | ${evt.old_state || '—'} → ${evt.new_state || '—'} | L*=${fmt(evt.l_value, 2)} | M=${fmt(evt.metric, 4)}${tPart}`;
    eventsEl.appendChild(div);
  });
}

function getStageMetrics() {
  if (!latestVision) return null;
  const stageRect = overlay.getBoundingClientRect();
  const frameW = latestVision.camera.frame_width || 1;
  const frameH = latestVision.camera.frame_height || 1;
  return { width: stageRect.width, height: stageRect.height, frameW, frameH, scaleX: stageRect.width / frameW, scaleY: stageRect.height / frameH };
}

function renderOverlay() {
  if (!latestVision || !latestVision.marker) return;
  const marker = latestVision.marker;
  const m = getStageMetrics();
  if (!m) return;
  overlay.innerHTML = '';
  const box = document.createElement('div');
  box.className = `roi-box roi-${marker.state || 'unknown'}`;
  const [x, y, w, h] = marker.roi;
  box.style.left = `${x * m.scaleX}px`;
  box.style.top = `${y * m.scaleY}px`;
  box.style.width = `${w * m.scaleX}px`;
  box.style.height = `${h * m.scaleY}px`;
  const label = document.createElement('div');
  label.className = 'roi-label';
  label.textContent = `ROI ${marker.state || '?'} | L*=${fmt(marker.l_value, 1)}`;
  box.appendChild(label);
  const handle = document.createElement('div');
  handle.className = 'roi-handle';
  handle.addEventListener('mousedown', (event) => startResize(event, box));
  box.appendChild(handle);
  box.addEventListener('mousedown', (event) => { if (event.target !== handle) startDrag(event, box); });
  overlay.appendChild(box);
}

function startDrag(event, target) {
  event.preventDefault();
  document.body.classList.add('dragging');
  const rect = target.getBoundingClientRect();
  dragging = { mode: 'move', target, startX: event.clientX, startY: event.clientY, left: parseFloat(target.style.left), top: parseFloat(target.style.top), width: rect.width, height: rect.height };
  setDragStatus('Перемещение ROI', 'dragging');
  window.addEventListener('mousemove', onPointerMove);
  window.addEventListener('mouseup', endPointerAction);
}

function startResize(event, target) {
  event.preventDefault(); event.stopPropagation();
  document.body.classList.add('dragging');
  dragging = { mode: 'resize', target, startX: event.clientX, startY: event.clientY, left: parseFloat(target.style.left), top: parseFloat(target.style.top), width: target.offsetWidth, height: target.offsetHeight };
  setDragStatus('Изменение размера ROI', 'dragging');
  window.addEventListener('mousemove', onPointerMove);
  window.addEventListener('mouseup', endPointerAction);
}

function onPointerMove(event) {
  if (!dragging) return;
  const stageRect = overlay.getBoundingClientRect();
  const dx = event.clientX - dragging.startX;
  const dy = event.clientY - dragging.startY;
  if (dragging.mode === 'move') {
    let left = dragging.left + dx;
    let top = dragging.top + dy;
    left = Math.max(0, Math.min(left, stageRect.width - dragging.width));
    top = Math.max(0, Math.min(top, stageRect.height - dragging.height));
    dragging.target.style.left = `${left}px`;
    dragging.target.style.top = `${top}px`;
  } else {
    let width = dragging.width + dx;
    let height = dragging.height + dy;
    width = Math.max(18, Math.min(width, stageRect.width - dragging.left));
    height = Math.max(18, Math.min(height, stageRect.height - dragging.top));
    dragging.target.style.width = `${width}px`;
    dragging.target.style.height = `${height}px`;
  }
}

async function endPointerAction() {
  if (!dragging || !latestVision) return;
  const m = getStageMetrics();
  if (!m) return;
  const left = parseFloat(dragging.target.style.left || '0');
  const top = parseFloat(dragging.target.style.top || '0');
  const width = parseFloat(dragging.target.style.width || '0');
  const height = parseFloat(dragging.target.style.height || '0');
  const roi = [Math.round(left / m.scaleX), Math.round(top / m.scaleY), Math.round(width / m.scaleX), Math.round(height / m.scaleY)];
  try {
    await postJson('/api/marker/roi', { roi });
    setDragStatus(`Сохранено: ${roi.join(', ')}`, 'saved');
    await refreshStatus();
  } catch (err) {
    setDragStatus(`Ошибка: ${err.message}`, 'error');
  } finally {
    dragging = null;
    document.body.classList.remove('dragging');
    window.removeEventListener('mousemove', onPointerMove);
    window.removeEventListener('mouseup', endPointerAction);
  }
}

function buildAnnotations() {
  return recentEvents
    .filter((evt) => ['darkening_start', 'blackening'].includes(evt.event_type) && evt.heater_temp != null)
    .map((evt) => {
      const isStart = evt.event_type === 'darkening_start';
      return {
        ts: evt.ts,
        value: evt.heater_temp,
        label: `${isStart ? 'Начало потемнения' : 'Конец потемнения'} ${fmt(evt.heater_temp, 1)}°C`,
        color: isStart ? '#ffd166' : '#ff7b72',
      };
    });
}

function buildLightnessAnnotations() {
  return recentEvents
    .filter((evt) => ['darkening_start', 'blackening'].includes(evt.event_type) && evt.l_value != null)
    .map((evt) => {
      const isStart = evt.event_type === 'darkening_start';
      return {
        ts: evt.ts,
        value: evt.l_value,
        label: `${isStart ? 'Начало потемнения' : 'Конец потемнения'}${evt.heater_temp != null ? ` ${fmt(evt.heater_temp, 1)}°C` : ''}`,
        color: isStart ? '#ffd166' : '#ff7b72',
      };
    });
}

function buildXYAnnotations() {
  return recentEvents
    .filter((evt) => ['darkening_start', 'blackening'].includes(evt.event_type) && evt.l_value != null && evt.heater_temp != null)
    .map((evt) => {
      const isStart = evt.event_type === 'darkening_start';
      return {
        x: evt.heater_temp,
        y: evt.l_value,
        label: `${isStart ? 'Начало потемнения' : 'Конец потемнения'} ${fmt(evt.heater_temp, 1)}°C`,
        color: isStart ? '#ffd166' : '#ff7b72',
      };
    });
}

function resolveTransitionEvents() {
  const sorted = [...recentEvents].sort((a, b) => String(a.ts).localeCompare(String(b.ts)));
  const start = sorted.find((evt) => evt.event_type === 'darkening_start' && evt.l_value != null && evt.heater_temp != null);
  const end = sorted.find((evt) => evt.event_type === 'blackening' && evt.l_value != null && evt.heater_temp != null);
  return { start, end };
}

function computeTgAlpha() {
  const { start, end } = resolveTransitionEvents();
  if (!start || !end) {
    tgAlphaInfo.textContent = 'Участок потемнения: d[I]=—, d[T]=—, tg(a)=—';
    return;
  }
  const dI = Math.abs(Number(start.l_value) - Number(end.l_value));
  const dT = Math.abs(Number(end.heater_temp) - Number(start.heater_temp));
  const tg = dT > 0 ? dI / dT : null;
  tgAlphaInfo.textContent = `Участок потемнения: d[I]=${fmt(dI, 3)}, d[T]=${fmt(dT, 3)}, tg(a)=${tg == null ? '—' : fmt(tg, 5)}`;
}

function renderCharts() {
  const heaterPoints = smoothSeries((historyStore.heater || []).filter((p) => p.temp_c != null).map((p) => ({ ts: p.ts, value: p.temp_c })), 7);
  const lightnessPoints = smoothSeries((historyStore.marker || []).filter((p) => p.l_value != null).map((p) => ({ ts: p.ts, value: p.l_value })), 7);
  const xyPoints = smoothXY((historyStore.marker || []).filter((p) => p.l_value != null && p.heater_temp != null).map((p) => ({ x: p.heater_temp, y: p.l_value, ts: p.ts })), 7);
  window.SimpleCharts.drawLineChart(heaterChart, heaterPoints, { title: 'Температура с ESP32 (сглаженная)', lineColor: '#ff7b72', annotations: buildAnnotations() });
  window.SimpleCharts.drawLineChart(lightnessChart, lightnessPoints, { title: 'Светлота ROI L* (сглаженная)', lineColor: '#6ea8fe', annotations: buildLightnessAnnotations() });
  window.SimpleCharts.drawXYChart(lightnessTempChart, xyPoints, { title: 'I(T): светлота от температуры (сглаженная)', lineColor: '#8b5cf6', pointColor: '#8b5cf6', annotations: buildXYAnnotations() });
  computeTgAlpha();
}

function showReportActions(sessionId, csv) {
  if (!sessionId) return;
  reportActions.classList.remove('hidden');
  reportLink.href = `/report/${sessionId}`;
  eventsCsvLink.href = csv?.events || `/api/experiment/${sessionId}/events.csv`;
  markerCsvLink.href = csv?.marker || `/api/experiment/${sessionId}/marker.csv`;
  heaterCsvLink.href = csv?.heater || `/api/experiment/${sessionId}/heater.csv`;
}

async function refreshStatus() {
  const status = await fetchJson('/api/status');
  latestVision = status.vision;
  activeSession = status.active_session;
  experimentRuntime = status.experiment_runtime;
  previousCompletedSessionId = lastCompletedSessionId;
  lastCompletedSessionId = status.last_completed_session_id;
  currentSessionId = activeSession?.id || lastCompletedSessionId || null;
  updateCameraStatus(status.vision, status.vision_health);
  renderController(status.controller);
  renderExperimentState();
  renderMarker(status.vision.marker);
  renderOverlay();
  if (!activeSession && lastCompletedSessionId && lastCompletedSessionId !== previousCompletedSessionId) {
    showReportActions(lastCompletedSessionId);
  }
}

async function refreshHistory() {
  const qs = currentSessionId ? `session_id=${currentSessionId}` : 'minutes=60';
  historyStore = await fetchJson(`/api/history/recent?${qs}`);
  renderCharts();
}

async function refreshEvents() {
  const sessionId = currentSessionId || null;
  const events = await fetchJson(`/api/events?limit=100${sessionId ? `&session_id=${sessionId}` : ''}`);
  resetEventsList(events);
  renderCharts();
}

async function startup() {
  await refreshStatus();
  await refreshHistory();
  await refreshEvents();
}

setInterval(refreshStatus, 1000);
setInterval(refreshHistory, 2000);
setInterval(refreshEvents, 3000);
window.addEventListener('resize', renderOverlay);
document.getElementById('cameraFeed').addEventListener('load', renderOverlay);
setDragStatus('Готово');
startup().catch((err) => { cameraStatus.textContent = `Ошибка запуска: ${err.message}`; });

document.getElementById('offBtn').addEventListener('click', async () => {
  try { await postJson('/api/control/off', {}); await refreshStatus(); }
  catch (err) { alert(err.message); }
});

document.getElementById('resetBtn').addEventListener('click', async () => {
  try { await postJson('/api/control/reset', {}); await refreshStatus(); }
  catch (err) { alert(err.message); }
});

reconnectBtn?.addEventListener('click', async () => {
  try { await postJson('/api/control/reconnect', {}); await refreshStatus(); }
  catch (err) { alert(err.message); }
});

document.getElementById('resetRoiBtn').addEventListener('click', async () => {
  if (!latestVision) return;
  const fw = latestVision.camera.frame_width || 1280;
  const fh = latestVision.camera.frame_height || 720;
  const roi = [Math.round(fw * 0.33), Math.round(fh * 0.36), Math.round(fw * 0.34), Math.round(fh * 0.20)];
  try { await postJson('/api/marker/roi', { roi }); await refreshStatus(); }
  catch (err) { alert(err.message); }
});

document.getElementById('startExperimentBtn').addEventListener('click', async () => {
  try {
    await refreshStatus();
    const payload = {
      title: document.getElementById('experimentTitle').value || null,
      notes: document.getElementById('experimentNotes').value || null,
      start_temp: Number(document.getElementById('startTempInput').value),
      end_temp: Number(document.getElementById('endTempInput').value),
      duration_min: Number(document.getElementById('durationInput').value),
    };
    if (!(payload.start_temp < payload.end_temp)) {
      alert('Начальная температура должна быть ниже конечной');
      return;
    }
    if (payload.start_temp < 30 || payload.end_temp > 150) {
      alert('Диапазон эксперимента: 30–150 °C');
      return;
    }
    if (!Number.isFinite(payload.duration_min) || payload.duration_min <= 0) {
      alert('Укажите корректную длительность эксперимента');
      return;
    }
    reportActions.classList.add('hidden');
    historyStore = { marker: [], heater: [] };
    recentEvents = [];
    resetEventsList([]);
    renderCharts();
    const response = await postJson('/api/experiment/start', payload);
    currentSessionId = response?.session?.id || null;
    await refreshStatus();
    await refreshHistory();
    await refreshEvents();
  } catch (err) {
    alert(`Не удалось начать эксперимент: ${err.message}`);
  }
});

document.getElementById('stopExperimentBtn').addEventListener('click', async () => {
  try {
    const response = await postJson('/api/experiment/stop', {});
    await refreshStatus();
    await refreshHistory();
    await refreshEvents();
    if (response?.session?.id) showReportActions(response.session.id, response.csv);
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById('clearDataBtn').addEventListener('click', async () => {
  if (!confirm('Очистить все графики, значения и сохранённые эксперименты?')) return;
  try {
    await postJson('/api/data/clear', {});
    historyStore = { marker: [], heater: [] };
    recentEvents = [];
    activeSession = null;
    experimentRuntime = null;
    lastCompletedSessionId = null;
    previousCompletedSessionId = null;
    currentSessionId = null;
    reportActions.classList.add('hidden');
    resetEventsList([]);
    renderCharts();
    renderExperimentState();
    tgAlphaInfo.textContent = 'Участок потемнения: d[I]=—, d[T]=—, tg(a)=—';
    await refreshStatus();
  } catch (err) {
    alert(err.message);
  }
});


document.getElementById('shutdownBtn').addEventListener('click', async () => {
  if (!confirm('Отключить Raspberry Pi и остановить систему?')) return;
  try {
    const response = await postJson('/api/system/shutdown', {});
    alert(response.message || 'Команда выключения отправлена');
  } catch (err) {
    alert(err.message);
  }
});

document.getElementById('openReportBtn').addEventListener('click', () => {
  const id = activeSession?.id || lastCompletedSessionId;
  if (!id) {
    alert('Нет завершённого эксперимента');
    return;
  }
  window.open(`/report/${id}`, '_blank');
});

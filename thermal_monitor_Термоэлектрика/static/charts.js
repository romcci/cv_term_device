window.SimpleCharts = (() => {
  function tsLabel(ts) {
    if (!ts) return '';
    return String(ts).slice(11, 19);
  }

  function parseTs(ts) {
    if (!ts) return NaN;
    const norm = String(ts).replace(' ', 'T');
    const d = new Date(norm);
    return d.getTime();
  }

  function findNearestIndex(points, annotation) {
    if (annotation.pointIndex != null) return annotation.pointIndex;
    if (annotation.ts == null || !points?.length) return -1;
    const target = parseTs(annotation.ts);
    if (Number.isNaN(target)) return -1;
    let bestIdx = -1;
    let bestDist = Infinity;
    points.forEach((p, idx) => {
      const dist = Math.abs(parseTs(p.ts) - target);
      if (dist < bestDist) {
        bestDist = dist;
        bestIdx = idx;
      }
    });
    return bestIdx;
  }

  function drawLineChart(canvas, points, options = {}) {
    if (!canvas || !canvas.getContext) return;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(280, Math.floor(rect.width || canvas.clientWidth || 600));
    const height = Math.max(160, Math.floor(rect.height || canvas.clientHeight || 240));
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const pad = { left: 52, top: 20, right: 16, bottom: 30 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    ctx.fillStyle = '#0f1318';
    ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = '#2a2f38';
    ctx.strokeRect(0.5, 0.5, width - 1, height - 1);

    const values = (points || []).map((p) => Number(p.value)).filter((v) => !Number.isNaN(v));
    const annoValues = (options.annotations || []).map((a) => Number(a.value)).filter((v) => !Number.isNaN(v));
    const allValues = values.concat(annoValues);
    const minY = options.minY != null ? options.minY : (allValues.length ? Math.min(...allValues) : 0);
    const maxY = options.maxY != null ? options.maxY : (allValues.length ? Math.max(...allValues) : 1);
    const spanY = Math.max(1e-6, maxY - minY);

    const gridCount = 4;
    ctx.strokeStyle = '#232933';
    ctx.fillStyle = '#8c98a5';
    ctx.font = '12px system-ui, sans-serif';
    for (let i = 0; i <= gridCount; i++) {
      const y = pad.top + (plotH * i) / gridCount;
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + plotW, y);
      ctx.stroke();
      const value = maxY - (spanY * i) / gridCount;
      ctx.fillText(value.toFixed(options.yDecimals ?? 1), 6, y + 4);
    }

    if (options.title) {
      ctx.fillStyle = '#dce3eb';
      ctx.font = '13px system-ui, sans-serif';
      ctx.fillText(options.title, pad.left, 14);
    }

    if (!points || points.length === 0) {
      ctx.fillStyle = '#7c8794';
      ctx.fillText('Нет данных', pad.left + 8, pad.top + plotH / 2);
      return;
    }

    const maxX = Math.max(1, points.length - 1);
    const toX = (idx) => pad.left + (plotW * idx) / maxX;
    const toY = (value) => pad.top + plotH - ((Number(value) - minY) / spanY) * plotH;

    if (options.fill) {
      ctx.beginPath();
      ctx.moveTo(toX(0), pad.top + plotH);
      points.forEach((p, idx) => ctx.lineTo(toX(idx), toY(p.value)));
      ctx.lineTo(toX(points.length - 1), pad.top + plotH);
      ctx.closePath();
      ctx.fillStyle = options.fillColor || 'rgba(110,168,254,0.12)';
      ctx.fill();
    }

    ctx.beginPath();
    points.forEach((p, idx) => {
      const x = toX(idx);
      const y = toY(p.value);
      if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = options.lineColor || '#6ea8fe';
    ctx.lineWidth = 2;
    ctx.stroke();

    const annotations = options.annotations || [];
    annotations.forEach((annotation) => {
      const idx = findNearestIndex(points, annotation);
      if (idx < 0 || idx >= points.length) return;
      const x = toX(idx);
      const y = toY(annotation.value != null ? annotation.value : points[idx].value);
      ctx.strokeStyle = annotation.color || '#ffd166';
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(x, pad.top);
      ctx.lineTo(x, pad.top + plotH);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = annotation.color || '#ffd166';
      ctx.beginPath();
      ctx.arc(x, y, 4, 0, Math.PI * 2);
      ctx.fill();
      if (annotation.label) {
        ctx.font = '11px system-ui, sans-serif';
        const text = String(annotation.label);
        const tw = Math.min(ctx.measureText(text).width + 8, 150);
        const tx = Math.max(pad.left, Math.min(x + 6, width - tw - 4));
        const ty = Math.max(pad.top + 12, y - 10);
        ctx.fillStyle = 'rgba(15,19,24,0.85)';
        ctx.fillRect(tx - 2, ty - 11, tw, 14);
        ctx.fillStyle = '#dce3eb';
        ctx.fillText(text, tx, ty);
      }
    });

    ctx.fillStyle = '#8c98a5';
    ctx.font = '11px system-ui, sans-serif';
    const xLabels = Math.min(4, points.length - 1);
    for (let i = 0; i <= xLabels; i++) {
      const idx = Math.round((points.length - 1) * i / Math.max(1, xLabels));
      const x = toX(idx);
      const label = tsLabel(points[idx].ts);
      ctx.fillText(label, Math.max(pad.left, x - 20), height - 8);
    }
  }

  function drawXYChart(canvas, points, options = {}) {
    if (!canvas || !canvas.getContext) return;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(280, Math.floor(rect.width || canvas.clientWidth || 600));
    const height = Math.max(180, Math.floor(rect.height || canvas.clientHeight || 280));
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const pad = { left: 56, top: 20, right: 16, bottom: 36 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;
    ctx.fillStyle = '#0f1318';
    ctx.fillRect(0, 0, width, height);
    ctx.strokeStyle = '#2a2f38';
    ctx.strokeRect(0.5, 0.5, width - 1, height - 1);
    const xs = (points || []).map((p) => Number(p.x)).filter((v) => !Number.isNaN(v));
    const ys = (points || []).map((p) => Number(p.y)).filter((v) => !Number.isNaN(v));
    const annoXs = (options.annotations || []).map((a) => Number(a.x)).filter((v) => !Number.isNaN(v));
    const annoYs = (options.annotations || []).map((a) => Number(a.y)).filter((v) => !Number.isNaN(v));
    const allXs = xs.concat(annoXs);
    const allYs = ys.concat(annoYs);
    const minX = options.minX != null ? options.minX : (allXs.length ? Math.min(...allXs) : 0);
    const maxX = options.maxX != null ? options.maxX : (allXs.length ? Math.max(...allXs) : 1);
    const minY = options.minY != null ? options.minY : (allYs.length ? Math.min(...allYs) : 0);
    const maxY = options.maxY != null ? options.maxY : (allYs.length ? Math.max(...allYs) : 1);
    const spanX = Math.max(1e-6, maxX - minX);
    const spanY = Math.max(1e-6, maxY - minY);
    ctx.fillStyle = '#8c98a5';
    ctx.font = '12px system-ui, sans-serif';
    for (let i = 0; i <= 4; i++) {
      const y = pad.top + (plotH * i) / 4;
      ctx.strokeStyle = '#232933';
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(pad.left + plotW, y);
      ctx.stroke();
      const value = maxY - (spanY * i) / 4;
      ctx.fillText(value.toFixed(options.yDecimals ?? 1), 6, y + 4);
    }
    for (let i = 0; i <= 4; i++) {
      const x = pad.left + (plotW * i) / 4;
      ctx.strokeStyle = '#232933';
      ctx.beginPath();
      ctx.moveTo(x, pad.top);
      ctx.lineTo(x, pad.top + plotH);
      ctx.stroke();
      const value = minX + (spanX * i) / 4;
      ctx.fillText(value.toFixed(options.xDecimals ?? 1), x - 12, height - 8);
    }
    if (options.title) {
      ctx.fillStyle = '#dce3eb';
      ctx.font = '13px system-ui, sans-serif';
      ctx.fillText(options.title, pad.left, 14);
    }
    if (!points || points.length === 0) {
      ctx.fillStyle = '#7c8794';
      ctx.fillText('Нет данных', pad.left + 8, pad.top + plotH / 2);
      return;
    }
    const toX = (value) => pad.left + ((Number(value) - minX) / spanX) * plotW;
    const toY = (value) => pad.top + plotH - ((Number(value) - minY) / spanY) * plotH;
    const sorted = [...points].sort((a, b) => Number(a.x) - Number(b.x));
    ctx.beginPath();
    sorted.forEach((p, idx) => {
      const x = toX(p.x), y = toY(p.y);
      if (idx === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = options.lineColor || '#8b5cf6';
    ctx.lineWidth = 2;
    ctx.stroke();
    sorted.forEach((p) => {
      ctx.fillStyle = options.pointColor || '#8b5cf6';
      ctx.beginPath();
      ctx.arc(toX(p.x), toY(p.y), 3, 0, Math.PI * 2);
      ctx.fill();
    });
    (options.annotations || []).forEach((annotation) => {
      if (annotation.x == null || annotation.y == null) return;
      const x = toX(annotation.x);
      const y = toY(annotation.y);
      ctx.fillStyle = annotation.color || '#ffd166';
      ctx.beginPath();
      ctx.arc(x, y, 5, 0, Math.PI * 2);
      ctx.fill();
      if (annotation.label) {
        ctx.font = '11px system-ui, sans-serif';
        const text = String(annotation.label);
        ctx.fillStyle = '#dce3eb';
        ctx.fillText(text, Math.max(pad.left, Math.min(x + 8, width - 170)), Math.max(pad.top + 12, y - 8));
      }
    });
  }

  return { drawLineChart, drawXYChart };
})();

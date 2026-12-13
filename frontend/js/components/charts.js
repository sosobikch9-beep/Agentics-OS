/* Lightweight SVG charts for the Command Center.
 *
 * No canvas and no chart dependency. The helpers are pure so they can be
 * exercised by the Node test runner, and they never invent values: an empty
 * series returns `empty: true` instead of a synthetic baseline.
 */

function numericPoints(points) {
  if (!Array.isArray(points)) return [];
  return points
    .map((point) => {
      if (typeof point === "number") return { value: point, date: null };
      if (!point || typeof point !== "object") return null;
      const value = Number(point.value);
      if (!Number.isFinite(value)) return null;
      return { value: Math.max(0, value), date: point.date ?? null };
    })
    .filter(Boolean);
}

function round(value) {
  return Math.round(value * 100) / 100;
}

function hash(value) {
  let result = 0;
  const text = String(value || "");
  for (let index = 0; index < text.length; index += 1) {
    result = (result * 31 + text.charCodeAt(index)) >>> 0;
  }
  return result.toString(36);
}

export function seriesTotal(points) {
  return numericPoints(points).reduce((sum, point) => sum + point.value, 0);
}

export function seriesHasData(points) {
  return numericPoints(points).some((point) => point.value > 0);
}

export function chartGeometry(points, { width = 320, height = 96, pad = 6 } = {}) {
  const data = numericPoints(points);
  if (!data.length) {
    return {
      empty: true,
      line: "",
      area: "",
      points: [],
      max: 0,
      total: 0,
      width,
      height,
    };
  }
  const values = data.map((point) => point.value);
  const max = Math.max(1, ...values);
  const innerWidth = Math.max(1, width - pad * 2);
  const innerHeight = Math.max(1, height - pad * 2);
  const step = data.length > 1 ? innerWidth / (data.length - 1) : 0;
  const coordinates = data.map((point, index) => {
    const x = data.length > 1 ? pad + step * index : width / 2;
    const y = height - pad - (point.value / max) * innerHeight;
    return {
      x: round(x),
      y: round(y),
      value: point.value,
      date: point.date,
    };
  });
  const line = coordinates
    .map((point, index) => `${index === 0 ? "M" : "L"}${point.x} ${point.y}`)
    .join(" ");
  const first = coordinates[0];
  const last = coordinates[coordinates.length - 1];
  const baseline = round(height - pad);
  const area = `${line} L${last.x} ${baseline} L${first.x} ${baseline} Z`;
  return {
    empty: false,
    line,
    area,
    points: coordinates,
    max,
    total: values.reduce((sum, value) => sum + value, 0),
    width,
    height,
  };
}

export function areaChart(
  points,
  { width = 320, height = 96, pad = 6, label = "series", tone = "blue" } = {},
) {
  const geometry = chartGeometry(points, { width, height, pad });
  const gradientId = `chart-${tone}-${hash(`${label}:${geometry.total}:${geometry.points.length}`)}`;
  if (geometry.empty) {
    return `<div class="chart-empty" role="img" aria-label="${escapeAttr(label)} has no recorded data">No recorded data for this period</div>`;
  }
  return `<svg class="chart-svg chart-${escapeAttr(tone)}" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="${escapeAttr(
    label,
  )}">
    <defs>
      <linearGradient id="${gradientId}" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stop-color="currentColor" stop-opacity=".46"/>
        <stop offset="100%" stop-color="currentColor" stop-opacity="0"/>
      </linearGradient>
    </defs>
    <path class="chart-area" d="${geometry.area}" fill="url(#${gradientId})"/>
    <path class="chart-line" d="${geometry.line}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" pathLength="1"/>
  </svg>`;
}

export function sparkline(points, { width = 120, height = 34, pad = 3, tone = "blue" } = {}) {
  const geometry = chartGeometry(points, { width, height, pad });
  if (geometry.empty) return `<span class="sparkline-empty" aria-hidden="true"></span>`;
  return `<svg class="sparkline spark-${escapeAttr(tone)}" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-hidden="true">
    <path d="${geometry.line}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>`;
}

export function barChart(parts, { height = 10 } = {}) {
  const rows = Array.isArray(parts)
    ? parts
        .map((part) => ({
          label: String(part?.label ?? ""),
          value: Math.max(0, Number(part?.value) || 0),
          tone: String(part?.tone ?? "blue"),
        }))
        .filter((part) => part.value > 0)
    : [];
  const total = rows.reduce((sum, part) => sum + part.value, 0);
  if (!total) {
    return `<div class="distribution" role="img" aria-label="No recorded data"><span class="seg-pending" style="width:100%;opacity:.28"></span></div>`;
  }
  return `<div class="distribution" style="--bar-height:${Number(height) || 10}px" role="img" aria-label="${escapeAttr(
    rows.map((part) => `${part.label}: ${part.value}`).join(", "),
  )}">${rows
    .map(
      (part) =>
        `<span class="seg-${escapeAttr(part.tone)}" style="width:${(part.value / total) * 100}%" title="${escapeAttr(
          `${part.label}: ${part.value}`,
        )}"></span>`,
    )
    .join("")}</div>`;
}

function escapeAttr(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

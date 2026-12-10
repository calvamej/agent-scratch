"use strict";

/* Gráficos SVG sin librerías. Cada función dibuja dentro de un contenedor y no sabe nada del dashboard.
   Los textos se asignan con textContent y el tooltip es el <title> nativo del SVG. */

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attributes = {}, text) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function withTooltip(node, text) {
  node.append(svg("title", {}, text));
  return node;
}

/** Un máximo "redondo" para el eje Y y sus marcas: 1, 2, 5 por una potencia de 10. */
function niceScale(maxValue, ticks = 4) {
  if (!(maxValue > 0)) return { max: 1, step: 0.25 };
  const rough = maxValue / ticks;
  const magnitude = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 2.5, 5, 10].map((factor) => factor * magnitude).find((candidate) => candidate >= rough);
  return { max: step * Math.ceil(maxValue / step), step };
}

function emptyChart(container, message = "Sin datos en este rango") {
  container.replaceChildren(Object.assign(document.createElement("div"), { className: "chart-empty", textContent: message }));
}

const MARGIN = { top: 12, right: 14, bottom: 30, left: 54 };

function frame(container, width, height) {
  const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, class: "chart", role: "img", preserveAspectRatio: "xMidYMid meet" });
  container.replaceChildren(root);
  return root;
}

function drawAxes(root, { width, height, scale, labels, yFormat }) {
  const plotWidth = width - MARGIN.left - MARGIN.right;
  const plotHeight = height - MARGIN.top - MARGIN.bottom;
  for (let value = 0; value <= scale.max + scale.step / 2; value += scale.step) {
    const y = MARGIN.top + plotHeight - (value / scale.max) * plotHeight;
    root.append(svg("line", { x1: MARGIN.left, x2: width - MARGIN.right, y1: y, y2: y, class: "grid" }));
    root.append(svg("text", { x: MARGIN.left - 6, y: y + 4, class: "axis", "text-anchor": "end" }, yFormat(value)));
  }
  const every = Math.max(1, Math.ceil(labels.length / 7));
  labels.forEach((label, index) => {
    if (index % every !== 0) return;
    const x = MARGIN.left + (labels.length === 1 ? plotWidth / 2 : (index / (labels.length - 1)) * plotWidth);
    root.append(svg("text", { x, y: height - 8, class: "axis", "text-anchor": "middle" }, label));
  });
  return { plotWidth, plotHeight };
}

function legend(container, series) {
  const box = document.createElement("div");
  box.className = "legend";
  for (const item of series) {
    const entry = document.createElement("span");
    const swatch = document.createElement("i");
    swatch.style.background = item.color;
    entry.append(swatch, document.createTextNode(item.name));
    box.append(entry);
  }
  container.append(box);
}

/** Líneas en el tiempo. series: [{name, color, values: [número | null]}]. Un null corta la línea. */
function lineChart(container, { labels, series, yFormat = String, tooltipLabels = labels }) {
  const all = series.flatMap((item) => item.values).filter((value) => value !== null);
  if (!all.length) return emptyChart(container);
  const width = 640;
  const height = 240;
  const root = frame(container, width, height);
  const scale = niceScale(Math.max(...all));
  const { plotWidth, plotHeight } = drawAxes(root, { width, height, scale, labels, yFormat });
  const xAt = (index) => MARGIN.left + (labels.length === 1 ? plotWidth / 2 : (index / (labels.length - 1)) * plotWidth);
  const yAt = (value) => MARGIN.top + plotHeight - (value / scale.max) * plotHeight;
  for (const item of series) {
    let path = "";
    item.values.forEach((value, index) => {
      if (value === null) { path += " "; return; }
      const previousBreak = index === 0 || item.values[index - 1] === null;
      path += `${previousBreak ? "M" : "L"}${xAt(index).toFixed(1)},${yAt(value).toFixed(1)} `;
    });
    root.append(svg("path", { d: path.trim(), fill: "none", stroke: item.color, "stroke-width": 2, "stroke-linejoin": "round" }));
    item.values.forEach((value, index) => {
      if (value === null) return;
      root.append(withTooltip(svg("circle", { cx: xAt(index), cy: yAt(value), r: labels.length > 60 ? 1.5 : 3, fill: item.color }),
        `${tooltipLabels[index]} · ${item.name}: ${yFormat(value)}`));
    });
  }
  legend(container, series);
}

/** Barras verticales apiladas en el tiempo. series: [{name, color, values: [número]}], de abajo hacia arriba. */
function stackedBars(container, { labels, series, yFormat = String, tooltipLabels = labels }) {
  const totals = labels.map((_, index) => series.reduce((sum, item) => sum + (item.values[index] || 0), 0));
  if (!Math.max(0, ...totals)) return emptyChart(container);
  const width = 640;
  const height = 240;
  const root = frame(container, width, height);
  const scale = niceScale(Math.max(...totals));
  const { plotWidth, plotHeight } = drawAxes(root, { width, height, scale, labels, yFormat });
  const slot = plotWidth / labels.length;
  const barWidth = Math.max(2, Math.min(34, slot * 0.7));
  labels.forEach((_, index) => {
    let base = MARGIN.top + plotHeight;
    const x = MARGIN.left + slot * index + (slot - barWidth) / 2;
    for (const item of series) {
      const value = item.values[index] || 0;
      if (!value) continue;
      const barHeight = (value / scale.max) * plotHeight;
      base -= barHeight;
      root.append(withTooltip(svg("rect", { x, y: base, width: barWidth, height: barHeight, fill: item.color, rx: 1.5 }),
        `${tooltipLabels[index]} · ${item.name}: ${yFormat(value)}`));
    }
  });
  legend(container, series);
}

/** Barras horizontales agrupadas. rows: [{label, values: [número], note?}], series: [{name, color}]. */
function horizontalBars(container, { rows, series, format = String }) {
  const max = Math.max(0, ...rows.flatMap((row) => row.values));
  if (!rows.length || !max) return emptyChart(container);
  const labelWidth = 170;
  const valueWidth = 70;
  const barHeight = 14;
  const gap = 4;
  const rowHeight = series.length * (barHeight + gap) + 10;
  const width = 640;
  const height = rows.length * rowHeight + 8;
  const root = frame(container, width, height);
  const plotWidth = width - labelWidth - valueWidth;
  rows.forEach((row, rowIndex) => {
    const top = 4 + rowIndex * rowHeight;
    root.append(svg("text", { x: labelWidth - 8, y: top + (series.length * (barHeight + gap)) / 2 + 3, class: "axis label", "text-anchor": "end" }, row.label));
    series.forEach((item, seriesIndex) => {
      const value = row.values[seriesIndex] || 0;
      const y = top + seriesIndex * (barHeight + gap);
      const barWidth = Math.max(value ? 2 : 0, (value / max) * plotWidth);
      root.append(withTooltip(svg("rect", { x: labelWidth, y, width: barWidth, height: barHeight, fill: item.color, rx: 2 }),
        `${row.label} · ${item.name}: ${format(value)}${row.note ? ` · ${row.note}` : ""}`));
      root.append(svg("text", { x: labelWidth + barWidth + 6, y: y + 11, class: "axis" }, format(value)));
    });
  });
  if (series.length > 1) legend(container, series);
}

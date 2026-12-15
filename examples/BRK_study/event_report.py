"""Standalone HTML report for the 30-second BRK shock study."""

import json
from pathlib import Path
from string import Template

import pandas as pd

_HORIZONS = ["30s", "60s", "120s", "300s", "600s"]
_FIELDS = [
    "model", "ticker", "threshold", "sign", "n", "days", "same", *_HORIZONS,
    "delayed_mid", "after_spread", "low", "high",
]
_PAGE = Template("""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>BRK.B · 30-second shocks</title>
<style>
*{box-sizing:border-box}body{margin:2rem auto;padding:0 1rem;max-width:1040px;
font:15px/1.55 system-ui,sans-serif;color:#172e3b;background:#f5f8f8}
h1,h2,p{margin:0 0 .65rem}h1{font-size:clamp(1.8rem,4vw,2.7rem);letter-spacing:-.05em}
h2{font-size:1.15rem}section{margin:1rem 0;padding:1rem 1.2rem;background:white;
border:1px solid #dbe5e6;border-radius:10px}.muted,output{color:#435d68}
form,.kpis{display:flex;flex-wrap:wrap;gap:.65rem 1.4rem}select{font:inherit;padding:.25rem}
.kpis{margin:.85rem 0;padding:.65rem 0;border-block:1px solid #dbe5e6}
.kpis span{font-size:.87rem}.kpis b{display:block;font-size:1.05rem}
svg{display:block;width:100%;height:auto;max-height:225px}svg text{fill:#435d68;font:13px system-ui}
svg circle:focus{outline:2px solid #155b67;outline-offset:3px}output{display:block;min-height:1.6em}
.scroll{overflow:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th,td{text-align:right;white-space:nowrap;padding:.45rem .55rem;border-bottom:1px solid #dbe5e6}
th:first-child{text-align:left}tr.selected{background:#ecf6f5}
</style>
<main>
<h1>BRK.B response to 30-second shocks</h1>
<p class="muted">November 16 – December 15, 2026 · 20 evaluation sessions · Thresholds in σ</p>
<p>A · Raw &nbsp; B · SPY &nbsp; C · SPY + TLT &nbsp; D · SPY + TLT + SHY</p>
<p class="muted"><strong id="overview"></strong>
The two Alphabet classes and nested thresholds share observations.</p>
<form id="filters" aria-label="Event filters"></form>
<section>
<h2>Event response</h2>
<p class="muted">Cumulative BRK.B response after the shock, in basis points (bp).
Models B–D subtract factor moves. A negative response means BRK.B underperformed
the model, regardless of trade direction.</p>
<div id="metrics" class="kpis"></div>
<svg id="response" viewBox="0 0 640 205" role="img"
  aria-label="Post-event residual by horizon"></svg>
<output id="response-value"></output>
</section>
<section>
<h2>Model comparison</h2>
<p class="muted">Same is the contemporaneous BRK residual. Directional returns enter at +30s
and exit at +300s. Negative shocks use a hypothetical short. After-spread returns exclude
commissions. The 95% interval uses a day bootstrap on after-spread returns.</p>
<div class="scroll" role="region" aria-label="Model comparison table" tabindex="0"><table>
<thead id="head"></thead><tbody id="comparison"></tbody>
</table></div>
</section>
<section>
<h2>Lag correlation</h2>
<p class="muted">Lag in seconds. Positive means holdings lead BRK.</p>
<svg id="lag" viewBox="0 0 640 205" role="img" aria-label="Correlation by signed lag"></svg>
<output id="lag-value"></output>
</section>
</main>
<script type="application/json" id="data">$data</script>
<script>
const byId = id => document.getElementById(id);
const {summary, lags, horizons} = JSON.parse(byId("data").textContent);
byId("overview").textContent = summary.filter(r => r.after_spread < 0).length +
    " of " + summary.length + " tests averaged a loss after estimated spreads.";
const models = ["A", "B", "C", "D"];
const filters = {model: models, ticker: ["AAPL", "GOOGL", "GOOG"],
    threshold: [2, 3], sign: ["positive", "negative"]};
const fmt = (value, digits = 2) => value == null ? "—" : Number(value).toFixed(digits);
const signed = value => (value > 0 ? "+" : "") + value + "s";
const interval = row => row?.low == null && row?.high == null ? "—" :
    fmt(row.low) + " to " + fmt(row.high);
const bp = value => value == null ? "—" : fmt(value) + " bp";

for (const [key, options] of Object.entries(filters)) {
    const label = document.createElement("label");
    label.textContent = key[0].toUpperCase() + key.slice(1) + " ";
    const select = document.createElement("select");
    select.id = key;
    options.forEach(value => select.add(new Option(value, value)));
    select.value = String({model:"D", threshold:3}[key] ?? options[0]);
    select.onchange = render;
    label.append(select); byId("filters").append(label);
}
const headings = ["Model", "Events", "Days", "Same (bp)", ...horizons, "Delayed mid (bp)",
    "After spread (bp)", "95% interval (bp)"];
function tableRow(parent, cells, heading = false) {
    const row = parent.insertRow();
    cells.forEach((value, i) => {
        const cell = document.createElement(heading || i === 0 ? "th" : "td");
        if (cell.tagName === "TH") cell.scope = heading ? "col" : "row";
        cell.textContent = value; row.append(cell);
    });
    return row;
}
tableRow(byId("head"), headings, true);

function svgNode(tag, attrs, text) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text != null) node.textContent = text;
    return node;
}

function plot(id, points, ticks, xLabel, yLabel, showPoints = false) {
    const chart = byId(id), output = byId(id + "-value");
    chart.replaceChildren();
    const valid = points.filter(([, v]) => v != null);
    chart.onpointermove = chart.onpointerdown = chart.onpointerleave = null;
    output.textContent = valid.length ? "Hover over the plot for values." : "No observations.";
    if (!valid.length) return;
    const min = Math.min(0, ...valid.map(([, v]) => v));
    const max = Math.max(0, ...valid.map(([, v]) => v));
    const x = v => 64 + (v - ticks[0]) / (ticks.at(-1) - ticks[0]) * 554;
    const y = v => min === max ? 92 : 170 - (v - min) / (max - min) * 154;
    for (const v of new Set([min, 0, max])) {
        chart.append(svgNode("line", {x1: 64, x2: 618, y1: y(v), y2: y(v), stroke: "#dbe5e6"}),
            svgNode("text", {x: 57, y: y(v) + 4, "text-anchor": "end"}, yLabel(v)));
    }
    for (const v of ticks) {
        chart.append(svgNode("text", {x: x(v), y: 194, "text-anchor": "middle"}, xLabel(v)));
    }
    let path = "", gap = true;
    for (const [t, v] of points) {
        if (v == null) { gap = true; continue; }
        path += (gap ? "M" : "L") + x(t) + " " + y(v) + " ";
        gap = false;
    }
    chart.append(svgNode("path", {d: path, fill: "none", stroke: "#126b73", "stroke-width": 2.5}));
    const describe = ([t, v]) => { output.textContent = xLabel(t) + " · " + yLabel(v); };
    if (showPoints || valid.length === 1) {
        for (const point of valid) {
            const [t, v] = point;
            const dot = svgNode("circle", {cx: x(t), cy: y(v), r: 4, fill: "#126b73", tabindex: 0,
                "aria-label": xLabel(t) + ", " + yLabel(v)});
            dot.onfocus = () => describe(point);
            chart.append(dot);
        }
    }
    chart.onpointermove = chart.onpointerdown = event => {
        const point = new DOMPoint(event.clientX, event.clientY);
        const local = point.matrixTransform(chart.getScreenCTM().inverse()).x;
        describe(valid.reduce((a, b) => Math.abs(x(b[0]) - local) < Math.abs(x(a[0]) - local)
            ? b : a));
    };
    chart.onpointerleave = () => { output.textContent = "Hover over the plot for values."; };
}

function render() {
    const {model, ticker, threshold, sign} = Object.fromEntries(
        Object.keys(filters).map(key => [key, byId(key).value])
    );
    const rows = summary.filter(r => r.ticker === ticker && String(r.threshold) === threshold
        && r.sign === sign);
    const row = rows.find(r => r.model === model);
    const metrics = [["Events", fmt(row?.n, 0)], ["Days", fmt(row?.days, 0)],
        ["Same", bp(row?.same)], ["Delayed midpoint", bp(row?.delayed_mid)],
        ["After spread", bp(row?.after_spread)], ["95% interval (bp)", interval(row)]];
    byId("metrics").replaceChildren(...metrics.map(([name, value]) => {
        const item = document.createElement("span"), bold = document.createElement("b");
        bold.textContent = value; item.append(name, bold); return item;
    }));
    const body = byId("comparison");
    body.replaceChildren();
    for (const key of models) {
        const r = rows.find(item => item.model === key);
        const cells = [key, fmt(r?.n, 0), fmt(r?.days, 0), fmt(r?.same),
            ...horizons.map(h => fmt(r?.[h])), fmt(r?.delayed_mid),
            fmt(r?.after_spread), interval(r)];
        tableRow(body, cells).classList.toggle("selected", key === model);
    }
    plot("response", horizons.map(h => [parseInt(h, 10), row?.[h]]),
        [30, 120, 300, 600], signed, bp, true);
    const series = lags.filter(r => r.model === model && r.ticker === ticker);
    plot("lag", series.map(r => [r.seconds, r.corr]), [-600, -300, 0, 300, 600],
        signed, v => fmt(v, 3));
}
render();
</script></html>""")


def write_report(summary: pd.DataFrame, lags: pd.DataFrame, path: Path) -> Path:
    """Write a portable HTML report and return the output path."""
    lag_rows = lags.reindex(columns=["model", "ticker", "seconds", "corr"])
    lag_rows["seconds"] = pd.to_numeric(lag_rows["seconds"], errors="coerce")
    lag_rows = lag_rows[lag_rows["seconds"].between(-600, 600)].sort_values("seconds")
    data = json.dumps({
        "summary": json.loads(summary.reindex(columns=_FIELDS).to_json(orient="records")),
        "lags": json.loads(lag_rows.to_json(orient="records")),
        "horizons": _HORIZONS,
    }).replace("<", r"\u003c")
    path.write_text(_PAGE.substitute(data=data), encoding="utf-8")
    return path

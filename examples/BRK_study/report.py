"""Write a standalone report for the BRK holdings-basket study."""

import json
from pathlib import Path
from string import Template

import pandas as pd

_PAGE = Template("""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>BRK · Holdings basket study</title>
<style>
*{box-sizing:border-box}body{margin:2.5rem auto;padding:0 1rem;max-width:1040px;
font:15px/1.5 system-ui,sans-serif;color:#172c3b;background:#f5f7f7}
h1{font-size:2.4rem;letter-spacing:-.05em}h1,h2,h3,p{margin:0 0 .6rem}
section{margin:1rem 0;padding:1.2rem;background:white;border:1px solid #dbe3e5;border-radius:10px}
.controls{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem 1.1rem}
input,select,button{font:inherit;accent-color:#126e75}canvas{display:block;width:100%;height:170px}
figure{margin:1rem 0}output{display:block;min-height:1.6em;color:#3c5565;font-size:.87rem}
.muted{color:#3c5565}.brk{color:#126e75}.basket{color:#a44b19}
.table{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:.45rem .7rem;border-bottom:1px solid #dbe3e5;text-align:right;white-space:nowrap}
th:first-child{text-align:left}
</style>
<main>
<h1>BRK.B and its top ten holdings</h1>
<p>Holdout · $period · New York time · 1 bp = 0.01%</p>
<section><h2>Five-minute catch-up test</h2>
<p>$summary</p>
<p class="muted">Buy BRK.B one minute after z is below −2, hold five minutes.
Spread estimates use separate bid and ask minute closes. No commissions or slippage.</p>
</section>
<section><h2>Intraday tracking</h2>
<div class="controls"><label>New York trading day <select id="day"></select></label>
<label>Zoom start <input id="start" type="range" min="0" value="0"></label>
<label>Zoom end <input id="end" type="range" min="0"></label>
<button id="reset" type="button">Reset zoom</button><span id="window" class="muted"></span></div>
<figure><h3>Actual vs holdings · trailing 5-minute moves (bp)</h3>
<p><strong class="brk">— BRK</strong> · <strong class="basket">– – Holdings basket</strong></p>
<canvas id="moves" role="img" aria-label="BRK and holdings moves"></canvas>
<output></output></figure>
<figure><h3>Gap · BRK minus holdings (bp)</h3>
<canvas id="gap" role="img" aria-label="Gap in basis points"></canvas><output></output></figure>
<figure><h3>Gap z-score</h3>
<canvas id="z" role="img" aria-label="Gap z-score"></canvas><output></output></figure>
</section>
<section><h2>Lag correlation</h2><p class="muted">Positive lag minutes mean holdings lead BRK.</p>
<figure><canvas id="lag" role="img" aria-label="Correlation by signed lag in minutes"></canvas>
<output></output></figure></section>
<section><h2>Held-out conditional returns</h2>
<p class="muted">Mean forward BRK midpoint return in bp by z-score bucket, after a one-minute
delay. Windows overlap. n counts shared signals with all horizons.</p>
<div class="table">$outcomes</div></section>
<section><h2>Liquidity · 60-session medians</h2><div class="table">$liquidity</div></section>
</main><script type="application/json" id="data">$data</script><script>
const byId = id => document.getElementById(id);
const {days, lags} = JSON.parse(byId("data").textContent);
const day = byId("day"), start = byId("start"), end = byId("end");
const clock = m => [Math.floor(m / 60), m % 60].map(v => String(v).padStart(2, "0")).join(":");
const fmt = x => x === null ? "—" : x.toFixed(2);
const colors = ["#126e75", "#a44b19"];
const panels = [["moves", [1, 2], ["BRK", "Holdings"]], ["gap", [3], ["Gap"]], ["z", [4], ["z"]]];
function plot(id, rows, columns, labels, xLabel, minuteBars = false) {
    const canvas = byId(id), output = canvas.nextElementSibling;
    const w = canvas.clientWidth, h = canvas.clientHeight, ratio = devicePixelRatio || 1;
    if (!w || !h) return;
    canvas.width = w * ratio; canvas.height = h * ratio;
    const ctx = canvas.getContext("2d");
    ctx.scale(ratio, ratio); ctx.font = "11px system-ui"; ctx.fillStyle = "#3c5565";
    output.textContent = "Hover for values";
    const values = rows.flatMap(row => columns.map(i => row[i])).filter(v => v !== null);
    if (!values.length) {
        ctx.fillText("No observations in this range", 12, 27); output.textContent = "—";
        canvas.onpointermove = null; return;
    }
    let low = Math.min(0, ...values), high = Math.max(0, ...values);
    if (low === high) { low -= 1; high += 1; }
    const left = 57, right = w - 12, bottom = h - 24;
    const first = rows[0][0], last = rows.at(-1)[0];
    const x = v => first === last ? (left + right) / 2 :
        left + (v - first) / (last - first) * (right - left);
    const y = v => bottom - (v - low) / (high - low) * (bottom - 12);
    for (const value of new Set([low, 0, high])) {
        ctx.fillText(fmt(value), 2, y(value) + 4); ctx.strokeStyle = "#dbe3e5";
        ctx.beginPath(); ctx.moveTo(left, y(value)); ctx.lineTo(right, y(value)); ctx.stroke();
    }
    ctx.fillText(xLabel(first), left, h - 5);
    if (first !== last) {
        ctx.textAlign = "right"; ctx.fillText(xLabel(last), right, h - 5);
    }
    columns.forEach((column, i) => {
        ctx.strokeStyle = ctx.fillStyle = colors[i]; ctx.setLineDash(i ? [5, 3] : []);
        ctx.beginPath();
        let previous = null;
        for (const row of rows) {
            if (row[column] === null) { previous = null; continue; }
            const px = x(row[0]), py = y(row[column]);
            if (previous && (!minuteBars || row[0] - previous[0] === 1)) ctx.lineTo(px, py);
            else { ctx.moveTo(px, py); ctx.fillRect(px - 1, py - 1, 2, 2); }
            previous = row;
        }
        ctx.stroke();
    });
    canvas.onpointermove = event => {
        const offset = event.clientX - canvas.getBoundingClientRect().left;
        const row = rows.reduce((a, b) => Math.abs(x(b[0]) - offset) < Math.abs(x(a[0]) - offset)
            ? b : a);
        output.textContent = xLabel(row[0]) + " · " +
            columns.map((column, i) => labels[i] + " " + fmt(row[column])).join(" · ");
    };
}
function redraw() {
    const rows = (days[day.value] || []).slice(Number(start.value), Number(end.value) + 1);
    byId("window").textContent = rows.length ?
        clock(rows[0][0]) + "–" + clock(rows.at(-1)[0]) : "—";
    for (const [id, columns, labels] of panels) plot(id, rows, columns, labels, clock, true);
    plot("lag", lags, [1], ["Correlation"], n => (n > 0 ? "+" : "") + n + " min");
}
function reset() {
    end.max = start.max = Math.max(0, (days[day.value] || []).length - 1);
    start.value = 0; end.value = end.max; redraw();
}
for (const date of Object.keys(days)) day.add(new Option(date, date));
if (!day.options.length) day.add(new Option("No minute bars", ""));
for (const input of [start, end]) input.oninput = () => {
    if (+start.value > +end.value) (input === start ? end : start).value = input.value;
    redraw();
};
day.onchange = byId("reset").onclick = reset;
addEventListener("resize", redraw); reset();
</script></html>""")


def write_report(frame: pd.DataFrame, liquidity: pd.DataFrame, lags: pd.DataFrame,
                 outcomes: pd.DataFrame, path: Path, *, events=None) -> Path:
    """Save the offline study report and return its path."""
    frame = frame.loc[frame.index.notna()].sort_index()
    index = pd.DatetimeIndex(frame.index)
    if index.tz is not None:
        index = index.tz_convert("America/New_York")
    days: dict[str, list[list[float | None]]] = {}
    moves = frame.reindex(columns=["brk", "basket", "gap", "z"]).to_json(orient="values")
    for stamp, row in zip(index, json.loads(moves), strict=True):
        days.setdefault(stamp.date().isoformat(), []).append([stamp.hour * 60 + stamp.minute, *row])
    lag_rows = [[int(key), value] for key, value in json.loads(
        lags.reindex(columns=["corr"]).sort_index()["corr"].to_json()
    ).items()]
    data = json.dumps({"days": days, "lags": lag_rows}).replace("<", r"\u003c")

    def table(rows: pd.DataFrame, columns: list[str]) -> str:
        numbers = rows.reindex(columns=columns).apply(pd.to_numeric, errors="coerce").astype(float)
        return numbers.replace([float("inf"), -float("inf")], float("nan")).to_html(
            na_rep="—", float_format="{:,.2f}".format, formatters={"n": "{:,.0f}".format},
            escape=True, border=0,
        )

    summary = "No eligible events."
    if events is not None and len(events):
        summary = (f"{len(events)} non-overlapping events averaged "
                   f"{events['5m'].mean():+.2f} bp at midpoints and "
                   f"{events['net'].mean():+.2f} bp after estimated spreads.")
    path.write_text(_PAGE.substitute(
        period=f"{index.min().date()} to {index.max().date()}", summary=summary,
        data=data, liquidity=table(liquidity, ["spread_bp", "trades_min", "usd_min"]),
        outcomes=table(outcomes, ["1m", "5m", "15m", "30m", "60m", "n"]),
    ), encoding="utf-8")
    return path

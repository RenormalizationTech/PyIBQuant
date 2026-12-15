"use strict";

const byId = id => document.getElementById(id);
const dashboardData = JSON.parse(byId("dashboard-data").textContent);
const unchanged = new WeakMap();
const missing = "—";

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function setText(id, text) {
    const node = byId(id);
    if (node.textContent !== text) node.textContent = text;
}

function replaceWhenChanged(node, value, build) {
    const signature = JSON.stringify(value);
    if (unchanged.get(node) === signature) return;
    node.replaceChildren(...build());
    unchanged.set(node, signature);
}

function numeric(value) {
    if (value == null || value === "" || typeof value === "boolean") return null;
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
}

function number(value, digits = 2) {
    const parsed = numeric(value);
    return parsed == null ? missing : parsed.toLocaleString(undefined, {
        maximumFractionDigits: digits
    });
}

function money(value, currency, digits = 2) {
    const parsed = numeric(value);
    if (parsed == null) return missing;
    if (!/^[A-Z]{3}$/.test(currency ?? "")) return number(parsed, digits);
    return parsed.toLocaleString(undefined, {
        style: "currency", currency, maximumFractionDigits: Math.max(digits, 2)
    });
}

function dateTime(value, options) {
    const date = new Date(value ?? "");
    return Number.isFinite(date.getTime()) ? date.toLocaleString(undefined, options) : missing;
}

function label(key) {
    return key.replaceAll("_", " ").replace(/^./, c => c.toUpperCase()).replace(/\bpnl\b/i, "P&L");
}

const currencyFields = new Set(["average_cost", "market_value", "unrealized_pnl", "realized_pnl",
    "limit_price", "price", "bid", "ask", "mark", "net_pnl", "commissions", "commission",
    "observed_drawdown", "gross"]);
const numericFields = new Set([...currencyFields, "multiplier", "quantity", "filled", "remaining",
    "order_count", "execution_count", "orders_used", "order_limit", "target",
    "simulation", "paper", "difference"]);

function formatCell(key, value, row, currency) {
    if (value == null || value === "") return missing;
    if (key.endsWith("_at") || key === "mark_time" || key === "bar_time" || key === "time") {
        return Number.isFinite(Date.parse(value)) ? dateTime(value) : String(value);
    }
    if (currencyFields.has(key)) {
        const units = key === "commission" ? row.fee_currency : row.currency;
        const precise = ["limit_price", "price", "bid", "ask", "mark", "average_cost"].includes(key);
        return money(value, units ?? currency, precise ? 6 : 2);
    }
    if (numericFields.has(key)) {
        return row.metric?.includes("(USD)") ? money(value, "USD", 6) : number(value, 6);
    }
    return String(value);
}

function facts(rows, className = "facts") {
    const list = element("dl", null, className);
    for (const [term, value, tone] of rows) {
        const item = element("div", null, className === "kpis" ? "kpi" : null);
        item.append(element("dt", term), element("dd", value ?? missing, tone));
        list.append(item);
    }
    return list;
}

function paragraph(id, text, className = "muted small") {
    const node = element("p", null, className);
    if (id) node.id = id;
    if (text) node.textContent = text;
    return node;
}

function slot(id, className) {
    const node = element("div", null, className);
    node.id = id;
    return node;
}

function panel(title, ...body) {
    const section = element("section", null, "panel");
    section.append(element("h2", title), ...body);
    return section;
}

function table(id, rows, fields, title, currency = "USD") {
    const container = byId(id);
    const keys = Object.keys(fields);
    const values = rows.map(row => keys.map(key => formatCell(key, row[key], row, currency)));
    container.classList.add("table-scroll");
    if (values.length) {
        container.setAttribute("role", "region");
        container.setAttribute("aria-label", title);
        container.tabIndex = 0;
    } else {
        container.removeAttribute("role");
        container.removeAttribute("aria-label");
        container.removeAttribute("tabindex");
    }
    replaceWhenChanged(container, values, () => {
        if (!values.length) return [paragraph(null, "None recorded")];
        const grid = element("table");
        grid.createCaption().className = "visually-hidden";
        grid.caption.textContent = title;
        const head = grid.createTHead().insertRow();
        for (const key of keys) {
            const th = element("th", fields[key], numericFields.has(key) ? "numeric" : null);
            th.scope = "col";
            head.append(th);
        }
        const body = grid.createTBody();
        for (const row of values) {
            const tr = body.insertRow();
            row.forEach((value, index) => {
                const td = tr.insertCell();
                td.textContent = value;
                if (numericFields.has(keys[index])) td.className = "numeric";
            });
        }
        return [grid];
    });
}

function columns(...keys) {
    return Object.fromEntries(keys.map(key => [key, label(key)]));
}

function issues(id, messages) {
    replaceWhenChanged(byId(id), messages, () => {
        if (!messages.length) return [];
        const ul = element("ul", null, "issue-list");
        for (const message of messages) ul.append(element("li", message));
        return [ul];
    });
}

const chartViews = new Map();
const chartColors = ["#244bc7", "#097764", "#a45217"];
const chartDashes = [[], [7, 4], [2, 4]];
const chartLabels = {
    value: "Net liquidation", cash: "Cash balance", daily: "Daily P&L",
    realized: "Realized P&L", unrealized: "Unrealized P&L",
    net: "Net P&L", exposure: "Gross exposure"
};

function chart(id, points, fields, currency) {
    const root = byId(id);
    let view = chartViews.get(root);
    if (!view) {
        const canvas = element("canvas");
        canvas.setAttribute("aria-hidden", "true");
        const note = paragraph(null);
        const legend = element("ul", null, "chart-key");
        root.classList.add("chart");
        root.append(legend, canvas, note);
        view = {canvas, note, legend};
        new ResizeObserver(() => paintChart(view)).observe(canvas);
        chartViews.set(root, view);
    }
    const signature = JSON.stringify([fields, points, currency]);
    if (view.signature === signature) return;
    // Keep gaps and null values so separate account sessions never join visually.
    const series = fields.map(field => ({
        label: chartLabels[field],
        samples: points.map(point => ({
            time: Date.parse(point.time), value: numeric(point[field]),
            gap: point.gap, session: point.session
        })).filter(point => Number.isFinite(point.time))
    }));
    Object.assign(view, {series, currency, signature});
    view.legend.hidden = series.length < 2;
    replaceWhenChanged(view.legend, fields, () => series.map(({label: name}, index) => {
        const item = element("li", name);
        item.className = "series-" + index;
        return item;
    }));
    view.note.textContent = series.map(({label, samples}) => {
        const valid = samples.filter(point => point.value != null);
        if (!valid.length) return label + " has no recorded observations";
        const first = valid[0];
        const latest = valid.at(-1);
        const count = valid.length === 1 ? "1 observation" : valid.length + " observations";
        return label + " · " + count + " · " + money(first.value, currency) + " to " +
            money(latest.value, currency);
    }).join(" · ");
    paintChart(view);
}

function paintChart({canvas, series, currency}) {
    if (!series) return;
    const {width, height} = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    const g = canvas.getContext("2d");
    g.scale(ratio, ratio);
    g.font = "11px system-ui";
    g.fillStyle = "#52637a";
    const valid = series.flatMap(row => row.samples).filter(sample => sample.value != null);
    if (!valid.length) {
        g.fillText("Waiting for account observations", 10, 26);
        return;
    }

    let low = Infinity, high = -Infinity, start = Infinity, end = -Infinity;
    for (const {value, time} of valid) {
        low = Math.min(low, value);
        high = Math.max(high, value);
        start = Math.min(start, time);
        end = Math.max(end, time);
    }
    const cushion = high === low ? Math.max(Math.abs(high) * .01, .01) : (high - low) * .12;
    low -= cushion;
    high += cushion;
    const ticks = [high, (high + low) / 2, low].map(v => money(v, currency));
    const left = Math.min(width / 3, Math.max(...ticks.map(t => g.measureText(t).width)) + 12);
    const top = 12, bottom = height - 29, right = width - 10;
    const x = time => start === end ? (left + right) / 2 :
        left + (time - start) * (right - left) / (end - start);
    const y = value => bottom - (value - low) * (bottom - top) / (high - low);
    ticks.forEach((text, index) => {
        const pos = top + index * (bottom - top) / 2;
        g.strokeStyle = "#dfe6ef";
        g.beginPath();
        g.moveTo(left, pos);
        g.lineTo(right, pos);
        g.stroke();
        g.fillText(text, 0, pos + 4, left - 5);
    });
    const timeLabel = time => dateTime(time, {
        month: "short", day: "numeric", hour: "numeric", minute: "2-digit"
    });
    g.fillText(timeLabel(start), left, height - 7, (right - left) / 2);
    if (start !== end) {
        g.textAlign = "right";
        g.fillText(timeLabel(end), right, height - 7, (right - left) / 2);
        g.textAlign = "left";
    }

    series.forEach(({samples}, index) => {
        let previous = null;
        g.strokeStyle = g.fillStyle = chartColors[index];
        g.lineWidth = 2;
        g.setLineDash(chartDashes[index]);
        for (const sample of samples) {
            if (sample.value == null) {
                previous = null;
                continue;
            }
            const px = x(sample.time), py = y(sample.value);
            g.beginPath();
            if (previous && !sample.gap && previous.session === sample.session) {
                g.moveTo(x(previous.time), y(previous.value));
                g.lineTo(px, py);
                g.stroke();
            } else {
                g.arc(px, py, 2.5, 0, 2 * Math.PI);
                g.fill();
            }
            previous = sample;
        }
        if (previous) {
            g.beginPath();
            g.arc(x(previous.time), y(previous.value), 3, 0, 2 * Math.PI);
            g.fill();
        }
    });
}

function renderMetrics(data) {
    const {latest, currency, funding} = data;
    const pnl = data.snapshot.pnl;
    const daily = pnl?.validated === false ? null : numeric(pnl?.daily ?? latest.daily);
    const rows = [
        ["Net liquidation", money(latest.value, currency)],
        ["Daily P&L", money(daily, currency), daily > 0 ? "gain" : daily < 0 ? "loss" : null],
        ["Settled cash", money(latest.settled, currency)],
        ["Cash budget", money(funding.usable, "USD")]
    ];
    replaceWhenChanged(byId("overview-metrics"), rows, () => [...facts(rows, "kpis").children]);
}

function openButton(text, tab) {
    const button = element("button", text, "text-button");
    button.type = "button";
    button.dataset.tab = tab;
    return button;
}

function renderAlerts(data, {live = false, stale = false} = {}) {
    const {snapshot, risk, funding, operator, working_orders: working} = data;
    const rows = [];
    if (stale) rows.push(["Observer refresh failed. Showing the last received snapshot.", "Retry"]);
    if (risk.stop) rows.push(["Order stop is latched. " + risk.stop.reason, "Portfolio"]);
    else if (operator?.halted) rows.push(["Emergency stop requested. Verify the journal and working orders.", "Portfolio"]);
    for (const reason of data.budget_blocks ?? []) rows.push([reason, "Portfolio"]);
    if (snapshot.execution_issues?.length) rows.push(["Execution reconciliation required.", "History"]);
    if (working) rows.push([working + (working === 1 ? " working or unresolved order." :
        " working or unresolved orders."), "History"]);
    const recorded = data.recorded_status ?? snapshot.status;
    if (["disconnected", "failed", "synchronizing"].includes(recorded) || (live && !snapshot.complete)) {
        const connection = recorded === "disconnected" ? "Account connection lost." :
            recorded === "failed" ? "Account connection failed." : "Account download incomplete.";
        rows.push([connection, "History"]);
    }
    if (snapshot.pnl?.validated === false) {
        rows.push(["Broker P&L is unvalidated. Current P&L is unavailable.", "History"]);
    }
    const duplicateReasons = new Set(snapshot.execution_issues ?? []);
    if (working) {
        duplicateReasons.add("Owned order remains unresolved");
        duplicateReasons.add("Foreign working order has an untracked commitment");
    }
    if (!snapshot.complete) duplicateReasons.add("Account is not synchronized");
    const fundingIssues = [...new Set(funding.blocked_reasons ?? [])]
        .filter(reason => !duplicateReasons.has(reason));
    if (fundingIssues.length) rows.push(["Funding restricted. " + fundingIssues.join(" · "), "Portfolio"]);

    const root = byId("alerts");
    root.hidden = !rows.length;
    replaceWhenChanged(root, rows, () => {
        const list = element("ul");
        for (const [text, destination] of rows) {
            const item = element("li");
            item.append(element("p", text));
            if (live) item.append(openButton(destination, destination.toLowerCase()));
            list.append(item);
        }
        return [list];
    });
}

function renderComparison(report) {
    const root = byId("comparison");
    root.hidden = !report;
    if (!report) return;
    if (!root.childElementCount) root.append(
        element("h2", "Simulation comparison"), paragraph("comparison-run"),
        paragraph("comparison-period"), slot("comparison-warnings"), slot("metrics")
    );
    setText("comparison-run", (report.symbol ?? "") + " · Run " + report.run_id);
    const period = (start, end) => dateTime(start) + " to " + dateTime(end);
    setText("comparison-period", "Simulation " + period(report.simulation_start, report.simulation_end) +
        " · Paper " + period(report.paper_start, report.paper_end) + " · Difference is paper minus simulation");
    issues("comparison-warnings", report.warnings);
    table("metrics", report.metrics, columns("metric", "simulation", "paper", "difference"),
        "Simulation comparison");
}

function renderPortfolio(data) {
    const root = byId("portfolio-details");
    const {snapshot, latest, funding, risk, currency} = data;
    if (!root.childElementCount) root.append(
        panel("Positions", slot("positions")),
        panel("Cash and buying power", slot("cash-facts")),
        panel("Funding and account controls", slot("funding-facts"), slot("funding-issues"),
            element("h3", "Settlement obligations", "details-heading"), slot("settlements"))
    );
    table("positions", snapshot.positions, columns("symbol", "local_symbol", "asset_type",
        "multiplier", "quantity", "average_cost", "market_value", "unrealized_pnl", "currency"),
        "Account positions", currency);
    const cash = [["Cash balance", latest.cash], ["Settled cash", latest.settled],
        ["Buying power", latest.buying_power], ["Available funds", latest.available]]
        .map(([name, value]) => [name, money(value, currency)]);
    replaceWhenChanged(byId("cash-facts"), cash, () => [facts(cash)]);
    const limits = risk.limits ?? {};
    const rows = [
        ["Usable cash", money(funding.usable, "USD")],
        ["Local cash ceiling", money(funding.cash_ceiling, "USD")],
        ["Fee reserve", money(funding.fee_reserve, "USD")],
        ["Unsettled cash estimate", money(funding.unsettled_estimate, "USD")],
        ["Unsettled sales", money(funding.local_unsettled, "USD")],
        ["Pending buys estimate", money(funding.pending_buy_estimate, "USD")],
        ["Settlement policy", funding.settlement_policy?.version ?? "No baseline recorded"],
        ["Order stop", risk.stop ? "Latched · " + dateTime(risk.stop.since) : "Clear"],
        ["Daily intents · " + (risk.day ?? missing) + " ET",
            number(risk.orders) + " / " + (limits.max_daily_orders ?? "no daily cap")],
        ["Daily gross notional", money(risk.gross_notional, "USD") + " / " +
            (limits.max_daily_notional == null ? "no daily cap" : money(limits.max_daily_notional, "USD"))]
    ];
    replaceWhenChanged(byId("funding-facts"), rows, () => [facts(rows)]);
    issues("funding-issues", funding.blocked_reasons ?? []);
    table("settlements", funding.settlement_obligations ?? [], columns("exec_id", "currency",
        "gross", "trade_date", "settlement_date", "released"), "Settlement obligations");
}

function renderHistory(data) {
    const root = byId("account-history");
    if (!root.childElementCount) root.append(
        panel("Net liquidation", slot("history-value")),
        panel("Cash balance", slot("history-cash")),
        panel("Broker P&L", slot("history-pnl"))
    );
    chart("history-value", data.points, ["value"], data.currency);
    chart("history-cash", data.points, ["cash"], data.currency);
    chart("history-pnl", accountPnlPoints(data), ["daily", "realized", "unrealized"], data.currency);
}

function accountPnlPoints(data) {
    const pending = Date.parse(data.pnl_pending_since ?? "");
    if (!Number.isFinite(pending)) return data.points;
    return data.points.map(point =>
        point.session === data.snapshot.session && Date.parse(point.time) >= pending ?
            {...point, daily: null, realized: null, unrealized: null} : point
    );
}

function renderRecords({snapshot}) {
    const root = byId("account-records");
    if (!root.childElementCount) root.append(
        panel("Orders", paragraph(null, "Observed clients"), slot("orders")),
        panel("Executions and fees", slot("executions")),
        panel("Account fields and data status", slot("fields"), slot("errors"))
    );
    table("orders", snapshot.orders, columns("order_id", "client_id", "symbol", "local_symbol",
        "multiplier", "side", "quantity", "limit_price", "status", "filled", "remaining", "tag"),
        "Account orders");
    table("executions", snapshot.executions, columns("exec_id", "symbol", "local_symbol",
        "multiplier", "side", "quantity", "price", "commission", "fee_currency", "broker_time"),
        "Executions and fees");
    table("fields", snapshot.values, columns("tag", "currency", "value", "received_at", "source"),
        "Account fields");
    issues("errors", [...snapshot.errors, ...(snapshot.execution_issues ?? [])]);
}

function strategyName(run) {
    return run?.strategy_name ?? run?.execution?.entry_when ?? "Strategy";
}

function renderStrategyList(data) {
    const root = byId("strategy-list");
    if (!root.childElementCount) root.append(
        panel("Strategy activity", paragraph("strategy-source"), slot("strategy-activity")),
        panel("Recorded runs", slot("runs"))
    );
    setText("strategy-source", data.operator ? "Local runner status" : "Last recorded journal activity");
    const records = new Map(data.runs.map(run => [run.run_id, run]));
    const runnerRows = data.operator?.runners ?? data.runs.filter(run => run.status !== "stopped");
    const rows = runnerRows.map(runner => {
        const record = records.get(runner.run_id);
        const signal = record?.last_signal;
        return {...runner, ...signal, strategy: strategyName(record),
            orders_used: record?.orders_used ?? record?.order_count,
            order_limit: record?.config?.max_orders};
    });
    table("strategy-activity", rows, columns("symbol", "strategy", "mode", "status", "target",
        "bid", "ask", "bar_time", "orders_used", "order_limit", "reason", "run_id"), "Strategy activity");
    table("runs", data.runs, columns("run_id", "symbol", "strategy_name", "mode", "status",
        "order_count", "execution_count", "realized_pnl", "unrealized_pnl", "net_pnl",
        "commissions", "observed_drawdown"), "Recorded strategy runs");
}

function chooseRun(runs, selected) {
    return runs.find(run => run.run_id === selected) ??
        runs.findLast(run => run.execution_count > 0) ?? runs.at(-1);
}

function renderRunDetails(data, selected, onSelect) {
    const root = byId("run-details");
    if (!root.childElementCount) {
        const select = element("select");
        select.id = "run-select";
        select.setAttribute("aria-label", "Inspect run");
        select.addEventListener("change", () => onSelect(select.value));
        const markers = slot("markers");
        const details = element("output");
        details.id = "fill-details";
        root.append(panel("Inspect a strategy run", select, paragraph("run-status"),
            paragraph("run-config"), slot("run-cards"), slot("run-issues"),
            element("h3", "Execution prices · first receipt time", "details-heading"),
            paragraph(null, "Focus, tap or hover over an execution marker for details."),
            markers, details,
            element("h3", "Run P&L", "details-heading"), slot("run-pnl"),
            element("h3", "Owned gross exposure", "details-heading"), slot("run-exposure"),
            element("h3", "Run orders", "details-heading"), slot("run-orders"),
            element("h3", "Owned quantities and observed marks", "details-heading"), slot("run-positions"),
            element("h3", "Run executions and fees", "details-heading"), slot("run-fills")));
    }
    root.hidden = !data.runs.length;
    if (root.hidden) return null;
    const run = chooseRun(data.runs, selected);
    const choices = data.runs.map(row => [row.run_id, row.symbol + " · " +
        dateTime(row.started_at) + " · " + row.run_id.slice(0, 10)]);
    const select = byId("run-select");
    replaceWhenChanged(select, choices, () => choices.map(([id, text]) => new Option(text, id)));
    if (select.value !== run.run_id) select.value = run.run_id;
    setText("run-status", [run.status, run.mark_status,
        run.complete ? "Fills reconciled" : "Incomplete attribution", run.last_pause_reason].filter(Boolean).join(" · "));
    const config = run.config ?? {};
    setText("run-config", "Window " + (run.lookback ?? config.window ?? missing) +
        " · Target cap " + (config.quantity ?? missing) + " · Order cap " + (config.max_orders ?? missing) +
        " · Session loss cap " + money(config.max_session_loss, "USD") +
        (run.checkpoint_version ? " · Checkpoint recorded" : " · Reporting only"));
    const values = [["Net P&L", run.net_pnl], ["Realized P&L", run.realized_pnl],
        ["Unrealized P&L", run.unrealized_pnl], ["Commissions", run.commissions],
        ["Gross exposure", run.gross_exposure], ["Observed drawdown", run.observed_drawdown],
        ["Gross realized", run.gross_realized], ["Cash flow", run.cash_flow]]
        .map(([name, value]) => [name, money(value, "USD")]);
    replaceWhenChanged(byId("run-cards"), values, () => [facts(values)]);
    issues("run-issues", run.issues ?? []);
    drawMarkers(run);
    chart("run-pnl", run.points, ["net", "realized"], "USD");
    chart("run-exposure", run.points, ["exposure"], "USD");
    table("run-orders", run.orders, columns("order_id", "client_id", "symbol", "side", "quantity",
        "status", "filled"), "Run orders");
    table("run-positions", run.positions, columns("con_id", "quantity", "mark", "mark_time"),
        "Run positions");
    table("run-fills", run.executions, columns("exec_id", "side", "quantity", "price", "commission",
        "fee_currency"), "Run executions");
    return run.run_id;
}

function drawMarkers(run) {
    const root = byId("markers");
    replaceWhenChanged(root, [run.run_id, run.executions], () => {
        setText("fill-details", "");
        const contracts = new Map();
        for (const fill of run.executions) {
            const time = Date.parse(fill.first_received_at ?? fill.received_at);
            const price = numeric(fill.price);
            if (!Number.isFinite(time) || price == null || price <= 0) continue;
            const contract = fill.con_id ?? fill.local_symbol ?? fill.symbol;
            if (!contracts.has(contract)) contracts.set(contract, []);
            contracts.get(contract).push({fill, time, price});
        }
        if (!contracts.size) return [paragraph(null, "No timestamped execution prices recorded")];
        return [...contracts].map(([contract, events]) => markerPlot(run, contract, events));
    });
}

function markerPlot(run, contract, events) {
    events.sort((a, b) => a.time - b.time);
    const start = events[0].time, end = events.at(-1).time;
    const low = Math.min(...events.map(row => row.price));
    const high = Math.max(...events.map(row => row.price));
    const scale = (value, min, max) => min === max ? 50 : 100 * (value - min) / (max - min);
    const plot = element("div", null, "plot");
    for (const price of new Set([low, high])) {
        const tick = element("small", number(price));
        tick.style.top = 100 - scale(price, low, high) + "%";
        plot.append(tick);
    }
    for (const {fill, time, price} of events) {
        const sell = ["SLD", "SELL"].includes(fill.side);
        const buy = ["BOT", "BUY"].includes(fill.side);
        const marker = element("button", sell ? "▼" : buy ? "▲" : "●", sell ? "sell" : null);
        marker.type = "button";
        marker.style.left = scale(time, start, end) + "%";
        marker.style.top = 100 - scale(price, low, high) + "%";
        const detail = [dateTime(time), fill.side, fill.quantity + " @ " + fill.price,
            "Order " + fill.order_id, "Execution " + fill.exec_id].join(" · ");
        marker.setAttribute("aria-label", detail);
        marker.setAttribute("aria-describedby", "fill-details");
        for (const event of ["focus", "pointerenter", "click"]) {
            marker.addEventListener(event, () => setText("fill-details", detail));
        }
        plot.append(marker);
    }
    const axis = element("div", null, "time-axis");
    for (const time of new Set([start, end])) axis.append(element("span", dateTime(time)));
    const section = element("div");
    section.append(paragraph(null, (events[0].fill.local_symbol ?? run.symbol) + " · " + contract), plot, axis);
    return section;
}

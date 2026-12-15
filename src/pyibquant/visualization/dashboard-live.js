const tabs = [...document.querySelectorAll('[role="tab"]')];
const widgetNames = ["metrics", "performance", "activity"];
const widgetKey = "pyibquant.paper.overview";
const widgetInputs = [...document.querySelectorAll('.settings input[type="checkbox"]')];
let activeTab = "overview";
let current = dashboardData;
let selectedRun = null;
let stale = false;
let refreshing = false;
let refreshTimer;

function loadPreferences() {
    try {
        const saved = JSON.parse(localStorage.getItem(widgetKey));
        const widgets = Array.isArray(saved) ? saved : saved?.hidden;
        const options = [...byId("chart-metric").options];
        return {
            hidden: new Set((widgets ?? []).filter(name => widgetNames.includes(name))),
            metric: options.some(option => option.value === saved?.metric) ? saved.metric : "value"
        };
    } catch {
        // Private browsing or restricted storage can leave preferences session-only.
        return {hidden: new Set(), metric: "value"};
    }
}

const preferences = loadPreferences();
const hidden = preferences.hidden;
byId("chart-metric").value = preferences.metric;

function applyWidgets() {
    for (const name of widgetNames) byId("overview-" + name).hidden = hidden.has(name);
    for (const input of widgetInputs) input.checked = !hidden.has(input.value);
    const sideBySide = !hidden.has("performance") && !hidden.has("activity");
    byId("overview-grid").classList.toggle("single", !sideBySide);
    byId("overview-grid").hidden = hidden.has("performance") && hidden.has("activity");
    byId("overview-empty").hidden = hidden.size !== widgetNames.length;
}

function savePreferences() {
    try {
        localStorage.setItem(widgetKey, JSON.stringify({hidden: [...hidden], metric: preferences.metric}));
    } catch {
        // The current page still respects the selected widgets.
    }
    applyWidgets();
}

function showTab(name, focus = "tab") {
    activeTab = name;
    for (const tab of tabs) {
        const id = tab.getAttribute("aria-controls");
        const selected = id === name;
        tab.setAttribute("aria-selected", String(selected));
        tab.tabIndex = selected ? 0 : -1;
        byId(id).hidden = !selected;
        if (selected) (focus === "tab" ? tab : byId(id)).focus();
    }
    renderLive();
}

function renderActivity(data) {
    setText("activity-context", data.operator ? "Local runners" : "Last recorded activity");
    const recorded = new Map(data.runs.map(run => [run.run_id, run]));
    const runners = data.operator?.runners ?? data.runs;
    const active = runners.filter(run => run.status !== "stopped");
    const rows = active.slice(0, 4).map(run => {
        const previous = recorded.get(run.run_id);
        return {id: run.run_id, symbol: run.symbol, strategy: strategyName(previous),
            state: run.status, target: previous?.last_signal?.target, mode: run.mode};
    });
    replaceWhenChanged(byId("activity"), [rows, active.length], () => {
        if (!rows.length) return [paragraph(null, "No active strategies")];
        const list = element("ul", null, "activity-list");
        for (const row of rows) {
            const item = element("li");
            const title = openButton((row.symbol ?? missing) + " · " + row.strategy, "strategies");
            title.dataset.run = row.id;
            item.append(title, element("span", label(row.state),
                "badge" + (row.state === "running" ? " ok" : " warning")));
            const target = row.target == null ? "" : " · Target " + row.target;
            item.append(paragraph(null, (row.mode ?? missing) + target));
            list.append(item);
        }
        const remaining = active.length - rows.length;
        return remaining ? [list, paragraph(null, "+" + remaining + " more in Strategies")] : [list];
    });
}

function renderLive() {
    const {snapshot, currency, period} = current;
    const connection = byId("connection");
    const healthy = !stale && snapshot.complete && !snapshot.execution_issues?.length;
    connection.className = "badge " + (healthy ? "ok" : "warning");
    setText("connection", stale ? "Observer unreachable" : healthy ? "Live observer" :
        snapshot.execution_issues?.length ? "Reconciliation needed" : label(snapshot.status));
    setText("account", snapshot.account);
    setText("account-context", currency ? currency + " account" : "Account currency pending");
    setText("last-refresh", "Snapshot " + dateTime(period?.generated_at));
    if (period?.generated_at) byId("last-refresh").dateTime = period.generated_at;
    renderAlerts(current, {live: true, stale});

    if (activeTab === "overview") {
        if (!hidden.has("metrics")) renderMetrics(current);
        if (!hidden.has("activity")) renderActivity(current);
        if (!hidden.has("performance")) {
            const points = preferences.metric === "daily" ? accountPnlPoints(current) : current.points;
            chart("account-chart", points, [preferences.metric], currency);
        }
    } else if (activeTab === "strategies") {
        renderStrategyList(current);
        selectedRun = renderRunDetails(current, selectedRun, id => {
            selectedRun = id;
            renderLive();
        });
    } else if (activeTab === "portfolio") {
        renderPortfolio(current);
    } else if (activeTab === "history") {
        renderHistory(current);
        renderRecords(current);
        renderComparison(current.comparison);
    }
}

async function refresh() {
    if (refreshing) return;
    refreshing = true;
    clearTimeout(refreshTimer);
    byId("refresh").setAttribute("aria-disabled", "true");
    const controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 10000);
    try {
        const response = await fetch("/data", {cache: "no-store", signal: controller.signal});
        if (!response.ok) throw new Error(String(response.status));
        current = await response.json();
        stale = false;
        renderLive();
    } catch {
        stale = true;
        renderLive();
    } finally {
        clearTimeout(deadline);
        byId("refresh").removeAttribute("aria-disabled");
        refreshing = false;
        refreshTimer = setTimeout(refresh, 3000);
    }
}

for (const [index, tab] of tabs.entries()) {
    tab.addEventListener("click", () => showTab(tab.getAttribute("aria-controls")));
    tab.addEventListener("keydown", event => {
        const next = {
            ArrowLeft: (index + tabs.length - 1) % tabs.length,
            ArrowRight: (index + 1) % tabs.length,
            Home: 0, End: tabs.length - 1
        }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        showTab(tabs[next].getAttribute("aria-controls"));
    });
}

document.addEventListener("click", event => {
    const button = event.target.closest("[data-tab]");
    if (!button) return;
    if (button.dataset.tab === "retry") {
        byId("refresh").focus();
        refresh();
        return;
    }
    if (button.dataset.run) selectedRun = button.dataset.run;
    showTab(button.dataset.tab, "panel");
});
for (const input of widgetInputs) {
    input.addEventListener("change", () => {
        if (input.checked) hidden.delete(input.value);
        else hidden.add(input.value);
        savePreferences();
    });
}
byId("reset-widgets").addEventListener("click", () => {
    hidden.clear();
    savePreferences();
});
byId("refresh").addEventListener("click", refresh);
byId("chart-metric").addEventListener("change", event => {
    preferences.metric = event.target.value;
    savePreferences();
    renderLive();
});

applyWidgets();
renderLive();
refreshTimer = setTimeout(refresh, 3000);

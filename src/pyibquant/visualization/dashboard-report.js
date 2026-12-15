const report = dashboardData;
const {snapshot, period, currency} = report;
let reportRun = null;
let fullReportReady = false;

byId("account").textContent = snapshot.account;
byId("report-period").textContent = "Observed " + dateTime(period?.start) + " to " +
    dateTime(period?.end) + " · Browser local time";
byId("report-footer").textContent = "Exported " + dateTime(period?.generated_at) + " · Saved journal snapshot";

byId("session-summary").append(facts([
    ["Recorded status", label(report.recorded_status ?? snapshot.status)],
    ["Currency", currency ?? missing], ["Journal runs", number(report.runs.length)]
]));

byId("trade-summary").append(facts([
    ["Recorded orders", number(snapshot.orders.length)],
    ["Recorded executions", number(snapshot.executions.length)],
    ["Working or unresolved orders", number(report.working_orders)],
    ["Run reconciliations", report.runs.length ?
        report.runs.filter(run => run.complete).length + " of " + report.runs.length : missing]
]));
const tradeTable = slot("summary-trades");
byId("trade-summary").append(tradeTable);
table("summary-trades", report.runs.map(run => ({
    ...run, attribution: run.complete ? "Reconciled" : "Incomplete"
})), columns("symbol", "strategy_name", "order_count", "execution_count", "net_pnl",
    "commissions", "attribution"), "Recorded strategy trade summary");

renderAlerts(report);
renderMetrics(report);
chart("account-chart", report.points, ["value"], currency);
renderComparison(report.comparison);

function showRun(id) {
    reportRun = renderRunDetails(report, id, showRun);
}

function showFullReport() {
    if (fullReportReady) return;
    fullReportReady = true;
    renderStrategyList(report);
    showRun(reportRun);
    renderPortfolio(report);
    renderHistory(report);
    renderRecords(report);
}

byId("full-report").addEventListener("toggle", event => {
    if (event.currentTarget.open) showFullReport();
});
window.addEventListener("beforeprint", () => {
    if (byId("full-report").open) showFullReport();
    for (const view of chartViews.values()) paintChart(view);
});

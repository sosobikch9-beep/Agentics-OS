import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, formatNumber, timeAgo } from "../utils.js";
import {
  badge,
  emptyState,
  icon,
  mountError,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

function metricTile(label, value, tone, iconName) {
  return `<div class="monitor-tile tone-${tone}">
    <span class="monitor-tile-icon">${icon(iconName)}</span>
    <span class="monitor-tile-value">${formatNumber(value)}</span>
    <span class="monitor-tile-label">${escapeHtml(label)}</span>
  </div>`;
}

export async function renderMonitoring(view, _params, ctx) {
  async function load() {
    try {
      const [delivery, alerts, health, qa] = await Promise.all([
        api.deliveryMonitoring().catch(() => null),
        api.executionAlerts().catch(() => ({ alerts: [] })),
        api.monitoringHealth().catch(() => ({ health_checks: [] })),
        api.qaChecks().catch(() => ({ checks: [] })),
      ]);
      if (!ctx.isActive()) return;

      const summary = delivery || {};
      const alertRows = Array.isArray(alerts?.alerts) ? alerts.alerts : [];
      const openAlerts = alertRows.filter((alert) => (alert.status || "open") === "open");
      const healthRows = Array.isArray(health?.health_checks) ? health.health_checks : [];
      const qaRows = Array.isArray(qa?.checks) ? qa.checks : [];
      const latest = healthRows[0] || null;
      const canExecute = can("task.execute");
      const canWrite = can("project.write");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Operations assurance",
          title: "Monitoring & QA",
          sub: "Open alerts, delivery risk, health checks and QA configuration — all read from stored records.",
          actions: `${canExecute ? `<button class="btn btn-primary btn-sm" type="button" id="run-health">${icon("monitor")}Run health check</button>` : ""}
            <button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}

        <div class="monitor-tiles">
          ${metricTile("Open alerts", summary.open_alert_count || openAlerts.length, "rose", "alert")}
          ${metricTile("Overdue orders", (summary.overdue_orders || []).length, "amber", "clock")}
          ${metricTile("Blocked orders", (summary.blocked_orders || []).length, "amber", "package")}
          ${metricTile("Failed tasks", (summary.failed_tasks || []).length, "rose", "tasks")}
          ${metricTile("QA checks", qaRows.filter((item) => item.active).length, "violet", "shield")}
        </div>

        <div class="cc-split">
          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">Open alerts</div><div class="panel-sub">Resolution changes the alert record; it never rewrites delivery state.</div></div>${badge(
              "open",
              `${formatNumber(openAlerts.length)} open`,
            )}</div>
            <div class="panel-body">
              ${
                openAlerts.length
                  ? `<div class="monitor-list">${openAlerts
                      .map(
                        (alert) => `<div class="monitor-row">
                          <span class="monitor-row-tone tone-${escapeHtml(alert.severity || "warning")}"></span>
                          <div class="monitor-row-main">
                            <div class="monitor-row-title">${escapeHtml(alert.title || "Alert")}</div>
                            <div class="monitor-row-sub">${escapeHtml(alert.message || "")}</div>
                            <div class="monitor-row-meta"><span>${escapeHtml(
                              alert.severity || "warning",
                            )}</span><span>${escapeHtml(timeAgo(alert.created_at))}</span></div>
                          </div>
                          ${
                            canExecute
                              ? `<button class="btn btn-ghost btn-xs" type="button" data-resolve-alert="${escapeHtml(
                                  alert.id,
                                )}">Resolve</button>`
                              : ""
                          }
                        </div>`,
                      )
                      .join("")}</div>`
                  : `<div class="callout callout-success">${icon("check")}<div>No open alerts. Monitoring is clear.</div></div>`
              }
            </div>
          </section>

          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">System health</div><div class="panel-sub">Real SQLite integrity and execution counts.</div></div>${
              latest ? badge(latest.status === "healthy" ? "completed" : "failed", latest.status || "unknown") : ""
            }</div>
            <div class="panel-body">
              ${
                latest
                  ? `<div class="health-summary">
                      <div class="health-headline">${icon(latest.status === "healthy" ? "check" : "alert")}<span>${escapeHtml(
                        latest.status || "unknown",
                      )}</span><span class="muted">${escapeHtml(latest.check_type || "health")} · ${escapeHtml(
                        timeAgo(latest.checked_at),
                      )}</span></div>
                      <div class="health-details">${Object.entries(latest.details || {})
                        .map(
                          ([key, value]) => `<div class="health-detail"><span>${escapeHtml(
                            key.replaceAll("_", " "),
                          )}</span><strong>${escapeHtml(
                            typeof value === "object" ? JSON.stringify(value) : String(value),
                          )}</strong></div>`,
                        )
                        .join("")}</div>
                    </div>`
                  : emptyState({
                      iconName: "monitor",
                      title: "No health checks yet",
                      text: "Run a health check to store a real integrity result.",
                    })
              }
              ${
                healthRows.length > 1
                  ? `<div class="health-history">${healthRows
                      .slice(1, 6)
                      .map(
                        (row) => `<div class="health-history-row"><span>${escapeHtml(
                          row.check_type || "check",
                        )}</span><span class="monitor-pill tone-${row.status === "healthy" ? "green" : "rose"}">${escapeHtml(
                          row.status || "unknown",
                        )}</span><span class="muted">${escapeHtml(timeAgo(row.checked_at))}</span></div>`,
                      )
                      .join("")}</div>`
                  : ""
              }
            </div>
          </section>
        </div>

        <section class="panel cc-panel">
          <div class="panel-head"><div><div class="panel-title">QA checks</div><div class="panel-sub">Checks used when QA runs against a service order. ${canWrite ? "" : "Read-only for your role."}</div></div><a class="link-more" href="#/delivery">Run QA in delivery ${icon("arrowRight")}</a></div>
          <div class="panel-body">
            ${
              qaRows.length
                ? `<div class="monitor-list">${qaRows
                    .map(
                      (check) => `<div class="monitor-row">
                        <span class="monitor-row-tone tone-${check.active ? "violet" : "muted"}"></span>
                        <div class="monitor-row-main">
                          <div class="monitor-row-title">${escapeHtml(check.name || "QA check")}</div>
                          <div class="monitor-row-sub">${escapeHtml(check.check_type || "manual")}${
                            check.required ? " · required" : ""
                          }</div>
                        </div>
                        <span class="monitor-pill tone-${check.active ? "green" : "muted"}">${
                          check.active ? "active" : "inactive"
                        }</span>
                      </div>`,
                    )
                    .join("")}</div>`
                : emptyState({
                    iconName: "shield",
                    title: "No QA checks configured",
                    text: "QA checks are defined in the delivery layer. None are stored for this workspace yet.",
                    action: `<a class="btn btn-secondary btn-sm" href="#/delivery">Open Service Delivery</a>`,
                  })
            }
          </div>
        </section>`;

      view.querySelector("[data-refresh]")?.addEventListener("click", load);
      view.querySelector("#run-health")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        setButtonLoading(button, true);
        try {
          const result = await api.runHealthCheck();
          toast(`Health check recorded: ${result?.status || "ok"}.`, result?.status === "healthy" ? "success" : "error");
          await load();
        } catch (error) {
          toast(error.message, "error", 6500);
          setButtonLoading(button, false);
        }
      });
      view.querySelectorAll("[data-resolve-alert]").forEach((button) => {
        button.addEventListener("click", async () => {
          const alertId = button.dataset.resolveAlert;
          if (!alertId) return;
          setButtonLoading(button, true);
          try {
            await api.resolveAlert(alertId);
            toast("Alert resolved.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error", 6500);
            setButtonLoading(button, false);
          }
        });
      });
      ctx.onRefresh(load);
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }
  await load();
}

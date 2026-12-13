import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, timeAgo } from "../utils.js";
import { badge, emptyState, icon, mountError, openModal, pageHead, toast } from "../components/ui.js";

function labelize(value) {
  return String(value || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function stat(label, value) {
  return `<div class="stat-card"><div class="stat-label">${escapeHtml(label)}</div><div class="stat-value">${escapeHtml(String(value ?? 0))}</div></div>`;
}

function runRow(run) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(run.name || run.id)}</span>
      <span class="list-sub">${escapeHtml(labelize(run.workflow_type))} · ${escapeHtml(labelize(run.autonomy_level))} · ${escapeHtml(timeAgo(run.created_at))}${run.error ? ` · ${escapeHtml(run.error)}` : ""}</span>
    </span>
    ${badge(run.status)}
  </div>`;
}

function toolRow(execution) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(execution.tool_name)}</span>
      <span class="list-sub">${escapeHtml(labelize(execution.status))} · ${escapeHtml(timeAgo(execution.started_at))}${execution.error ? ` · ${escapeHtml(execution.error)}` : ""}</span>
    </span>
    ${badge(execution.status)}
  </div>`;
}

function alertRow(alert) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(alert.title)}</span>
      <span class="list-sub">${escapeHtml(alert.message)} · ${escapeHtml(timeAgo(alert.created_at))}</span>
    </span>
    ${badge(alert.status === "open" ? "failed" : "completed")}
  </div>`;
}

function policyForm(policy) {
  const levels = ["read_only", "draft_recommend", "execute_reversible", "execute_approved_workflows"];
  return `<section class="panel">
    <div class="panel-head"><div><div class="panel-title">Autonomy policy</div><div class="panel-sub">Defaults for autonomous execution in this workspace.</div></div></div>
    <div class="panel-body">
      <div class="grid grid-2">
        <label>Autonomy level
          <select id="policy-level">
            ${levels.map((level) => `<option value="${level}" ${policy.level === level ? "selected" : ""}>${escapeHtml(labelize(level))}</option>`).join("")}
          </select>
        </label>
        <label>Max automatic retries
          <input id="policy-retries" type="number" min="0" max="5" value="${Number(policy.max_auto_retries ?? 1)}" />
        </label>
      </div>
      <div class="callout callout-info mt-12">${icon("shield")}<div><strong>High-impact actions require explicit owner approval.</strong><div class="muted">Financial transfers, contractual commitments, account ownership changes, and destructive operations are never auto-approved.</div></div></div>
      ${can("settings.write") ? `<div class="form-actions mt-12"><button class="btn btn-primary btn-sm" type="button" id="save-policy">Save policy</button></div>` : ""}
    </div>
  </section>`;
}

async function openToolModal(tool) {
  const required = (tool.input_schema?.required || []).join(", ") || "none";
  const panel = openModal({
    title: tool.name,
    subtitle: tool.description,
    body: `<div class="kv">
      <div><span>Category</span><strong>${escapeHtml(labelize(tool.category))}</strong></div>
      <div><span>Risk</span><strong>${escapeHtml(labelize(tool.risk_level))}</strong></div>
      <div><span>Reversible</span><strong>${tool.reversible ? "Yes" : "No"}</strong></div>
      <div><span>Required fields</span><strong>${escapeHtml(required)}</strong></div>
    </div>
    <label class="mt-12">Arguments (JSON)<textarea id="tool-args" rows="8" placeholder="{}"></textarea></label>
    <label class="mt-8 checkbox"><input type="checkbox" id="tool-approved" /> I explicitly approve this action</label>`,
    footer: can("task.execute")
      ? `<button class="btn btn-secondary" type="button" data-close>Close</button><button class="btn btn-primary" type="button" id="run-tool">Execute tool</button>`
      : `<button class="btn btn-secondary" type="button" data-close>Close</button>`,
  });
  panel.querySelector("#run-tool")?.addEventListener("click", async () => {
    let args;
    try {
      args = JSON.parse(panel.querySelector("#tool-args").value.trim() || "{}");
    } catch {
      toast("Arguments must be valid JSON.", "error");
      return;
    }
    try {
      const result = await api.executeTool({
        tool_name: tool.name,
        arguments: args,
        approved: panel.querySelector("#tool-approved").checked,
      });
      toast(`${tool.name} ${result.status}.`);
    } catch (error) {
      toast(error.message, "error");
    }
  });
}

export async function renderExecution(root) {
  root.innerHTML = `<div class="loading-state">Loading execution layer…</div>`;
  try {
    const [policyResult, runsResult, toolResult, execResult, alertResult, orderResult, ticketResult, healthResult, backupResult] = await Promise.allSettled([
      api.autonomyPolicy(),
      api.workflowRuns({ limit: 50 }),
      api.executionTools(),
      api.toolExecutions({ limit: 50 }),
      api.executionAlerts({ limit: 50 }),
      api.serviceOrders(),
      api.supportTickets({ limit: 50 }),
      api.monitoringHealth(),
      api.monitoringBackups(),
    ]);
    const get = (result, fallback) => (result.status === "fulfilled" ? result.value : fallback);
    const policy = get(policyResult, { level: "draft_recommend", max_auto_retries: 1 });
    const runs = get(runsResult, { runs: [] }).runs || [];
    const tools = get(toolResult, { tools: [] }).tools || [];
    const executions = get(execResult, { tool_executions: [] }).tool_executions || [];
    const alerts = get(alertResult, { alerts: [] }).alerts || [];
    const orders = get(orderResult, { service_orders: [] }).service_orders || [];
    const tickets = get(ticketResult, { support_tickets: [] }).support_tickets || [];
    const healthChecks = get(healthResult, { health_checks: [] }).health_checks || [];
    const backups = get(backupResult, { backups: [] }).backups || [];

    const failed = [policyResult, runsResult, toolResult, execResult, alertResult, orderResult, ticketResult, healthResult, backupResult]
      .filter((item) => item.status === "rejected")
      .map((item) => item.reason?.message || "Unknown error");

    root.innerHTML = `${pageHead({
      eyebrow: "Execution layer",
      title: "Autonomous Execution",
      sub: "Unified workflows, tool audit, autonomy policy, delivery and support records.",
      actions: `<button class="btn btn-secondary btn-sm" type="button" id="run-health-check">${icon("shield")}Run health check</button><button class="btn btn-secondary btn-sm" type="button" id="create-backup">${icon("file")}Create backup</button><button class="btn btn-secondary btn-sm" type="button" id="refresh-execution">${icon("refresh")}Refresh</button>`,
    })}
    ${failed.length ? `<div class="callout callout-warn mb-12">${icon("alert")}<div><strong>Some execution data could not be loaded.</strong><div class="muted">${escapeHtml(failed.join("; "))}</div></div></div>` : ""}
    <div class="grid grid-4 mb-16">
      ${stat("Active workflows", runs.filter((run) => ["running", "pending"].includes(run.status)).length)}
      ${stat("Completed", runs.filter((run) => run.status === "completed").length)}
      ${stat("Failed", runs.filter((run) => run.status === "failed").length)}
      ${stat("Open alerts", alerts.filter((alert) => alert.status === "open").length)}
    </div>
    <div class="grid grid-2">
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Workflow runs</div>${badge(`${runs.length} total`)}</div>
        <div class="panel-body">${runs.length ? `<div class="list">${runs.map(runRow).join("")}</div>` : emptyState({iconName:"activity", title:"No workflow runs yet", text:"Objective delegation and tool workflows will appear here when executed."})}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Tool executions</div>${badge(`${executions.length} audited`)}</div>
        <div class="panel-body">${executions.length ? `<div class="list">${executions.map(toolRow).join("")}</div>` : emptyState({iconName:"file", title:"No tool executions recorded", text:"Tool calls are audited here with status, input/output, and errors."})}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Alerts &amp; failures</div>${badge(`${alerts.filter((a) => a.status === "open").length} open`)}</div>
        <div class="panel-body">${alerts.length ? `<div class="list">${alerts.map(alertRow).join("")}</div>` : emptyState({iconName:"check", title:"No alerts", text:"Failures and escalations will appear here when they happen."})}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Tool registry</div>${badge(`${tools.length} tools`)}</div>
        <div class="panel-body">${tools.length ? `<div class="list">${tools.map((tool) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(tool.name)}</span><span class="list-sub">${escapeHtml(labelize(tool.category))} · ${escapeHtml(labelize(tool.risk_level))}</span></span><button class="btn btn-secondary btn-sm" type="button" data-tool="${escapeHtml(tool.name)}">Inspect</button></div>`).join("")}</div>` : emptyState({iconName:"settings", title:"No tools registered", text:"The execution registry has no available tools."})}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Service delivery</div>${badge(`${orders.length} orders`)}</div>
        <div class="panel-body">${orders.length ? `<div class="list">${orders.map((order) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(order.title)}</span><span class="list-sub">${escapeHtml(order.customer_name)} · ${escapeHtml(timeAgo(order.created_at))}</span></span><span class="flex gap-8 items-center">${badge(order.status)}${can("task.execute") && !order.workflow_run_id && !["delivered","cancelled","blocked"].includes(order.status) ? `<button class="btn btn-secondary btn-sm" type="button" data-start-order="${escapeHtml(order.id)}">Start workflow</button>` : ""}</span></div>`).join("")}</div>` : emptyState({iconName:"inbox", title:"No service orders yet", text:"Service delivery orders are stored here. No delivery is marked complete without real evidence."})}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Support tickets</div>${badge(`${tickets.length} tickets`)}</div>
        <div class="panel-body">${tickets.length ? `<div class="list">${tickets.map((ticket) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(ticket.subject)}</span><span class="list-sub">${escapeHtml(ticket.requester || "No requester")} · ${escapeHtml(timeAgo(ticket.created_at))}</span></span><span class="flex gap-8 items-center">${badge(ticket.status)}${can("task.write") && !["resolved","closed"].includes(ticket.status) ? `<button class="btn btn-secondary btn-sm" type="button" data-draft-ticket="${escapeHtml(ticket.id)}">Draft answer</button>` : ""}</span></div>`).join("")}</div>` : emptyState({iconName:"inbox", title:"No support tickets yet", text:"Support tickets and escalations are tracked here."})}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Health &amp; monitoring</div>${badge(`${healthChecks.length} checks`)}</div>
        <div class="panel-body">${healthChecks.length ? `<div class="list">${healthChecks.map((check) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(labelize(check.check_type))}</span><span class="list-sub">${escapeHtml(labelize(check.status))} · ${escapeHtml(timeAgo(check.checked_at))}</span></span>${badge(check.status === "healthy" ? "completed" : "failed")}</div>`).join("")}</div>` : emptyState({iconName:"shield", title:"No health checks yet", text:"Run a real health check to record database integrity and execution signals."})}</div>
      </section>
      <section class="panel">
        <div class="panel-head"><div class="panel-title">Backups</div>${badge(`${backups.length} records`)}</div>
        <div class="panel-body">${backups.length ? `<div class="list">${backups.map((backup) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(backup.status)}</span><span class="list-sub">${escapeHtml(String(backup.size_bytes || 0))} bytes · ${escapeHtml(timeAgo(backup.created_at))}${backup.error ? ` · ${escapeHtml(backup.error)}` : ""}</span></span>${badge(backup.status === "completed" ? "completed" : "failed")}</div>`).join("")}</div>` : emptyState({iconName:"file", title:"No backups yet", text:"Create a real SQLite backup. Backups are recorded with status and size."})}</div>
      </section>
    </div>
    <div class="mt-16">${policyForm(policy)}</div>`;

    root.querySelector("#refresh-execution")?.addEventListener("click", () => renderExecution(root));
    root.querySelector("#run-health-check")?.addEventListener("click", async (event) => {
      event.currentTarget.disabled = true;
      try { await api.runHealthCheck(); toast("Health check recorded."); renderExecution(root); }
      catch (error) { toast(error.message, "error"); event.currentTarget.disabled = false; }
    });
    root.querySelector("#create-backup")?.addEventListener("click", async (event) => {
      event.currentTarget.disabled = true;
      try { await api.createBackup(); toast("Backup created."); renderExecution(root); }
      catch (error) { toast(error.message, "error"); event.currentTarget.disabled = false; }
    });
    root.querySelectorAll("[data-start-order]").forEach((button) => {
      button.addEventListener("click", async () => {
        button.disabled = true;
        try { await api.startServiceOrder(button.dataset.startOrder); toast("Service delivery workflow started."); renderExecution(root); }
        catch (error) { toast(error.message, "error"); button.disabled = false; }
      });
    });
    root.querySelectorAll("[data-draft-ticket]").forEach((button) => {
      button.addEventListener("click", async () => {
        button.disabled = true;
        try { await api.draftSupportTicket(button.dataset.draftTicket); toast("Support draft generated (not sent)."); renderExecution(root); }
        catch (error) { toast(error.message, "error"); button.disabled = false; }
      });
    });
    root.querySelectorAll("[data-tool]").forEach((button) => {
      button.addEventListener("click", () => {
        const tool = tools.find((item) => item.name === button.dataset.tool);
        if (tool) openToolModal(tool);
      });
    });
    root.querySelector("#save-policy")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await api.updateAutonomyPolicy({
          level: root.querySelector("#policy-level").value,
          max_auto_retries: Number(root.querySelector("#policy-retries").value || 0),
        });
        toast("Autonomy policy saved.");
        renderExecution(root);
      } catch (error) {
        toast(error.message, "error");
        button.disabled = false;
      }
    });
  } catch (error) {
    root.innerHTML = mountError(error, () => renderExecution(root));
  }
}

import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, timeAgo } from "../utils.js";
import { badge, emptyState, icon, mountError, openModal, pageHead, toast } from "../components/ui.js";

function labelize(value) {
  return String(value || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function prettyJson(value) {
  return JSON.stringify(value ?? {}, null, 2);
}

function parseJsonField(text, fallback = {}) {
  const raw = String(text || "").trim();
  if (!raw) return fallback;
  return JSON.parse(raw);
}

function stat(label, value) {
  return `<div class="stat-card"><div class="stat-label">${escapeHtml(label)}</div><div class="stat-value">${escapeHtml(String(value ?? 0))}</div></div>`;
}

function stepRow(step) {
  const error = step.error ? `<div class="list-sub" style="color:var(--rose)">${escapeHtml(step.error)}</div>` : "";
  const output = step.output && Object.keys(step.output).length
    ? `<details class="mt-8"><summary class="muted" style="cursor:pointer;font-size:0.74rem">Step output</summary><pre class="json-pre mt-8">${escapeHtml(prettyJson(step.output))}</pre></details>`
    : "";
  return `<div class="list-row" style="align-items:flex-start;flex-direction:column;gap:6px">
    <div style="display:flex;justify-content:space-between;gap:12px;width:100%;align-items:flex-start">
      <span class="list-main">
        <span class="list-title">${escapeHtml(step.position || "")}. ${escapeHtml(step.name || step.tool_name || "Step")}</span>
        <span class="list-sub">${escapeHtml(step.tool_name || "tool")} · attempts ${Number(step.attempts || 0)}/${Number(step.max_attempts || 1)}${step.completed_at ? ` · ${escapeHtml(timeAgo(step.completed_at))}` : ""}</span>
      </span>
      ${badge(step.status)}
    </div>
    ${error}
    ${output}
  </div>`;
}

function runRow(run) {
  const tpl = run.template_id ? `${run.template_id} v${run.template_version || "1"}` : run.workflow_type;
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(run.name || run.id)}</span>
      <span class="list-sub">${escapeHtml(tpl)} · ${escapeHtml(labelize(run.status))} · ${escapeHtml(timeAgo(run.created_at))}${run.idempotency_key ? ` · key: ${escapeHtml(run.idempotency_key)}` : ""}</span>
    </span>
    <span class="flex gap-8 items-center">
      ${badge(run.status)}
      <button class="btn btn-secondary btn-sm" type="button" data-open-run="${escapeHtml(run.id)}">Open</button>
    </span>
  </div>`;
}

function alertRow(alert) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(alert.title || "Alert")}</span>
      <span class="list-sub">${escapeHtml(alert.message || "")} · ${escapeHtml(timeAgo(alert.created_at))}</span>
    </span>
    ${badge(alert.status === "open" ? "failed" : "completed")}
  </div>`;
}

function templateCard(template) {
  const safety = (template.safety_notes || []).map((note) => `<li>${escapeHtml(note)}</li>`).join("");
  const steps = (template.steps || [])
    .map((step) => `<li><strong>${escapeHtml(step.name)}</strong> <span class="muted">(${escapeHtml(step.tool_name)})</span></li>`)
    .join("");
  const canExecute = can("task.execute");
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">${escapeHtml(template.name)}</div>
        <div class="panel-sub">v${escapeHtml(template.version)} · ${escapeHtml(labelize(template.category))} · requires ${escapeHtml(labelize(template.autonomy_requirement))} autonomy</div>
      </div>
      ${badge("active")}
    </div>
    <div class="panel-body">
      <p style="font-size:0.84rem;color:var(--text-soft);line-height:1.6">${escapeHtml(template.description)}</p>
      <div class="grid grid-2 mt-12">
        <div>
          <div class="list-title mb-8">Steps</div>
          <ol style="padding-left:18px;font-size:0.78rem;color:var(--text-soft);line-height:1.7">${steps}</ol>
        </div>
        <div>
          <div class="list-title mb-8">Safety</div>
          <ul style="padding-left:18px;font-size:0.78rem;color:var(--text-soft);line-height:1.7">${safety}</ul>
        </div>
      </div>
      <div class="callout callout-info mt-12">${icon("shield")}<div><strong>No external sending.</strong> This template executes locally inside your workspace. It does not send emails, SMS, post to social media, make payments, or change external accounts.</div></div>
      <div class="form-actions mt-12">
        <button class="btn btn-secondary btn-sm" type="button" data-configure-template="${escapeHtml(template.template_id)}">${icon("settings")}Configure &amp; preview</button>
        ${canExecute ? `<button class="btn btn-primary btn-sm" type="button" data-run-template="${escapeHtml(template.template_id)}">${icon("play")}Create run</button>` : ""}
      </div>
    </div>
  </section>`;
}

async function openConfigureModal(template, onCreated) {
  const panel = openModal({
    title: `Configure: ${template.name}`,
    subtitle: `v${template.version} · ${template.description}`,
    size: "modal-lg",
    body: `
      <div class="callout callout-info mb-12">${icon("shield")}<div><strong>Simulation / local execution only.</strong> Creating and executing this run uses the existing workspace execution layer. It never sends external messages.</div></div>
      <div class="grid grid-2">
        <label>Input (JSON)
          <textarea id="auto-input" rows="12" style="font-family:var(--font-mono);font-size:0.76rem">${escapeHtml(prettyJson(exampleInput(template.template_id)))}</textarea>
        </label>
        <label>Configuration (JSON)
          <textarea id="auto-config" rows="12" style="font-family:var(--font-mono);font-size:0.76rem">{}</textarea>
        </label>
      </div>
      <label class="mt-12">Idempotency key (optional, prevents duplicate runs)
        <input id="auto-idempotency" type="text" placeholder="e.g. lead-capture-acme-2026-04" maxlength="200" />
      </label>
      <div id="auto-validate-result" class="mt-12"></div>
    `,
    footer: `
      <button class="btn btn-ghost" type="button" data-close>Close</button>
      <button class="btn btn-secondary" type="button" id="auto-validate">${icon("check")}Validate</button>
      ${can("task.execute") ? `<button class="btn btn-primary" type="button" id="auto-create">${icon("plus")}Create run</button>` : ""}
    `,
  });

  panel.modal.querySelector("#auto-validate")?.addEventListener("click", async () => {
    const out = panel.modal.querySelector("#auto-validate-result");
    try {
      const input = parseJsonField(panel.modal.querySelector("#auto-input").value, {});
      const config = parseJsonField(panel.modal.querySelector("#auto-config").value, {});
      const result = await api.validateAutomationTemplate(template.template_id, { input, config });
      if (result.valid) {
        const keys = Object.keys(result.input || {});
        out.innerHTML = `<div class="callout callout-success">${icon("check")}<div><strong>Configuration is valid.</strong><div class="muted">Template v${escapeHtml(result.template_version || template.version)} · input keys: ${escapeHtml(keys.join(", ") || "none")}</div></div></div>`;
      } else {
        const errors = (result.errors || []).map((err) => `<li>${escapeHtml((err.section ? err.section + ": " : "") + (err.loc || []).join(".") + " " + (err.msg || "invalid"))}</li>`).join("");
        out.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div><strong>Validation failed.</strong><ul style="margin:6px 0 0 18px">${errors || "<li>Invalid payload.</li>"}</ul></div></div>`;
      }
    } catch (error) {
      out.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div><strong>Invalid JSON.</strong><div>${escapeHtml(error.message)}</div></div></div>`;
    }
  });

  panel.modal.querySelector("#auto-create")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const input = parseJsonField(panel.modal.querySelector("#auto-input").value, {});
      const config = parseJsonField(panel.modal.querySelector("#auto-config").value, {});
      const idempotency_key = panel.modal.querySelector("#auto-idempotency").value.trim() || undefined;
      const run = await api.createAutomationRun(template.template_id, { input, config, idempotency_key });
      toast(run.duplicate_prevented ? "Existing run returned (duplicate prevented)." : "Automation run created.", "success");
      panel.close();
      onCreated?.(run);
    } catch (error) {
      const detail = error?.data?.detail;
      const msg = typeof detail === "object" ? (detail.message || JSON.stringify(detail)) : (detail || error.message);
      toast(msg, "error", 7000);
      button.disabled = false;
    }
  });
}

function exampleInput(templateId) {
  switch (templateId) {
    case "lead_capture":
      return { name: "Acme Dental", domain: "acme.example", country: "US", industry: "dental", contact_name: "Sam", contact_email: "sam@acme.example", source_type: "api" };
    case "lead_classification":
      return { lead_id: "<lead_id>" };
    case "crm_management":
      return { lead_id: "<lead_id>", stage: "qualified", activity_message: "Moved to qualified by automation." };
    case "customer_response_preparation":
      return { lead_id: "<lead_id>", customer_question: "Do you offer emergency appointments?", channel: "email" };
    case "follow_up_preparation":
      return { lead_id: "<lead_id>", consent_confirmed: false, message_intent: "Friendly follow-up" };
    default:
      return {};
  }
}

async function openRunModal(runId, refresh) {
  const panel = openModal({
    title: "Automation run",
    subtitle: "Loading run details…",
    size: "modal-lg",
    body: `<div class="loading-state">Loading run…</div>`,
    footer: `<button class="btn btn-secondary" type="button" data-close>Close</button>`,
  });

  async function load() {
    try {
      const [run, eventsRes, alertsRes] = await Promise.all([
        api.automationRun(runId),
        api.automationRunEvents(runId).catch(() => ({ events: [] })),
        api.automationRunAlerts(runId).catch(() => ({ alerts: [] })),
      ]);
      const events = eventsRes.events || [];
      const alerts = alertsRes.alerts || [];
      const steps = run.steps || [];
      const terminal = ["completed", "failed", "cancelled", "blocked"].includes(run.status);
      const canExecute = can("task.execute");

      panel.modal.querySelector(".modal-sub").textContent = `${run.template_id || run.workflow_type} · ${run.status} · ${run.id}`;
      panel.bodyEl.innerHTML = `
        <div class="grid grid-3 mb-12">
          ${stat("Status", labelize(run.status))}
          ${stat("Steps", `${steps.filter((s) => s.status === "completed").length}/${steps.length}`)}
          ${stat("Alerts", alerts.filter((a) => a.status === "open").length)}
        </div>
        <div class="callout ${run.status === "failed" || run.status === "blocked" ? "callout-danger" : run.status === "completed" ? "callout-success" : "callout-info"} mb-12">
          ${icon(run.status === "completed" ? "check" : run.status === "failed" || run.status === "blocked" ? "alert" : "clock")}
          <div>
            <strong>${escapeHtml(labelize(run.status))}</strong>
            <div class="muted">${escapeHtml(run.error || "Local execution only. No external messages were sent by this workflow.")}</div>
          </div>
        </div>
        <dl class="mb-12">
          <div class="kv"><dt>Template</dt><dd>${escapeHtml(run.template_id || "—")} v${escapeHtml(run.template_version || "—")}</dd></div>
          <div class="kv"><dt>Autonomy</dt><dd>${escapeHtml(labelize(run.autonomy_level || "—"))}</dd></div>
          <div class="kv"><dt>Idempotency</dt><dd>${escapeHtml(run.idempotency_key || "—")}</dd></div>
          <div class="kv"><dt>External sent</dt><dd>No (local only)</dd></div>
        </dl>
        <section class="panel mb-12">
          <div class="panel-head"><div class="panel-title">Step results</div>${badge(`${steps.length} steps`)}</div>
          <div class="panel-body">${steps.length ? `<div class="list">${steps.map(stepRow).join("")}</div>` : emptyState({ iconName: "activity", title: "No steps", text: "This run has no recorded steps." })}</div>
        </section>
        <section class="panel mb-12">
          <div class="panel-head"><div class="panel-title">Alerts / escalations</div>${badge(`${alerts.length}`)}</div>
          <div class="panel-body">${alerts.length ? `<div class="list">${alerts.map(alertRow).join("")}</div>` : `<div class="muted" style="font-size:0.8rem">No alerts for this run.</div>`}</div>
        </section>
        <section class="panel">
          <div class="panel-head"><div class="panel-title">Events</div>${badge(`${events.length}`)}</div>
          <div class="panel-body">${events.length ? `<div class="list">${events.slice(0, 30).map((e) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(e.event_type)}</span><span class="list-sub">${escapeHtml(e.message || "")}</span></span><span class="muted" style="font-size:0.72rem">${escapeHtml(timeAgo(e.created_at))}</span></div>`).join("")}</div>` : `<div class="muted" style="font-size:0.8rem">No events recorded.</div>`}</div>
        </section>
      `;

      panel.footerEl.innerHTML = `
        <button class="btn btn-ghost" type="button" data-close>Close</button>
        ${canExecute && !terminal ? `<button class="btn btn-secondary" type="button" id="run-pause">${icon("clock")}Pause</button>` : ""}
        ${canExecute && !terminal ? `<button class="btn btn-danger" type="button" id="run-cancel">${icon("close")}Cancel</button>` : ""}
        ${canExecute && !terminal ? `<button class="btn btn-primary" type="button" id="run-execute">${icon("play")}${run.status === "paused" ? "Resume" : "Execute"}</button>` : ""}
        ${canExecute && terminal && run.status !== "cancelled" ? `<span class="muted" style="font-size:0.74rem">Terminal runs cannot be re-executed. Create a new run if needed.</span>` : ""}
      `;
      panel.footerEl.querySelectorAll("[data-close]").forEach((btn) => btn.addEventListener("click", panel.close));

      panel.footerEl.querySelector("#run-execute")?.addEventListener("click", async (e) => {
        e.currentTarget.disabled = true;
        try {
          await api.executeAutomationRun(run.id, {});
          toast("Automation run executed.", "success");
          await load();
          refresh?.();
        } catch (error) {
          toast(error?.data?.detail || error.message, "error", 7000);
          e.currentTarget.disabled = false;
        }
      });
      panel.footerEl.querySelector("#run-pause")?.addEventListener("click", async (e) => {
        e.currentTarget.disabled = true;
        try { await api.pauseAutomationRun(run.id); toast("Run paused."); await load(); refresh?.(); }
        catch (error) { toast(error.message, "error"); e.currentTarget.disabled = false; }
      });
      panel.footerEl.querySelector("#run-cancel")?.addEventListener("click", async (e) => {
        e.currentTarget.disabled = true;
        try { await api.cancelAutomationRun(run.id); toast("Run cancelled.", "success"); await load(); refresh?.(); }
        catch (error) { toast(error.message, "error"); e.currentTarget.disabled = false; }
      });
    } catch (error) {
      panel.bodyEl.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div>${escapeHtml(error.message)}</div></div>`;
    }
  }

  await load();
}

export async function renderAutomation(root) {
  root.innerHTML = `<div class="loading-state">Loading automation templates…</div>`;
  try {
    const [templatesRes, runsRes] = await Promise.all([
      api.automationTemplates(),
      api.automationRuns({ limit: 100 }),
    ]);
    const templates = templatesRes.templates || [];
    const runs = runsRes.runs || [];
    const openCount = runs.filter((r) => ["pending", "running", "paused"].includes(r.status)).length;
    const failedCount = runs.filter((r) => ["failed", "blocked"].includes(r.status)).length;
    const completedCount = runs.filter((r) => r.status === "completed").length;

    root.innerHTML = `${pageHead({
      eyebrow: "AI LeadFlow",
      title: "Automation Templates",
      sub: "Reusable, versioned workflow templates executed through the existing Agentics execution layer. Local workspace execution only — no external messages are sent.",
      actions: `<button class="btn btn-secondary btn-sm" type="button" id="refresh-automation">${icon("refresh")}Refresh</button>`,
    })}
    <div class="callout callout-info mb-16">${icon("shield")}<div><strong>Safe by default.</strong> These templates validate input, check permissions and autonomy policy, record every step, and create alerts on failures or escalations. Drafts and follow-ups are prepared locally; nothing is sent to customers.</div></div>
    <div class="grid grid-4 mb-16">
      ${stat("Templates", templates.length)}
      ${stat("Open runs", openCount)}
      ${stat("Completed", completedCount)}
      ${stat("Failed / blocked", failedCount)}
    </div>

    <section class="panel mb-16">
      <div class="panel-head"><div><div class="panel-title">Template library</div><div class="panel-sub">Select a template to configure input, validate it, and create an executable workflow run.</div></div>${badge(`${templates.length} available`)}</div>
      <div class="panel-body">${templates.length ? `<div class="grid" style="gap:16px">${templates.map(templateCard).join("")}</div>` : emptyState({ iconName: "cpu", title: "No templates registered", text: "Automation templates will appear here when registered." })}</div>
    </section>

    <section class="panel">
      <div class="panel-head"><div><div class="panel-title">Workflow run history</div><div class="panel-sub">Created automation runs, status, and step-level results.</div></div>${badge(`${runs.length} runs`)}</div>
      <div class="panel-body">${runs.length ? `<div class="list">${runs.map(runRow).join("")}</div>` : emptyState({ iconName: "activity", title: "No automation runs yet", text: "Configure a template and create a run to start a local automation workflow." })}</div>
    </section>`;

    const refresh = () => renderAutomation(root);
    root.querySelector("#refresh-automation")?.addEventListener("click", refresh);

    root.querySelectorAll("[data-configure-template],[data-run-template]").forEach((button) => {
      button.addEventListener("click", () => {
        const templateId = button.dataset.configureTemplate || button.dataset.runTemplate;
        const template = templates.find((item) => item.template_id === templateId);
        if (template) openConfigureModal(template, async (run) => { await refresh(); if (run?.id) openRunModal(run.id, refresh); });
      });
    });

    root.querySelectorAll("[data-open-run]").forEach((button) => {
      button.addEventListener("click", () => openRunModal(button.dataset.openRun, refresh));
    });
  } catch (error) {
    mountError(root, error, () => renderAutomation(root));
  }
}

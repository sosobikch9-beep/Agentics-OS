import { api } from "../api.js";
import { can, state } from "../store.js";
import { escapeHtml, formatNumber, timeAgo } from "../utils.js";
import {
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";
import { commandCoreMarkup, emblemMarkup } from "../components/emblem.js";
import { currentRange } from "../components/layout.js";
import { quickActionsFor } from "../routes.js";
import {
  activityFeedHtml,
  chartPanelsHtml,
  deliverySummaryHtml,
  departmentShortcutsHtml,
  metricGridHtml,
  notificationsHtml,
  windowLabel,
} from "../command-center.js";

function greeting() {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

function sectionHead(title, sub, action = "") {
  return `<div class="cc-section-head">
    <div>
      <h2 class="cc-section-title">${escapeHtml(title)}</h2>
      <p class="cc-section-sub">${escapeHtml(sub)}</p>
    </div>
    ${action}
  </div>`;
}

function quickActionButtons() {
  const actions = quickActionsFor(can);
  if (!actions.length) return "";
  return `<div class="cc-quick-actions" role="group" aria-label="Quick actions">${actions
    .map(
      (action) => `<button class="cc-quick-btn" type="button" data-quick-action="${escapeHtml(
        action.id,
      )}" title="${escapeHtml(action.description)}">
        <span class="cc-quick-icon">${icon(action.icon)}</span>
        <span>${escapeHtml(action.label)}</span>
      </button>`,
    )
    .join("")}</div>`;
}

function heroHtml(commandCenter, days) {
  const values = commandCenter?.metrics?.values || {};
  const clients = Number(values.total_clients) || 0;
  const projects = Number(values.active_projects) || 0;
  const workflows = Number(values.active_workflows) || 0;
  const workspace = state.session?.workspace_name || state.workspace?.name || "this workspace";
  return `<section class="cc-hero">
    <div class="cc-hero-copy">
      <span class="cc-hero-brand">${emblemMarkup({ className: "cc-hero-emblem" })}<span class="cc-hero-eyebrow">Agentics OS · Command Center</span></span>
      <h2>One workspace for <span class="grad">every real client.</span></h2>
      <p class="cc-hero-text">Lead generation, CRM, customer inbox, automation, onboarding, delivery and QA operate on the same records. Every number below is read from ${escapeHtml(
        workspace,
      )} — nothing is simulated.</p>
      <div class="cc-hero-meta">
        <span>${icon("users")}${formatNumber(clients)} clients</span>
        <span>${icon("layers")}${formatNumber(projects)} active projects</span>
        <span>${icon("workflow")}${formatNumber(workflows)} workflows running</span>
        <span>${icon("calendar")}${escapeHtml(windowLabel(days))}</span>
      </div>
      ${quickActionButtons()}
    </div>
    <div class="cc-hero-core">${commandCoreMarkup()}</div>
  </section>`;
}

function attentionHtml(commandCenter) {
  const items = commandCenter?.metrics?.values || {};
  const approvals = Number(items.pending_approvals) || 0;
  const inquiries = Number(items.pending_inquiries) || 0;
  const alerts = Number(items.open_alerts) || 0;
  const failed = Number(items.failed_tasks) || 0;
  const rows = [
    { label: "Pending approvals", value: approvals, href: "#/approvals", icon: "approvals", tone: "amber" },
    { label: "Inquiries awaiting reply", value: inquiries, href: "#/inquiries", icon: "inbox", tone: "blue" },
    { label: "Open alerts", value: alerts, href: "#/monitoring", icon: "alert", tone: "rose" },
    { label: "Failed tasks", value: failed, href: "#/tasks", icon: "alert", tone: "rose" },
  ];
  return `<div class="cc-attention">${rows
    .map(
      (row) => `<a class="cc-attention-row tone-${row.tone}" href="${row.href}">
        <span class="cc-attention-icon">${icon(row.icon)}</span>
        <span class="cc-attention-label">${escapeHtml(row.label)}</span>
        <span class="cc-attention-value">${formatNumber(row.value)}</span>
      </a>`,
    )
    .join("")}</div>`;
}

export async function renderOverview(view, _params, ctx) {
  let queryDays = currentRange();

  /* Abort the range listener when this view is left so stale views cannot
   * keep issuing requests after navigation. */
  const controller = new AbortController();
  window.addEventListener("hashchange", () => controller.abort(), { once: true, signal: controller.signal });

  function rangeHandler(event) {
    const days = Number(event.detail?.days);
    if (![7, 30, 90].includes(days)) return;
    queryDays = days;
    load();
  }

  function bindQuickActions() {
    view.querySelectorAll("[data-quick-action]").forEach((button) => {
      button.addEventListener("click", () => {
        const action = button.dataset.quickAction;
        if (action === "create-client") openCreateClient(load);
        else if (action === "create-project") openCreateProject(load);
        else if (action === "create-request") openCreateRequest(load);
        else if (action === "review-inquiries") window.location.hash = "#/inquiries";
        else if (action === "run-qa") openRunQa(load);
      });
    });
  }

  async function load() {
    try {
      const data = await api.overview(queryDays);
      if (!ctx.isActive()) return;
      const company = data.company || {};
      const commandCenter = data.command_center || {};
      const days = commandCenter.window_days || queryDays;
      const offline = state.llmStatus && !state.llmStatus.available;
      const notifications = commandCenter.notifications || { notifications: [] };

      view.innerHTML = `
        ${pageHead({
          eyebrow: `${greeting()} · ${company.name || "Agentics OS"}`,
          title: "Command Center",
          sub: "A unified operating view across clients, leads, inquiries, automation, onboarding, delivery and QA.",
          actions: `<a class="btn btn-secondary btn-sm" href="#/ceo">${icon("ceo")}CEO Command</a>`,
        })}

        ${offline
          ? `<div class="callout callout-warn mb-16">${icon("alert")}<div><strong>Local model is not available.</strong> Deterministic planning still works; model-dependent tasks fail honestly until Ollama is running. <a href="#/settings">Open settings</a>.</div></div>`
          : ""}

        ${heroHtml(commandCenter, days)}

        ${sectionHead("Live metrics", "Ten required operational figures, each derived from stored records.", `<span class="cc-window-chip">${icon("calendar")}${escapeHtml(windowLabel(days))}</span>`)}
        ${metricGridHtml(commandCenter)}

        ${sectionHead("Performance", "Daily activity built from real historical timestamps. Days without records show as zero, never estimated.")}
        ${chartPanelsHtml(commandCenter.trends, days)}

        <div class="cc-split">
          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">Service delivery</div><div class="panel-sub">Phase 7 delivery, QA and approval state — read-only here.</div></div><a class="link-more" href="#/delivery">Open delivery ${icon("arrowRight")}</a></div>
            <div class="panel-body">${deliverySummaryHtml(commandCenter.delivery)}</div>
          </section>
          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">Needs attention</div><div class="panel-sub">Records that are waiting on a human or on resolution.</div></div></div>
            <div class="panel-body">
              ${attentionHtml(commandCenter)}
              <div class="cc-notif-preview">${notificationsHtml(notifications)}</div>
            </div>
          </section>
        </div>

        ${sectionHead("Departments", "Every operating department, with its current real status.", `<a class="link-more" href="#/agents">Agent directory ${icon("arrowRight")}</a>`)}
        ${departmentShortcutsHtml(commandCenter, commandCenter.delivery)}

        <section class="panel cc-panel">
          <div class="panel-head"><div><div class="panel-title">Recent activity</div><div class="panel-sub">Append-only workspace events. Sensitive metadata is never sent to the browser.</div></div><a class="link-more" href="#/activity">All activity ${icon("arrowRight")}</a></div>
          <div class="panel-body">${activityFeedHtml(commandCenter.activity)}</div>
        </section>`;

      ctx.onRefresh(load);
      bindQuickActions();
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  window.addEventListener("agentics:range-changed", rangeHandler, { signal: controller.signal });
  await load();
}

/* ------------------------------------------------------------------ */
/* Quick action dialogs                                               */
/* ------------------------------------------------------------------ */

function field(label, name, { type = "text", required = false, placeholder = "", value = "", maxlength = "" } = {}) {
  return `<div class="field">
    <label for="qa-${name}">${escapeHtml(label)}</label>
    <input id="qa-${name}" name="${escapeHtml(name)}" type="${type}" ${required ? "required" : ""} ${
      placeholder ? `placeholder="${escapeHtml(placeholder)}"` : ""
    } ${maxlength ? `maxlength="${maxlength}"` : ""} value="${escapeHtml(value)}" />
  </div>`;
}

function textarea(label, name, placeholder = "", maxlength = "") {
  return `<div class="field">
    <label for="qa-${name}">${escapeHtml(label)}</label>
    <textarea id="qa-${name}" name="${escapeHtml(name)}" ${placeholder ? `placeholder="${escapeHtml(placeholder)}"` : ""} ${
      maxlength ? `maxlength="${maxlength}"` : ""
    }></textarea>
  </div>`;
}

function readForm(modal, formId) {
  const form = modal.modal.querySelector(`#${formId}`);
  const data = new FormData(form);
  const body = {};
  data.forEach((value, key) => {
    const text = String(value || "").trim();
    if (text) body[key] = text;
  });
  return body;
}

function openCreateClient(reload) {
  const modal = openModal({
    title: "Create client",
    subtitle: "A client record is created from a converted lead, so it stays linked to real CRM data.",
    body: `<form id="qc-client-form" class="settings-form" autocomplete="off">
      ${field("Client name", "name", { required: true, placeholder: "Acme Retail", maxlength: 200 })}
      <div class="field-row cols-2">
        ${field("Contact email", "contact_email", { type: "email", placeholder: "ops@acme.example", maxlength: 320 })}
        ${field("Industry", "industry", { placeholder: "Retail", maxlength: 120 })}
      </div>
      ${field("Domain", "domain", { placeholder: "acme.example", maxlength: 253 })}
      ${textarea("Notes", "notes", "Verified context only", 5000)}
      <div class="callout">${icon("shield")}<div>The client is created as a converted lead in this workspace. No external message is sent.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="qc-client-save">${icon("userPlus")}Create client</button>`,
  });

  modal.modal.querySelector("#qc-client-save").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const body = readForm(modal, "qc-client-form");
    if (!body.name) {
      toast("A client name is required.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      const lead = await api.createLead(body);
      const id = lead?.lead?.id || lead?.id;
      if (id) await api.updateLead(id, { stage: "converted", status: "converted" });
      toast("Client created from a converted lead.", "success");
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

function openCreateProject(reload) {
  const modal = openModal({
    title: "Create project",
    subtitle: "Projects are owned by a specialist team and tracked through the existing execution layer.",
    body: `<form id="qc-project-form" class="settings-form" autocomplete="off">
      ${field("Project title", "title", { required: true, placeholder: "Website redesign", maxlength: 200 })}
      ${textarea("Description", "description", "Scope, constraints and outcome", 5000)}
      <div class="callout">${icon("layers")}<div>The project is created in this workspace with the CEO as owner. No work runs until you start it.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="qc-project-save">${icon("layers")}Create project</button>`,
  });

  modal.modal.querySelector("#qc-project-save").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const body = readForm(modal, "qc-project-form");
    if (!body.title || body.title.length < 3) {
      toast("A project title of at least 3 characters is required.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      await api.createProject({ title: body.title, description: body.description || "" });
      toast("Project created.", "success");
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

function openCreateRequest(reload) {
  const modal = openModal({
    title: "Create service request",
    subtitle: "Captures a customer request in the Phase 7 delivery lifecycle. Nothing is marked delivered.",
    body: `<form id="qc-request-form" class="settings-form" autocomplete="off">
      ${field("Customer name", "customer_name", { required: true, placeholder: "Acme Retail", maxlength: 200 })}
      ${field("Customer contact", "customer_contact", { placeholder: "ops@acme.example", maxlength: 300 })}
      ${field("Request title", "title", { required: true, placeholder: "Build a five page website", maxlength: 200 })}
      <div class="field-row cols-2">
        ${field("Service type", "service_type", { placeholder: "website", maxlength: 120 })}
        <div class="field"><label for="qa-priority">Priority</label><select id="qa-priority" name="priority">
          <option value="low">Low</option><option value="medium" selected>Medium</option><option value="high">High</option><option value="urgent">Urgent</option>
        </select></div>
      </div>
      ${field("Deadline", "deadline_at", { placeholder: "2026-01-31", maxlength: 40 })}
      ${textarea("Requirements", "requirements", "Pages, functionality, acceptance criteria", 10000)}
      <div class="callout">${icon("package")}<div>Delivery remains gated by verified evidence, QA readiness and recorded customer approval.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="qc-request-save">${icon("package")}Create request</button>`,
  });

  modal.modal.querySelector("#qc-request-save").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const body = readForm(modal, "qc-request-form");
    if (!body.customer_name || !body.title) {
      toast("Customer name and request title are required.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      await api.createServiceOrder(body);
      toast("Service request created.", "success");
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

async function openRunQa(reload) {
  const modal = openModal({
    title: "Run QA checks",
    subtitle: "Select an existing service order. QA runs against its stored checks and evidence only.",
    body: `<div class="loading-panel"><span class="loading-dot"></span><span class="loading-dot"></span><span class="loading-dot"></span><span>Loading service orders…</span></div>`,
    footer: `<button class="btn btn-secondary" type="button" data-close>Close</button>`,
  });
  const bodyEl = modal.bodyEl;
  try {
    const data = await api.serviceOrders();
    const orders = Array.isArray(data?.service_orders) ? data.service_orders : [];
    if (!orders.length) {
      bodyEl.innerHTML = emptyState({
        iconName: "package",
        title: "No service orders",
        text: "Create a service request before running QA checks.",
        action: `<button class="btn btn-secondary btn-sm" type="button" data-close>Close</button>`,
      });
      return;
    }
    bodyEl.innerHTML = `<form class="settings-form"><div class="field"><label for="qa-order">Service order</label><select id="qa-order">${orders
      .map(
        (order) => `<option value="${escapeHtml(order.id)}">${escapeHtml(
          `${order.title || "Service order"} · ${order.status || "requested"}`,
        )}</option>`,
      )
      .join(
        "",
      )}</select></div><div class="callout">${icon("shield")}<div>QA results are recorded with your account as the checker. A failed check does not mark the order delivered.</div></div></form>`;
    const footer = modal.footerEl;
    footer.innerHTML = `<button class="btn btn-ghost" type="button" data-close>Cancel</button><button class="btn btn-primary" type="button" id="qc-run-qa">${icon(
      "shield",
    )}Run QA</button>`;
    footer.querySelector("#qc-run-qa").addEventListener("click", async (event) => {
      const button = event.currentTarget;
      const orderId = bodyEl.querySelector("#qa-order")?.value;
      if (!orderId) return;
      setButtonLoading(button, true);
      try {
        const result = await api.runDeliveryQa(orderId, {});
        const summary = result?.summary || {};
        const passed = Number(summary.pass || summary.passed || 0);
        const failed = Number(summary.fail || summary.failed || 0);
        toast(`QA completed: ${passed} passed, ${failed} failed.`, failed ? "error" : "success", 6500);
        modal.close();
        await reload();
      } catch (error) {
        toast(error.message, "error", 6500);
        setButtonLoading(button, false);
      }
    });
  } catch (error) {
    bodyEl.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div>${escapeHtml(
      error.message || "Service orders could not be loaded.",
    )}</div></div>`;
  }
}

import { api } from "../api.js";
import { escapeHtml, formatNumber, initials, timeAgo } from "../utils.js";
import {
  badge,
  emptyState,
  icon,
  mountError,
  pageHead,
  toast,
} from "../components/ui.js";
import { CLIENT_WORKSPACE_SECTIONS } from "../routes.js";

function statusBadge(value) {
  const text = String(value || "").trim();
  if (!text) return "";
  return badge(text, text.replaceAll("_", " "));
}

function fact(label, value) {
  return `<div class="client-fact"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value || "—")}</strong></div>`;
}

function sourceChips(sources) {
  const list = Array.isArray(sources) ? sources : [];
  if (!list.length) return `<span class="muted">No linked source records</span>`;
  return list
    .map((source) => `<span class="client-chip">${escapeHtml(String(source).replaceAll("_", " "))}</span>`)
    .join("");
}

/* ------------------------------------------------------------------ */
/* CRM list                                                           */
/* ------------------------------------------------------------------ */

async function renderClientList(view, _params, ctx) {
  async function load() {
    try {
      const data = await api.clients();
      if (!ctx.isActive()) return;
      const clients = Array.isArray(data?.clients) ? data.clients : [];
      const total = Number(data?.total) || clients.length;

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Customer relationships",
          title: "CRM",
          sub: "Client identities derived from real converted leads, service orders and inquiries. No duplicate client table is stored.",
          actions: `<button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}
        <section class="panel cc-panel">
          <div class="panel-head">
            <div><div class="panel-title">Clients</div><div class="panel-sub">${formatNumber(total)} record${
              total === 1 ? "" : "s"
            } across every operating department.</div></div>
            <label class="client-filter"><span class="sr-only">Filter clients</span>
              <input type="search" id="client-filter" placeholder="Filter by name or email" autocomplete="off" />
            </label>
          </div>
          <div class="panel-body">
            ${
              clients.length
                ? `<div class="client-list" id="client-list">${clients
                    .map(
                      (client) => `<a class="client-row" href="#/clients/${encodeURIComponent(client.key)}" data-name="${escapeHtml(
                        `${client.name} ${client.email}`.toLowerCase(),
                      )}">
                      <span class="client-avatar">${escapeHtml(initials(client.name))}</span>
                      <span class="client-row-main">
                        <span class="client-row-name">${escapeHtml(client.name || "Unnamed client")}</span>
                        <span class="client-row-email">${escapeHtml(client.email || "No email on record")}</span>
                      </span>
                      <span class="client-row-sources">${sourceChips(client.sources)}</span>
                      <span class="client-row-meta">
                        <span class="client-row-count">${formatNumber(
                          Object.values(client.source_counts || {}).reduce((sum, value) => sum + Number(value || 0), 0),
                        )} records</span>
                        <span class="client-row-time">${escapeHtml(timeAgo(client.last_activity_at) || "—")}</span>
                      </span>
                      <span class="client-row-arrow">${icon("arrowRight")}</span>
                    </a>`,
                    )
                    .join("")}</div>`
                : emptyState({
                    iconName: "users",
                    title: "No clients yet",
                    text: "A client appears once a lead is converted, a service order is captured, or a customer inquiry is received.",
                    action: `<a class="btn btn-secondary btn-sm" href="#/leads">Open Lead Generation</a>`,
                  })
            }
          </div>
        </section>`;

      const filter = view.querySelector("#client-filter");
      const list = view.querySelector("#client-list");
      filter?.addEventListener("input", () => {
        const query = filter.value.trim().toLowerCase();
        list?.querySelectorAll(".client-row").forEach((row) => {
          row.hidden = Boolean(query) && !row.dataset.name.includes(query);
        });
      });
      view.querySelector("[data-refresh]")?.addEventListener("click", load);
      ctx.onRefresh(load);
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }
  await load();
}

/* ------------------------------------------------------------------ */
/* Client workspace                                                   */
/* ------------------------------------------------------------------ */

function sectionBody(id, data) {
  const client = data.client || {};
  switch (id) {
    case "profile":
      return `<div class="client-profile">
        <span class="client-avatar lg">${escapeHtml(initials(client.name))}</span>
        <div class="client-profile-main">
          <h3>${escapeHtml(client.name || "Unnamed client")}</h3>
          <p class="muted">${escapeHtml(client.email || "No email on record")}</p>
          <div class="client-facts">
            ${fact("Sources", (client.sources || []).join(", ").replaceAll("_", " "))}
            ${fact("Statuses", (client.statuses || []).join(", ").replaceAll("_", " "))}
            ${fact("Last activity", timeAgo(client.last_activity_at) || "—")}
            ${fact("Client key", client.key || "—")}
          </div>
        </div>
      </div>`;

    case "knowledge": {
      const items = Array.isArray(data.knowledge) ? data.knowledge : [];
      if (!items.length) {
        return emptyState({
          iconName: "memory",
          title: "No approved knowledge",
          text: "Approved onboarding knowledge appears here once it is added in Client Onboarding.",
          action: `<a class="btn btn-secondary btn-sm" href="#/leadflow">Open onboarding</a>`,
        });
      }
      return `<div class="knowledge-list">${items
        .map(
          (item) => `<details class="knowledge-item">
            <summary><span class="client-chip">${escapeHtml(item.kind || "note")}</span><span>${escapeHtml(
              item.title || "Untitled knowledge",
            )}</span><span class="muted">${escapeHtml(timeAgo(item.updated_at))}</span></summary>
            <p>${escapeHtml(item.content || "")}</p>
          </details>`,
        )
        .join("")}</div>`;
    }

    case "leads": {
      const items = Array.isArray(data.leads) ? data.leads : [];
      if (!items.length) return emptyState({ iconName: "target", title: "No linked leads", text: "Converted leads for this client will appear here." });
      return `<div class="client-rows">${items
        .map(
          (lead) => `<a class="client-data-row" href="#/leads">
            <span class="client-data-main"><strong>${escapeHtml(lead.name)}</strong><span class="muted">${escapeHtml(
              [lead.domain, lead.industry].filter(Boolean).join(" · ") || "No domain",
            )}</span></span>
            <span class="client-data-tags">${statusBadge(lead.stage)} ${statusBadge(lead.status)}</span>
            <span class="client-data-time">${escapeHtml(timeAgo(lead.updated_at))}</span>
          </a>`,
        )
        .join("")}</div>`;
    }

    case "inquiries": {
      const items = Array.isArray(data.inquiries) ? data.inquiries : [];
      if (!items.length) return emptyState({ iconName: "inbox", title: "No inquiries", text: "Customer messages linked to this client will appear here." });
      return `<div class="client-rows">${items
        .map(
          (inquiry) => `<a class="client-data-row" href="#/inquiries">
            <span class="client-data-main"><strong>${escapeHtml(inquiry.subject || "Customer inquiry")}</strong><span class="muted">${escapeHtml(
              inquiry.channel || "channel",
            )} · ${escapeHtml(inquiry.category || "general")}</span></span>
            <span class="client-data-tags">${statusBadge(inquiry.status)} ${statusBadge(inquiry.urgency)}</span>
            <span class="client-data-time">${escapeHtml(timeAgo(inquiry.created_at))}</span>
          </a>`,
        )
        .join("")}</div>`;
    }

    case "projects": {
      const items = Array.isArray(data.projects) ? data.projects : [];
      if (!items.length) return emptyState({ iconName: "layers", title: "No projects", text: "Projects linked through service orders will appear here." });
      return `<div class="client-rows">${items
        .map(
          (project) => `<a class="client-data-row" href="#/executive">
            <span class="client-data-main"><strong>${escapeHtml(project.title)}</strong><span class="muted">Owner ${escapeHtml(
              project.owner_agent_id || "ceo",
            )}</span></span>
            <span class="client-data-tags">${statusBadge(project.status)}</span>
            <span class="client-data-time">${escapeHtml(timeAgo(project.created_at))}</span>
          </a>`,
        )
        .join("")}</div>`;
    }

    case "service_orders": {
      const items = Array.isArray(data.service_orders) ? data.service_orders : [];
      if (!items.length) return emptyState({ iconName: "package", title: "No service requests", text: "Service requests for this client will appear here." });
      return `<div class="client-rows">${items
        .map(
          (order) => `<a class="client-data-row" href="#/delivery">
            <span class="client-data-main"><strong>${escapeHtml(order.title)}</strong><span class="muted">${escapeHtml(
              order.service_type || "general",
            )}${order.deadline_at ? ` · deadline ${escapeHtml(order.deadline_at)}` : ""}</span></span>
            <span class="client-data-tags">${statusBadge(order.status)} ${statusBadge(order.priority)}</span>
            <span class="client-data-time">${escapeHtml(timeAgo(order.updated_at))}</span>
          </a>`,
        )
        .join("")}</div>`;
    }

    case "workflows": {
      const items = Array.isArray(data.workflows) ? data.workflows : [];
      if (!items.length) return emptyState({ iconName: "workflow", title: "No workflow history", text: "Workflow runs attached to service orders will appear here." });
      return `<div class="client-rows">${items
        .map(
          (run) => `<a class="client-data-row" href="#/execution">
            <span class="client-data-main"><strong>${escapeHtml(run.name || "Workflow run")}</strong><span class="muted">${escapeHtml(
              run.workflow_type || "workflow",
            )}</span></span>
            <span class="client-data-tags">${statusBadge(run.status)}</span>
            <span class="client-data-time">${escapeHtml(timeAgo(run.completed_at || run.created_at))}</span>
          </a>`,
        )
        .join("")}</div>`;
    }

    case "delivery": {
      const evidence = Array.isArray(data.evidence) ? data.evidence : [];
      const approvals = Array.isArray(data.approvals) ? data.approvals : [];
      if (!evidence.length && !approvals.length) {
        return emptyState({
          iconName: "shield",
          title: "No delivery records",
          text: "Evidence and customer approval decisions appear here once they are recorded in Service Delivery.",
        });
      }
      return `<div class="delivery-records">
        <div class="delivery-record-group">
          <h4>Evidence</h4>
          ${
            evidence.length
              ? evidence
                  .map(
                    (item) => `<div class="client-data-row static">
                      <span class="client-data-main"><strong>${escapeHtml(item.title || "Evidence")}</strong><span class="muted">${escapeHtml(
                        item.evidence_type || "evidence",
                      )} · ${escapeHtml(item.verification_status || "unverified")}</span></span>
                      <span class="client-data-time">${escapeHtml(timeAgo(item.created_at))}</span>
                    </div>`,
                  )
                  .join("")
              : `<p class="muted">No evidence recorded.</p>`
          }
        </div>
        <div class="delivery-record-group">
          <h4>Customer approvals</h4>
          ${
            approvals.length
              ? approvals
                  .map(
                    (item) => `<div class="client-data-row static">
                      <span class="client-data-main"><strong>${escapeHtml(item.decision || "Decision")}</strong><span class="muted">${escapeHtml(
                        item.decided_by || "customer",
                      )}${item.note ? ` · ${escapeHtml(item.note)}` : ""}</span></span>
                      <span class="client-data-time">${escapeHtml(timeAgo(item.created_at))}</span>
                    </div>`,
                  )
                  .join("")
              : `<p class="muted">No approval decision recorded.</p>`
          }
        </div>
        <p class="delivery-gate-note">${icon("lock")} Delivery is never auto-marked. Evidence verification, QA readiness and a recorded customer approval stay authoritative.</p>
      </div>`;
    }

    case "activity": {
      const items = Array.isArray(data.activity) ? data.activity : [];
      if (!items.length) return emptyState({ iconName: "activity", title: "No activity", text: "Workspace events for this client will appear here." });
      return `<div class="feed">${items
        .map(
          (item) => `<div class="feed-item">
            <span class="feed-mark">${icon("activity")}</span>
            <div class="feed-main">
              <div class="feed-message">${escapeHtml(item.message || "Workspace event")}</div>
              <div class="feed-meta"><span class="mono">${escapeHtml(item.type || "event")}</span><span>${escapeHtml(
                timeAgo(item.created_at),
              )}</span></div>
            </div>
          </div>`,
        )
        .join("")}</div>`;
    }

    default:
      return "";
  }
}

async function renderClientWorkspace(view, key, ctx) {
  async function load() {
    try {
      const data = await api.client(key);
      if (!ctx.isActive()) return;
      const client = data.client || { name: "Client" };
      const active = CLIENT_WORKSPACE_SECTIONS[0].id;

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Client workspace",
          title: client.name || "Client",
          sub: client.email || "Unified profile, knowledge and every linked workspace record.",
          actions: `<a class="btn btn-ghost btn-sm" href="#/clients">${icon("arrowLeft")}All clients</a>
            <button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}
        <div class="client-tabs" role="tablist" aria-label="Client sections">
          ${CLIENT_WORKSPACE_SECTIONS.map(
            (section, index) => `<button class="client-tab ${index === 0 ? "is-active" : ""}" type="button" role="tab" aria-selected="${
              index === 0 ? "true" : "false"
            }" data-tab="${section.id}">${icon(section.icon)}<span>${escapeHtml(section.label)}</span></button>`,
          ).join("")}
        </div>
        ${CLIENT_WORKSPACE_SECTIONS.map(
          (section, index) => `<section class="panel cc-panel client-section" data-section="${section.id}" ${
            index === 0 ? "" : "hidden"
          }>
            <div class="panel-head"><div><div class="panel-title">${escapeHtml(section.label)}</div></div></div>
            <div class="panel-body">${sectionBody(section.id, data)}</div>
          </section>`,
        ).join("")}`;

      const tabs = view.querySelectorAll("[data-tab]");
      const sections = view.querySelectorAll("[data-section]");
      tabs.forEach((tab) => {
        tab.addEventListener("click", () => {
          const id = tab.dataset.tab;
          tabs.forEach((item) => {
            const on = item === tab;
            item.classList.toggle("is-active", on);
            item.setAttribute("aria-selected", on ? "true" : "false");
          });
          sections.forEach((section) => {
            section.hidden = section.dataset.section !== id;
          });
        });
      });
      view.querySelector("[data-refresh]")?.addEventListener("click", load);
      ctx.onRefresh(load);
    } catch (error) {
      if (!ctx.isActive()) return;
      if (error?.status === 404) {
        view.innerHTML = `<div class="empty"><span class="empty-icon">${icon("users")}</span><h3>Client not found</h3><p>This client is not part of your workspace, or its source records were removed.</p><a class="btn btn-secondary btn-sm" href="#/clients">Back to CRM</a></div>`;
        toast("Client not found in this workspace.", "error");
        return;
      }
      mountError(view, error, load);
    }
  }
  await load();
}

export async function renderClients(view, params, ctx) {
  const key = ctx?.pathParams?.key || params?.get("key");
  if (key) return renderClientWorkspace(view, key, ctx);
  return renderClientList(view, params, ctx);
}

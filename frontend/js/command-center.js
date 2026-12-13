/* Command Center models and presentational helpers.
 *
 * The module has no DOM access at import time so it is directly testable with
 * the Node test runner. Every render helper reads only the payload it is
 * given; missing values render as a real zero or an empty state, never as a
 * fabricated trend, percentage or sample client.
 */

import { emptyState, icon } from "./components/ui.js";
import { areaChart, seriesHasData, seriesTotal, sparkline } from "./components/charts.js";
import { escapeHtml, formatNumber, timeAgo } from "./utils.js";
import { DEPARTMENT_SHORTCUTS } from "./routes.js";

export const METRICS = [
  {
    key: "total_clients",
    label: "Total clients",
    icon: "users",
    tone: "blue",
    hint: "Derived from real client records",
  },
  {
    key: "active_projects",
    label: "Active projects",
    icon: "layers",
    tone: "violet",
    hint: "Projects currently in delivery",
  },
  {
    key: "new_leads",
    label: "New leads",
    icon: "target",
    tone: "blue",
    windowed: true,
    series: "leads_created",
  },
  {
    key: "qualified_leads",
    label: "Qualified leads",
    icon: "check",
    tone: "green",
    hint: "Current qualified stage",
  },
  {
    key: "pending_inquiries",
    label: "Pending inquiries",
    icon: "inbox",
    tone: "amber",
    hint: "New, drafted or escalated",
  },
  {
    key: "pending_approvals",
    label: "Pending approvals",
    icon: "approvals",
    tone: "amber",
    hint: "Waiting for a human decision",
  },
  {
    key: "active_workflows",
    label: "Active workflows",
    icon: "workflow",
    tone: "blue",
    series: "workflow_runs",
    hint: "Pending or running runs",
  },
  {
    key: "failed_tasks",
    label: "Failed tasks",
    icon: "alert",
    tone: "rose",
    hint: "Tasks with failed status",
  },
  {
    key: "overdue_projects",
    label: "Overdue projects",
    icon: "clock",
    tone: "rose",
    hint: "Service orders past deadline",
  },
  {
    key: "open_alerts",
    label: "Open alerts",
    icon: "shield",
    tone: "rose",
    hint: "Unresolved monitoring alerts",
  },
];

export const CHART_DEFINITIONS = [
  {
    key: "leads_created",
    label: "Lead generation",
    icon: "target",
    tone: "blue",
    note: "Leads created per day",
  },
  {
    key: "qualified_reviews",
    label: "Qualification activity",
    icon: "check",
    tone: "violet",
    note: "Qualification runs recorded per day",
  },
  {
    key: "projects_created",
    label: "Project activity",
    icon: "layers",
    tone: "blue",
    note: "Projects created per day",
  },
  {
    key: "workflow_runs",
    label: "Workflow execution",
    icon: "workflow",
    tone: "violet",
    note: "Workflow runs started per day",
  },
  {
    key: "deliveries",
    label: "Service delivery",
    icon: "package",
    tone: "green",
    note: "Orders delivered per day",
  },
  {
    key: "tasks_completed",
    label: "Task completions",
    icon: "tasks",
    tone: "green",
    note: "Tasks completed per day",
  },
  {
    key: "inquiries_created",
    label: "Inbound inquiries",
    icon: "inbox",
    tone: "amber",
    note: "Customer inquiries received per day",
  },
];

export function windowLabel(days) {
  const value = Number(days) || 30;
  return `${value} days`;
}

export function metricValues(commandCenter) {
  return commandCenter?.metrics?.values || {};
}

export function buildMetricCards(commandCenter) {
  const values = metricValues(commandCenter);
  const series = commandCenter?.trends?.series || {};
  const days = windowLabel(commandCenter?.window_days || commandCenter?.metrics?.window_days);
  return METRICS.map((definition) => {
    const raw = Number(values[definition.key]);
    const value = Number.isFinite(raw) ? raw : 0;
    const points = definition.series ? series[definition.series] : null;
    return {
      ...definition,
      value,
      hint: definition.windowed
        ? `Recorded in the last ${days}`
        : definition.hint,
      spark: points && seriesHasData(points) ? sparkline(points, { tone: definition.tone }) : "",
      source: commandCenter?.metrics?.sources?.[definition.key] || "",
    };
  });
}

export function metricGridHtml(commandCenter) {
  const cards = buildMetricCards(commandCenter);
  return `<div class="metric-grid" data-metric-grid>${cards
    .map(
      (card) => `<article class="metric-card" data-metric="${escapeHtml(card.key)}">
        <div class="metric-top">
          <span class="metric-label">${escapeHtml(card.label)}</span>
          <span class="metric-icon tone-${escapeHtml(card.tone)}">${icon(card.icon)}</span>
        </div>
        <div class="metric-value" data-value="${card.value}">${formatNumber(card.value)}</div>
        <div class="metric-foot">
          <span class="metric-hint">${escapeHtml(card.hint)}</span>
          ${card.spark || ""}
        </div>
      </article>`,
    )
    .join("")}</div>`;
}

export function chartPanelsHtml(trends, days) {
  const series = trends?.series || {};
  const label = windowLabel(days || trends?.window_days);
  return `<div class="chart-grid">${CHART_DEFINITIONS.map((definition) => {
    const points = series[definition.key] || [];
    const total = seriesTotal(points);
    const hasData = seriesHasData(points);
    return `<article class="chart-card">
      <div class="chart-head">
        <div class="chart-title"><span class="chart-icon tone-${escapeHtml(definition.tone)}">${icon(
          definition.icon,
        )}</span>${escapeHtml(definition.label)}</div>
        <div class="chart-total">${formatNumber(total)}</div>
      </div>
      <div class="chart-sub">${escapeHtml(definition.note)} · ${escapeHtml(label)}</div>
      <div class="chart-body ${hasData ? "" : "is-empty"}">${areaChart(points, {
        label: definition.label,
        tone: definition.tone,
      })}</div>
    </article>`;
  }).join("")}</div>`;
}

export function deliveryCounts(delivery) {
  return [
    { key: "delivered", label: "Delivered", value: Number(delivery?.delivered) || 0, tone: "green" },
    { key: "in_progress", label: "In progress", value: Number(delivery?.in_progress) || 0, tone: "blue" },
    {
      key: "awaiting_approval",
      label: "Awaiting approval",
      value: Number(delivery?.awaiting_approval) || 0,
      tone: "amber",
    },
    { key: "blocked", label: "Blocked", value: Number(delivery?.blocked) || 0, tone: "rose" },
    { key: "in_qa", label: "In QA", value: Number(delivery?.in_qa) || 0, tone: "violet" },
  ];
}

export function deliverySummaryHtml(delivery) {
  if (!delivery) {
    return emptyState({
      iconName: "package",
      title: "Delivery data unavailable",
      text: "The service delivery summary could not be loaded.",
    });
  }
  const counts = deliveryCounts(delivery);
  const qa = delivery.qa_results || {};
  const blockers = [
    ...(delivery.blocked_orders || []).map((order) => ({
      title: order.title || "Service order",
      detail: order.reason || "Blocked",
      tone: "blocked",
    })),
    ...(delivery.overdue_orders || []).map((order) => ({
      title: order.title || "Service order",
      detail: `Deadline ${order.deadline_at || "passed"}`,
      tone: "overdue",
    })),
  ].slice(0, 6);

  return `<div class="delivery-summary">
    <div class="delivery-counts">${counts
      .map(
        (item) => `<div class="delivery-count tone-${item.tone}">
          <span>${escapeHtml(item.label)}</span>
          <strong>${formatNumber(item.value)}</strong>
        </div>`,
      )
      .join("")}</div>
    <div class="delivery-qa">
      <span class="delivery-qa-label">QA results recorded</span>
      <span class="delivery-qa-values">
        <span class="qa-pass">${formatNumber(qa.pass)} pass</span>
        <span class="qa-fail">${formatNumber(qa.fail)} fail</span>
        <span class="qa-waived">${formatNumber(qa.waived)} waived</span>
      </span>
    </div>
    <div class="delivery-blockers">
      ${
        blockers.length
          ? blockers
              .map(
                (blocker) => `<div class="blocker-row">
                  <span class="blocker-dot tone-${escapeHtml(blocker.tone)}"></span>
                  <span class="blocker-title">${escapeHtml(blocker.title)}</span>
                  <span class="blocker-detail">${escapeHtml(blocker.detail)}</span>
                </div>`,
              )
              .join("")
          : `<p class="muted delivery-clear">${icon("check")} No blocked or overdue service orders are recorded.</p>`
      }
    </div>
    <p class="delivery-gate-note">${icon("lock")} Delivery stays gated by verified evidence, QA readiness and a recorded customer approval. The Command Center never marks an order delivered.</p>
  </div>`;
}

export function departmentStatus(item, commandCenter, delivery) {
  const values = metricValues(commandCenter);
  const context = commandCenter?.metrics?.context || {};
  switch (item.path) {
    case "/leads":
      return `${formatNumber(values.new_leads)} new · ${formatNumber(values.qualified_leads)} qualified`;
    case "/clients":
      return `${formatNumber(values.total_clients)} client records`;
    case "/inquiries":
      return `${formatNumber(values.pending_inquiries)} awaiting a response`;
    case "/automation":
      return `${formatNumber(values.active_workflows)} active workflow${
        Number(values.active_workflows) === 1 ? "" : "s"
      }`;
    case "/leadflow":
      return `${formatNumber(context.onboarding_profiles)} customer profile${
        Number(context.onboarding_profiles) === 1 ? "" : "s"
      } · ${formatNumber(context.approved_knowledge)} approved knowledge item${
        Number(context.approved_knowledge) === 1 ? "" : "s"
      }`;
    case "/delivery":
      return `${formatNumber(delivery?.awaiting_approval)} awaiting approval · ${formatNumber(
        delivery?.in_qa,
      )} in QA`;
    case "/monitoring":
      return `${formatNumber(values.open_alerts)} open alert${
        Number(values.open_alerts) === 1 ? "" : "s"
      } · ${formatNumber(values.failed_tasks)} failed task${
        Number(values.failed_tasks) === 1 ? "" : "s"
      }`;
    default:
      return "Open department";
  }
}

export function departmentShortcutsHtml(commandCenter, delivery) {
  return `<div class="dept-grid">${DEPARTMENT_SHORTCUTS.map(
    (item) => `<a class="dept-card" href="#${item.path}" data-route="${item.path}">
      <span class="dept-icon">${icon(item.icon)}</span>
      <span class="dept-copy">
        <span class="dept-name">${escapeHtml(item.label)}</span>
        <span class="dept-desc">${escapeHtml(item.description)}</span>
        <span class="dept-status">${escapeHtml(departmentStatus(item, commandCenter, delivery))}</span>
      </span>
      <span class="dept-arrow">${icon("arrowRight")}</span>
    </a>`,
  ).join("")}</div>`;
}

function relatedLabel(related) {
  if (!related) return "";
  const labels = {
    task: "Open task",
    objective: "Open objective",
    project: "Open project",
    service_order: "Open service order",
    lead: "Open lead",
    inquiry: "Open inquiry",
    workflow: "Open workflow",
  };
  return labels[related.type] || "Open record";
}

export function activityFeedHtml(items) {
  const rows = Array.isArray(items) ? items : [];
  if (!rows.length) {
    return emptyState({
      iconName: "activity",
      title: "No activity recorded",
      text: "Activity appears here as real workspace events are written.",
    });
  }
  return `<div class="feed">${rows
    .map((item) => {
      const related = item.related;
      return `<div class="feed-item">
        <span class="feed-mark">${icon(activityIcon(item.type))}</span>
        <div class="feed-main">
          <div class="feed-message">${escapeHtml(item.message || "Workspace event")}</div>
          <div class="feed-meta">
            <span>${escapeHtml(item.agent_name || "System")}</span>
            <span>${escapeHtml(timeAgo(item.created_at))}</span>
            ${item.type ? `<span class="mono">${escapeHtml(item.type)}</span>` : ""}
          </div>
        </div>
        ${
          related?.href
            ? `<a class="feed-link" href="${escapeHtml(related.href)}" aria-label="${escapeHtml(
                relatedLabel(related),
              )}">${icon("arrowRight")}</a>`
            : ""
        }
      </div>`;
    })
    .join("")}</div>`;
}

function activityIcon(type) {
  const value = String(type || "");
  if (value.startsWith("approval")) return "approvals";
  if (value.includes("failed") || value.includes("rejected")) return "alert";
  if (value.includes("completed") || value.includes("delivered")) return "check";
  if (value.startsWith("workflow")) return "workflow";
  if (value.startsWith("lead")) return "target";
  if (value.startsWith("inquiry")) return "inbox";
  if (value.startsWith("delivery")) return "package";
  return "activity";
}

export function notificationCount(payload) {
  return Array.isArray(payload?.notifications) ? payload.notifications.length : 0;
}

export function notificationsHtml(payload) {
  const items = Array.isArray(payload?.notifications) ? payload.notifications : [];
  if (!items.length) {
    return `<div class="popover-empty">${icon("check")}<span>No notifications need attention.</span></div>`;
  }
  return `<div class="notif-list">${items
    .map(
      (item) => `<a class="notif-item" href="${escapeHtml(item.href || "#/overview")}">
        <span class="notif-dot tone-${escapeHtml(item.severity || "info")}"></span>
        <span class="notif-copy">
          <span class="notif-title">${escapeHtml(item.title || "Notification")}</span>
          <span class="notif-message">${escapeHtml(item.message || "")}</span>
          <span class="notif-time">${escapeHtml(timeAgo(item.created_at))}</span>
        </span>
      </a>`,
    )
    .join("")}</div>`;
}

export function searchResultsHtml(payload) {
  const groups = payload?.groups || {};
  const order = ["clients", "leads", "projects", "service_orders", "inquiries", "agents"];
  const labels = {
    clients: "Clients",
    leads: "Leads",
    projects: "Projects",
    service_orders: "Service orders",
    inquiries: "Inquiries",
    agents: "Agents",
  };
  const hrefFor = (group, item) => {
    if (group === "clients") return `#/clients/${encodeURIComponent(item.key)}`;
    if (group === "leads") return "#/leads";
    if (group === "projects") return "#/executive";
    if (group === "service_orders") return "#/delivery";
    if (group === "inquiries") return "#/inquiries";
    if (group === "agents") return "#/agents";
    return "#/overview";
  };
  const sections = order
    .filter((group) => Array.isArray(groups[group]) && groups[group].length)
    .map(
      (group) => `<div class="search-group">
        <div class="search-group-label">${escapeHtml(labels[group] || group)}</div>
        ${groups[group]
          .map(
            (item) => `<a class="search-result" href="${hrefFor(group, item)}">
              <span class="search-result-name">${escapeHtml(item.name || item.key || "Record")}</span>
              <span class="search-result-sub">${escapeHtml(item.sublabel || item.email || "")}</span>
            </a>`,
          )
          .join("")}
      </div>`,
    )
    .join("");
  if (!sections) {
    return `<div class="popover-empty">${icon("search")}<span>No matching records in this workspace.</span></div>`;
  }
  return sections;
}

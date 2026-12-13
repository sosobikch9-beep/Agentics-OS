import { api } from "../api.js";
import { can, isAuthenticated, state } from "../store.js";
import { escapeHtml, formatDate, timeAgo } from "../utils.js";
import {
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

const METRIC_LABELS = {
  members: "Team members",
  leads: "Leads",
  campaigns: "Campaigns",
  projects: "Executive projects",
  tasks_month: "Tasks this month",
  ai_runs_month: "AI runs this month",
};

function money(cents, currency = "USD") {
  const value = Number(cents || 0) / 100;
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency: currency || "USD",
      maximumFractionDigits: value % 1 === 0 ? 0 : 2,
    }).format(value);
  } catch {
    return `${currency} ${value.toFixed(2)}`;
  }
}

function limitLabel(value) {
  const number = Number(value);
  if (number < 0) return "Unlimited";
  return String(number);
}

function metersPanel(usage) {
  const metrics = usage.metrics || {};
  const keys = Object.keys(METRIC_LABELS).filter((key) => metrics[key]);
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Usage this period</div>
        <div class="panel-sub">Counted from real stored records and metered events. Period ${escapeHtml(usage.period || "—")}.</div>
      </div>
      <span class="badge badge-local no-dot">${icon("chart")}${escapeHtml(usage.plan_name || "—")}</span>
    </div>
    <div class="panel-body">
      ${
        keys.length
          ? `<div class="meter-list">${keys
              .map((key) => {
                const metric = metrics[key];
                const percent = metric.unlimited ? 0 : Math.min(100, Number(metric.percent) || 0);
                const tone = metric.unlimited
                  ? "is-unlimited"
                  : percent >= 100
                    ? "is-full"
                    : percent >= 80
                      ? "is-warn"
                      : "";
                return `<div class="meter">
                  <div class="meter-head">
                    <span class="meter-label">${escapeHtml(METRIC_LABELS[key])}</span>
                    <span class="meter-value">${
                      metric.unlimited
                        ? `${metric.used} used · unlimited`
                        : `${metric.used} / ${limitLabel(metric.limit)}`
                    }</span>
                  </div>
                  <div class="meter-track"><span class="meter-fill ${tone}" style="width:${metric.unlimited ? 12 : percent}%"></span></div>
                </div>`;
              })
              .join("")}</div>`
          : `<div class="muted">No metered usage is recorded for this workspace yet.</div>`
      }
    </div>
  </section>`;
}

function planCard(plan, current, canManage) {
  const isCurrent = current && plan.id === current.plan_id;
  const currentLimit = current?.limits || {};
  return `<article class="plan-card ${isCurrent ? "is-current" : ""}">
    <div class="plan-card-head">
      <div>
        <div class="plan-card-name">${escapeHtml(plan.name)}</div>
        <div class="plan-card-price">${money(plan.price_cents, plan.currency)}<span>/${escapeHtml(plan.interval || "month")}</span></div>
      </div>
      ${isCurrent ? `<span class="chip chip-green">Current</span>` : ""}
    </div>
    <p class="plan-card-desc">${escapeHtml(plan.description || "")}</p>
    <ul class="plan-features">${(plan.features || [])
      .map((feature) => `<li>${icon("check")}<span>${escapeHtml(feature)}</span></li>`)
      .join("")}</ul>
    <div class="plan-limits">
      ${Object.entries(plan.limits || {})
        .map(
          ([key, value]) =>
            `<div class="plan-limit"><span>${escapeHtml(METRIC_LABELS[key] || key)}</span><strong>${escapeHtml(limitLabel(value))}</strong></div>`,
        )
        .join("")}
    </div>
    ${
      isCurrent
        ? `<button class="btn btn-secondary btn-block" type="button" disabled>${icon("check")}Active plan</button>`
        : canManage
          ? `<button class="btn btn-primary btn-block" type="button" data-subscribe="${escapeHtml(plan.id)}">${icon("sparkles")}Switch to ${escapeHtml(plan.name)}</button>`
          : `<button class="btn btn-secondary btn-block" type="button" disabled>${icon("lock")}Requires billing.manage</button>`
    }
    ${
      !isCurrent && current && Number(currentLimit.members ?? 0) > Number(plan.limits?.members ?? 0)
        ? `<div class="plan-warning">${icon("alert")}This plan allows fewer members than you currently use.</div>`
        : ""
    }
  </article>`;
}

function eventsPanel(events) {
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Billing events</div>
        <div class="panel-sub">Every event is labelled simulated. No payment processor or card data is involved.</div>
      </div>
      <span class="badge badge-local no-dot">${icon("shield")}simulated</span>
    </div>
    <div class="panel-body">
      ${
        events.length
          ? `<div class="table-wrap"><table class="table">
              <thead><tr><th>Event</th><th>Amount</th><th>Status</th><th>Provider</th><th>When</th></tr></thead>
              <tbody>${events
                .map(
                  (event) => `<tr>
                    <td><strong>${escapeHtml(event.event_type)}</strong><div class="muted" style="font-size:.7rem">${escapeHtml(event.description || "")}</div></td>
                    <td>${escapeHtml(money(event.amount_cents, event.currency))}</td>
                    <td><span class="chip chip-muted">${escapeHtml(event.status)}</span></td>
                    <td class="mono">${escapeHtml(event.provider)}</td>
                    <td class="muted">${escapeHtml(timeAgo(event.created_at) || "—")}</td>
                  </tr>`,
                )
                .join("")}</tbody>
            </table></div>`
          : emptyState({
              iconName: "chart",
              title: "No billing events",
              text: "Switching a plan creates a simulated billing event here.",
            })
      }
    </div>
  </section>`;
}

function confirmSubscribe(plan, reload) {
  const modal = openModal({
    title: `Switch to ${plan.name}`,
    subtitle: "This is a simulated plan change. No real charge is made.",
    body: `<div class="callout callout-info">${icon("shield")}<div><strong>Simulated billing only.</strong> The server records a simulated billing event and updates this workspace's plan. No card is charged and no payment processor is contacted.</div></div>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="confirm-subscribe">${icon("sparkles")}Switch plan</button>`,
  });
  modal.modal.querySelector("#confirm-subscribe").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    setButtonLoading(button, true);
    try {
      const result = await api.subscribe({ plan_id: plan.id });
      toast(
        `Plan changed to ${result.plan_name}. Simulated billing event recorded; nothing was charged.`,
        "success",
        6000,
      );
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

export async function renderBilling(view, _params, ctx) {
  async function load() {
    try {
      ctx.onRefresh(load);
      const [subscription, usage, plansData, eventsData] = await Promise.all([
        api.subscription(),
        api.usage(),
        api.plans(),
        api.billingEvents({ limit: 60 }),
      ]);
      if (!ctx.isActive()) return;

      const plans = plansData.plans || [];
      const events = eventsData.events || [];
      const billing = subscription.billing || plansData.billing || state.billing || {};
      const canManage = can("billing.manage");
      const legacy = !isAuthenticated();

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Plans & usage",
          title: "Billing & Usage",
          sub: "Manage this workspace's plan and metered usage. Billing is simulated: plans, limits and events are stored locally and nothing is ever charged.",
          actions: `<span class="badge badge-local no-dot">${icon("shield")}${escapeHtml(billing.mode || "simulated")}</span>`,
        })}

        <div class="callout callout-info mb-16">${icon("shield")}<div><strong>Simulated billing.</strong> ${escapeHtml(
          billing.message || "No real payments are processed and no card data is stored.",
        )}</div></div>

        ${legacy ? `<div class="callout callout-warn mb-16">${icon("lock")}<div><strong>Legacy default workspace.</strong> You are viewing and changing the local default workspace's plan without signing in. Create an account for an isolated customer workspace.</div></div>` : ""}

        <div class="grid-2 mb-16">
          <section class="panel">
            <div class="panel-head">
              <div>
                <div class="panel-title">Current subscription</div>
                <div class="panel-sub">${escapeHtml(subscription.plan_name || "—")} · ${escapeHtml(subscription.status || "active")}</div>
              </div>
              <span class="chip ${subscription.simulated ? "chip-amber" : "chip-muted"}">${escapeHtml(subscription.billing_mode || "simulated")}</span>
            </div>
            <div class="panel-body">
              <div class="subscription-price">${escapeHtml(money(subscription.price_cents, subscription.currency))}<span>/${escapeHtml(subscription.interval || "month")}</span></div>
              <div class="kv mt-12">
                <div><span>Plan</span><strong>${escapeHtml(subscription.plan_id || "—")}</strong></div>
                <div><span>Status</span><strong>${escapeHtml(subscription.status || "active")}</strong></div>
                <div><span>Period start</span><strong>${escapeHtml(formatDate(subscription.current_period_start))}</strong></div>
                <div><span>Renews</span><strong>${escapeHtml(formatDate(subscription.current_period_end))}</strong></div>
              </div>
              <div class="task-detail-label mt-16">Included</div>
              <div class="flex flex-wrap gap-8">${(subscription.features || [])
                .map((feature) => `<span class="chip">${escapeHtml(feature)}</span>`)
                .join("") || `<span class="muted">—</span>`}</div>
            </div>
          </section>

          ${metersPanel(usage)}
        </div>

        <section class="panel mb-16">
          <div class="panel-head">
            <div>
              <div class="panel-title">Available plans</div>
              <div class="panel-sub">Plan limits are enforced server-side. Exceeding a limit returns HTTP 402 instead of silently dropping data.</div>
            </div>
            ${canManage ? "" : `<span class="chip chip-muted">${icon("lock")}read-only</span>`}
          </div>
          <div class="panel-body">
            <div class="plan-grid">${plans.map((plan) => planCard(plan, subscription, canManage)).join("")}</div>
          </div>
        </section>

        ${eventsPanel(events)}`;

      view.querySelectorAll("[data-subscribe]").forEach((button) => {
        button.addEventListener("click", () => {
          const plan = plans.find((item) => item.id === button.dataset.subscribe);
          if (plan) confirmSubscribe(plan, load);
        });
      });
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

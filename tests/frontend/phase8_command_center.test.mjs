import test from "node:test";
import assert from "node:assert/strict";

import {
  METRICS,
  CHART_DEFINITIONS,
  buildMetricCards,
  metricGridHtml,
  chartPanelsHtml,
  deliverySummaryHtml,
  departmentStatus,
  departmentShortcutsHtml,
  activityFeedHtml,
  notificationsHtml,
  searchResultsHtml,
} from "../../frontend/js/command-center.js";
import { areaChart, chartGeometry, seriesHasData, seriesTotal, sparkline } from "../../frontend/js/components/charts.js";
import {
  PRIMARY_NAV,
  NAV_GROUPS,
  DEPARTMENT_SHORTCUTS,
  QUICK_ACTIONS,
  CLIENT_WORKSPACE_SECTIONS,
  matchPath,
  quickActionsFor,
  resolveRoute,
} from "../../frontend/js/routes.js";
import { emblemMarkup, commandCoreMarkup } from "../../frontend/js/components/emblem.js";

test("primary navigation contains required Phase 8 sections", () => {
  const labels = PRIMARY_NAV.map((item) => item.label);
  assert.deepEqual(labels, [
    "Overview",
    "Lead Generation",
    "CRM",
    "Customer Inbox",
    "Automation Engine",
    "Client Onboarding",
    "Service Delivery",
    "Monitoring & QA",
    "Settings",
  ]);
  assert.deepEqual(
    PRIMARY_NAV.map((item) => item.path),
    ["/overview", "/leads", "/clients", "/inquiries", "/automation", "/leadflow", "/delivery", "/monitoring", "/settings"],
  );
});

test("nav groups include advanced legacy routes for compatibility", () => {
  const all = NAV_GROUPS.flatMap((group) => group.items.map((item) => item.path));
  for (const path of ["/ceo", "/executive", "/tasks", "/approvals", "/activity", "/memory", "/execution", "/team", "/billing"]) {
    assert.ok(all.includes(path), `missing legacy route ${path}`);
  }
});

test("router path matching supports client workspace params", () => {
  assert.deepEqual(matchPath("/clients/:key", "/clients/abc123"), { key: "abc123" });
  assert.equal(matchPath("/clients/:key", "/clients"), null);
  const resolved = resolveRoute("/clients/acme%40x", ["/clients", "/clients/:key", "/overview"]);
  assert.equal(resolved.pattern, "/clients/:key");
  assert.equal(resolved.params.key, "acme@x");
});

test("quick actions are permission-aware and mapped to real operations", () => {
  const all = quickActionsFor(() => true).map((item) => item.id);
  assert.deepEqual(all, ["create-client", "create-project", "create-request", "review-inquiries", "run-qa"]);
  const viewer = quickActionsFor((perm) => ["lead.read", "task.read", "activity.read", "project.read"].includes(perm)).map((item) => item.id);
  assert.deepEqual(viewer, ["review-inquiries"]);
  for (const action of QUICK_ACTIONS) {
    assert.ok(action.permission, `${action.id} should declare a permission`);
  }
});

test("metric cards use real values and never fabricate missing numbers", () => {
  assert.equal(METRICS.length, 10);
  const commandCenter = {
    window_days: 30,
    metrics: {
      values: {
        total_clients: 2,
        active_projects: 1,
        new_leads: 0,
        qualified_leads: 3,
        pending_inquiries: 4,
        pending_approvals: 1,
        active_workflows: 0,
        failed_tasks: 2,
        overdue_projects: 1,
        open_alerts: 0,
      },
      sources: { total_clients: "derived" },
    },
    trends: { series: { leads_created: [{ value: 0 }, { value: 2 }] } },
  };
  const cards = buildMetricCards(commandCenter);
  assert.equal(cards.length, 10);
  const byKey = Object.fromEntries(cards.map((card) => [card.key, card]));
  assert.equal(byKey.total_clients.value, 2);
  assert.equal(byKey.new_leads.value, 0);
  assert.match(byKey.new_leads.hint, /30 days/);
  const html = metricGridHtml(commandCenter);
  assert.match(html, /data-metric="total_clients"/);
  assert.match(html, />2</);
  assert.doesNotMatch(html, /NaN|undefined/);
});

test("charts return explicit empty states and preserve real series totals", () => {
  const empty = chartGeometry([]);
  assert.equal(empty.empty, true);
  const emptySvg = areaChart([], { label: "Lead generation" });
  assert.match(emptySvg, /No recorded data/);

  const points = [
    { date: "2026-12-01", value: 0 },
    { date: "2026-12-02", value: 2 },
    { date: "2026-12-03", value: 1 },
  ];
  assert.equal(seriesHasData(points), true);
  assert.equal(seriesTotal(points), 3);
  const geometry = chartGeometry(points, { width: 100, height: 40, pad: 2 });
  assert.equal(geometry.empty, false);
  assert.match(geometry.line, /^M/);
  const svg = areaChart(points, { label: "Lead generation" });
  assert.match(svg, /<svg/);
  assert.match(svg, /chart-line/);
  assert.match(sparkline(points), /<svg/);
});

test("chart panels render all configured charts from real trend payload", () => {
  assert.ok(CHART_DEFINITIONS.length >= 6);
  const trends = {
    window_days: 7,
    series: {
      leads_created: [{ value: 1 }, { value: 0 }],
      qualified_reviews: [{ value: 0 }, { value: 0 }],
      projects_created: [{ value: 0 }, { value: 1 }],
      workflow_runs: [{ value: 2 }, { value: 1 }],
      deliveries: [{ value: 0 }, { value: 0 }],
      tasks_completed: [{ value: 1 }, { value: 1 }],
      inquiries_created: [{ value: 0 }, { value: 3 }],
    },
  };
  const html = chartPanelsHtml(trends, 7);
  for (const def of CHART_DEFINITIONS) {
    assert.match(html, new RegExp(def.label));
  }
  assert.match(html, /Lead generation/);
  // zero-valued series are real recorded zeros (not missing data) and should still render a chart.
  assert.match(html, /chart-svg/);
  // a missing series renders an explicit empty state
  const missing = chartPanelsHtml({ window_days: 7, series: {} }, 7);
  assert.match(missing, /No recorded data/);
});

test("delivery summary renders real status counts and gating note", () => {
  const html = deliverySummaryHtml({
    delivered: 1,
    in_progress: 2,
    awaiting_approval: 1,
    blocked: 1,
    in_qa: 0,
    qa_results: { pass: 3, fail: 1, waived: 0 },
    blocked_orders: [{ title: "Website", reason: "Missing copy" }],
    overdue_orders: [],
  });
  assert.match(html, /Delivered/);
  assert.match(html, /Missing copy/);
  assert.match(html, /never marks an order delivered/i);
  assert.match(html, /customer approval/i);
});

test("department shortcuts and status use real command-center values", () => {
  const commandCenter = {
    metrics: { values: { new_leads: 4, qualified_leads: 2, total_clients: 5, pending_inquiries: 3, active_workflows: 1, open_alerts: 0, failed_tasks: 1 }, context: { onboarding_profiles: 2, approved_knowledge: 6 } },
  };
  const delivery = { awaiting_approval: 2, in_qa: 1 };
  const html = departmentShortcutsHtml(commandCenter, delivery);
  assert.match(html, /Lead Generation/);
  assert.match(html, /CRM/);
  assert.match(html, /4 new/);
  assert.match(html, /5 client records/);
  assert.match(html, /2 awaiting approval/);
  assert.equal(DEPARTMENT_SHORTCUTS.some((item) => item.path === "/settings"), false);
});

test("activity and notifications render empty states without fake rows", () => {
  const activity = activityFeedHtml([]);
  assert.match(activity, /No activity recorded/);
  assert.doesNotMatch(activity, /Alice|sample|lorem/i);

  const notifs = notificationsHtml({ notifications: [] });
  assert.match(notifs, /No notifications need attention/);

  const feed = activityFeedHtml([{ id: 1, type: "lead.created", message: "Lead created", created_at: "2026-12-11T00:00:00Z", agent_name: "CEO" }]);
  assert.match(feed, /Lead created/);
  assert.match(feed, /CEO/);
});

test("search results render grouped real records and safe empty state", () => {
  const empty = searchResultsHtml({ groups: { clients: [], leads: [] } });
  assert.match(empty, /No matching records/);
  const html = searchResultsHtml({ groups: { clients: [{ key: "acme", name: "Acme", email: "a@acme.com" }], leads: [{ id: "l1", name: "Lead One", sublabel: "new" }] } });
  assert.match(html, /Clients/);
  assert.match(html, /Acme/);
  assert.match(html, /#\/clients\/acme/);
  assert.match(html, /Lead One/);
});

test("client workspace sections cover unified workspace requirements", () => {
  const ids = CLIENT_WORKSPACE_SECTIONS.map((section) => section.id);
  for (const required of ["profile", "knowledge", "leads", "inquiries", "projects", "service_orders", "workflows", "delivery", "activity"]) {
    assert.ok(ids.includes(required), `missing section ${required}`);
  }
});

test("signature emblem and command core expose decorative SVG/CSS markup", () => {
  const emblem = emblemMarkup({ className: "test" });
  assert.match(emblem, /<svg/);
  assert.match(emblem, /ao-emblem/);
  const core = commandCoreMarkup();
  assert.match(core, /command-core/);
  assert.match(core, /core-orb/);
  assert.match(core, /core-particle/);
  assert.doesNotMatch(core, /<canvas|three/i);
});

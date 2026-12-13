import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const read = (path) => readFileSync(join(root, path), "utf8");

test("index.html exposes the Phase 8 header controls and premium layer", () => {
  const html = read("frontend/index.html");
  for (const id of [
    "global-search",
    "global-search-input",
    "global-search-results",
    "search-toggle",
    "notif-btn",
    "notif-popover",
    "notif-badge",
    "account-btn",
    "account-popover",
    "account-menu-workspace",
    "account-signout",
    "range-select",
    "system-dot",
    "system-label",
    "system-pill",
    "topbar-kicker",
    "topbar-title",
  ]) {
    assert.match(html, new RegExp(`id="${id}"`), `missing header control #${id}`);
  }
  assert.match(html, /\/static\/css\/premium\.css/);
  assert.match(html, /\/static\/js\/app\.js/);
});

test("router and app register the required Phase 8 routes", () => {
  const app = read("frontend/js/app.js");
  for (const route of [
    'registerRoute("/overview"',
    'registerRoute("/leads"',
    'registerRoute("/clients"',
    'registerRoute("/clients/:key"',
    'registerRoute("/inquiries"',
    'registerRoute("/automation"',
    'registerRoute("/leadflow"',
    'registerRoute("/delivery"',
    'registerRoute("/monitoring"',
    'registerRoute("/settings"',
  ]) {
    assert.ok(app.includes(route), `missing ${route}`);
  }
  assert.match(app, /setupHeader\(\)/);
});

test("api.js exposes additive command-center endpoints without replacing existing ones", () => {
  const api = read("frontend/js/api.js");
  for (const snippet of [
    "overview: (window) => request(`/overview${query({ window })}`)",
    "clients: (params) => request(`/clients${query(params)}`)",
    "client: (key) => request(`/clients/${encodeURIComponent(key)}`)",
    "search: (q) => request(`/search${query({ q })}`)",
    "notifications: (params) => request(`/notifications${query(params)}`)",
    "commandCenterActivity: (params)",
    "request(`/command-center/activity${query(params)}`)",
  ]) {
    assert.ok(api.includes(snippet), `missing api snippet: ${snippet}`);
  }
});

test("command center view reads real endpoints and never fakes data", () => {
  const view = read("frontend/js/views/overview.js");
  assert.match(view, /api\.overview\(queryDays\)/);
  assert.match(view, /metricGridHtml/);
  assert.match(view, /chartPanelsHtml/);
  assert.match(view, /deliverySummaryHtml/);
  assert.match(view, /departmentShortcutsHtml/);
  assert.match(view, /activityFeedHtml/);
  assert.match(view, /openCreateClient/);
  assert.match(view, /openCreateProject/);
  assert.match(view, /openCreateRequest/);
  assert.match(view, /openRunQa/);
  assert.doesNotMatch(view, /Math\.random|sample client|lorem ipsum/i);
});

test("CRM workspace and monitoring views use existing backend services", () => {
  const clients = read("frontend/js/views/clients.js");
  assert.match(clients, /api\.clients\(\)/);
  assert.match(clients, /api\.client\(key\)/);
  assert.match(clients, /CLIENT_WORKSPACE_SECTIONS/);
  assert.match(clients, /Delivery is never auto-marked|never auto-marked|never marks/i);

  const monitoring = read("frontend/js/views/monitoring.js");
  for (const call of ["api.deliveryMonitoring()", "api.executionAlerts()", "api.monitoringHealth()", "api.qaChecks()", "api.runHealthCheck()", "api.resolveAlert("]) {
    assert.ok(monitoring.includes(call), `monitoring view missing ${call}`);
  }
});

test("premium stylesheet defines 3D core, motion system and reduced-motion fallback", () => {
  const css = read("frontend/css/premium.css");
  assert.match(css, /\.command-core/);
  assert.match(css, /@keyframes core-float/);
  assert.match(css, /prefers-reduced-motion: reduce/);
  assert.match(css, /@media \(max-width: 600px\)/);
  assert.match(css, /\.metric-grid/);
  assert.match(css, /\.client-tabs/);
  assert.doesNotMatch(css, /three\.js|webgl|canvas/i);
});

test("Phase 8 UI source contains no emoji characters", () => {
  const files = [
    "frontend/index.html",
    "frontend/js/routes.js",
    "frontend/js/command-center.js",
    "frontend/js/components/charts.js",
    "frontend/js/components/emblem.js",
    "frontend/js/components/layout.js",
    "frontend/js/views/overview.js",
    "frontend/js/views/clients.js",
    "frontend/js/views/monitoring.js",
    "frontend/css/premium.css",
  ];
  const emoji = /\p{Extended_Pictographic}/u;
  for (const file of files) {
    const text = read(file);
    assert.equal(emoji.test(text), false, `${file} contains an emoji`);
  }
});

test("existing advanced views remain registered for compatibility", () => {
  const app = read("frontend/js/app.js");
  for (const route of ["/ceo", "/executive", "/agents", "/tasks", "/approvals", "/activity", "/memory", "/execution", "/team", "/billing"]) {
    assert.ok(app.includes(`registerRoute("${route}"`), `legacy route ${route} removed`);
  }
});

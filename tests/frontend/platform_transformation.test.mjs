import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import {
  PRIMARY_NAV,
  PLATFORM_NAV,
  NAV_GROUPS,
} from "../../frontend/js/routes.js";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const read = (path) => readFileSync(join(root, path), "utf8");

test("platform navigation is additive and preserves Phase 8 primary nav", () => {
  assert.deepEqual(
    PRIMARY_NAV.map((item) => item.label),
    [
      "Overview",
      "Lead Generation",
      "CRM",
      "Customer Inbox",
      "Automation Engine",
      "Client Onboarding",
      "Service Delivery",
      "Monitoring & QA",
      "Settings",
    ],
  );

  assert.deepEqual(
    PLATFORM_NAV.map((item) => item.path),
    ["/platform", "/business", "/integrations", "/outcomes"],
  );
  for (const item of PLATFORM_NAV) {
    assert.ok(item.label, `${item.path} needs a label`);
    assert.ok(item.description, `${item.path} needs a description`);
  }

  const platformGroup = NAV_GROUPS.find((group) => group.label === "Platform");
  assert.ok(platformGroup);
  assert.deepEqual(platformGroup.items.map((item) => item.path), PLATFORM_NAV.map((item) => item.path));

  const allPaths = NAV_GROUPS.flatMap((group) => group.items.map((item) => item.path));
  for (const path of ["/overview", "/leads", "/billing", "/platform", "/business", "/integrations", "/outcomes"]) {
    assert.ok(allPaths.includes(path), `nav missing ${path}`);
  }
});

test("app.js registers the new platform routes and views", () => {
  const app = read("frontend/js/app.js");
  for (const route of [
    'registerRoute("/platform"',
    'registerRoute("/business"',
    'registerRoute("/integrations"',
    'registerRoute("/outcomes"',
  ]) {
    assert.ok(app.includes(route), `missing ${route}`);
  }
  for (const view of ["renderPlatform", "renderBusiness", "renderIntegrations", "renderOutcomes"]) {
    assert.ok(app.includes(view), `missing import/use of ${view}`);
  }
});

test("api.js exposes wrappers for every new platform endpoint", () => {
  const api = read("frontend/js/api.js");
  for (const snippet of [
    'platformOverview: () => request("/platform/overview")',
    'adiOverview: () => request("/adi/overview")',
    'providers: () => request("/adi/providers")',
    'aiServers: () => request("/adi/servers")',
    'aiRoute: (body)', 'aiChat: (body)', 'aiUsage: () => request("/adi/usage")',
    'jobs: (params)', 'jobStats: () => request("/jobs/stats")',
    'jobDeadLetter: () => request("/jobs/dead-letter")',
    'workers: () => request("/workers")',
    'capacityPolicies: () => request("/capacity/policies")',
    'evaluateCapacity: () => request("/capacity/evaluate"',
    'businessCategories: () => request("/business/categories")',
    'businessSummary: () => request("/business/summary")',
    'businessIntelligence: () => request("/business/intelligence")',
    'diagnoseAssessment:', 'architectAssessment:',
    'businessIntegrations: () => request("/integrations")',
    'dataSources: () => request("/data-sources")',
    'dataQuality: (params)', 'reliabilitySummary: () => request("/reliability/summary")',
    'entitlements: () => request("/billing/entitlements")',
    'invoices: (params)', 'createInvoice: (body)',
  ]) {
    assert.ok(api.includes(snippet), `api.js missing: ${snippet}`);
  }
});

test("platform view reports honest capacity and never claims autoscaling ran", () => {
  const view = read("frontend/js/views/platform.js");
  assert.match(view, /api\.platformOverview\(\)/);
  assert.match(view, /api\.jobs\(/);
  assert.match(view, /api\.workers\(\)/);
  assert.match(view, /api\.capacityPolicies\(\)/);
  assert.match(view, /api\.adiOverview\(\)/);
  assert.match(view, /result\?\.recommendation\?\.executed/);
  assert.match(view, /no infrastructure is provisioned|No infrastructure adapter is connected/i);
  assert.match(view, /separate processes|never starts one for you/i);
  assert.doesNotMatch(view, /Math\.random|lorem ipsum|sample provider/i);
});

test("business view requires human approval and does not invent evidence", () => {
  const view = read("frontend/js/views/business.js");
  assert.match(view, /api\.businessSummary\(\)/);
  assert.match(view, /api\.businessAssessments\(\)/);
  assert.match(view, /api\.diagnoseAssessment\(/);
  assert.match(view, /api\.architectAssessment\(/);
  assert.match(view, /require human approval|requires approval/i);
  assert.match(view, /never invents evidence|only the information you enter/i);
  assert.doesNotMatch(view, /Math\.random|lorem ipsum/i);
});

test("integrations view keeps unknown health honest and references credentials by env name", () => {
  const view = read("frontend/js/views/integrations.js");
  assert.match(view, /api\.businessIntegrations\(\)/);
  assert.match(view, /api\.dataSources\(\)/);
  assert.match(view, /api\.dataQuality\(\)/);
  assert.match(view, /environment-variable name|credential_env/i);
  assert.match(view, /stay <strong>unknown<\/strong>|rather than being marked healthy/i);
  assert.doesNotMatch(view, /Math\.random|lorem ipsum/i);
});

test("outcomes view states verification never marks an order delivered", () => {
  const view = read("frontend/js/views/outcomes.js");
  assert.match(view, /api\.outcomes\(\)/);
  assert.match(view, /api\.reliabilitySummary\(\)/);
  assert.match(view, /api\.verifyOutcome\(/);
  assert.match(view, /never marks a service order delivered|never marks.*delivered/i);
  assert.match(view, /never fabricated|evidence references/i);
  assert.doesNotMatch(view, /Math\.random|lorem ipsum/i);
});

test("premium stylesheet includes platform list styling", () => {
  const css = read("frontend/css/premium.css");
  assert.match(css, /\.platform-list/);
  assert.match(css, /\.platform-row/);
  assert.match(css, /\.platform-row-title/);
});

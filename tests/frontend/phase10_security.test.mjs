import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import {
  PRIMARY_NAV,
  PLATFORM_NAV,
  SECURITY_NAV,
  NAV_GROUPS,
} from "../../frontend/js/routes.js";

const root = join(dirname(fileURLToPath(import.meta.url)), "..", "..");
const read = (path) => readFileSync(join(root, path), "utf8");

test("security navigation is additive and exposed under its own Trust group", () => {
  // Phase 8/9 navigation must remain unchanged.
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

  assert.deepEqual(SECURITY_NAV.map((item) => item.path), ["/security"]);
  assert.equal(SECURITY_NAV[0].label, "Security & Trust");

  const trust = NAV_GROUPS.find((group) => group.label === "Trust");
  assert.ok(trust, "a Trust nav group must exist");
  assert.deepEqual(trust.items.map((item) => item.path), ["/security"]);
  for (const item of SECURITY_NAV) {
    assert.ok(item.label && item.icon && item.description, "nav item is complete");
  }
});

test("security route is registered in the app shell", () => {
  const app = read("frontend/js/app.js");
  assert.match(app, /import\s*\{\s*renderSecurity\s*\}\s*from\s*"\.\/views\/security\.js"/);
  assert.match(
    app,
    /registerRoute\(\s*"\/security"\s*,\s*\{[^}]*render:\s*renderSecurity/,
  );
});

test("security api wrappers map to real backend endpoints", () => {
  const api = read("frontend/js/api.js");

  // Each wrapper name must exist and its request target the real endpoint.
  const wrappers = {
    securityOverview: "/security/overview",
    securitySettings: "/security/settings",
    updateSecuritySettings: "/security/settings",
    dataAssets: "/security/data-assets",
    createDataAsset: "/security/data-assets",
    updateDataAsset: "/security/data-assets/",
    retentionPolicies: "/security/retention/policies",
    createRetentionPolicy: "/security/retention/policies",
    runRetentionPolicy: "/security/retention/policies/",
    backupExpiry: "/security/retention/backups/expiry",
    privacyRequests: "/security/privacy/requests",
    privacyRequest: "/security/privacy/requests/",
    createPrivacyRequest: "/security/privacy/requests",
    decidePrivacyRequest: "/security/privacy/requests/",
    executePrivacyRequest: "/security/privacy/requests/",
    secrets: "/security/secrets",
    createSecret: "/security/secrets",
    rotateSecret: "/security/secrets/",
    checkSecretExposure: "/security/secrets/",
    credentialAccess: "/security/secrets/credential-access",
    validateSecurityEnv: "/security/secrets/validate-env",
    securityThreats: "/security/threats",
    updateSecurityThreat: "/security/threats/",
    securityEvents: "/security/events",
    verifyAuditChain: "/security/audit/verify",
    securityReports: "/security/reports",
    generateSecurityReport: "/security/reports",
  };
  for (const [name, path] of Object.entries(wrappers)) {
    assert.ok(api.includes(`${name}:`), `api.js is missing ${name}`);
    const start = api.indexOf(`${name}:`);
    const slice = api.slice(start, start + 240);
    assert.ok(slice.includes(path), `${name} does not target ${path}`);
  }

  // Session tooling lives under /auth, never under /security.
  for (const [name, path] of Object.entries({
    authSessions: "/auth/sessions",
    revokeOtherSessions: "/auth/sessions/revoke-others",
    revokeSession: "/auth/sessions/",
  })) {
    const start = api.indexOf(`${name}:`);
    assert.ok(start >= 0, `api.js is missing ${name}`);
    assert.ok(api.slice(start, start + 240).includes(path), `${name} does not target ${path}`);
  }
});

test("security view renders every required section from backend data", () => {
  const view = read("frontend/js/views/security.js");

  for (const heading of [
    "Posture overview",
    "Access & sessions",
    "Secret references",
    "Privacy requests",
    "Data inventory & classification",
    "Retention & secure deletion",
    "Threat map",
    "Security events",
    "Audit integrity",
    "Reports",
  ]) {
    assert.ok(view.includes(heading), `security view is missing "${heading}"`);
  }

  // Sections are fed by real API calls rather than hard-coded sample data.
  assert.match(view, /api\.securityOverview\(\)/);
  assert.match(view, /api\.dataAssets\(\)/);
  assert.match(view, /api\.retentionPolicies\(\)/);
  assert.match(view, /api\.backupExpiry\(\{ older_than_days: 30 \}\)/);
  assert.match(view, /api\.privacyRequests\(\)/);
  assert.match(view, /api\.secrets\(\)/);
  assert.match(view, /api\.credentialAccess\(/);
  assert.match(view, /api\.validateSecurityEnv\(\)/);
  assert.match(view, /api\.securityThreats\(\)/);
  assert.match(view, /api\.securityEvents\(/);
  assert.match(view, /api\.verifyAuditChain\(\)/);
  assert.match(view, /api\.securityReports\(\)/);
  assert.match(view, /api\.authSessions\(\)/);
  assert.match(view, /api\.revokeOtherSessions\(\)/);
  assert.match(view, /api\.revokeSession\(/);

  assert.doesNotMatch(view, /Math\.random|lorem ipsum/i);
});

test("security view keeps honesty and secret masking explicit", () => {
  const view = read("frontend/js/views/security.js");

  // Untested controls stay visibly untested; no invented score or pentest claim.
  assert.match(view, /NOT TESTED/);
  assert.match(view, /No penetration test was performed/i);
  assert.match(view, /no security score is invented/i);
  assert.match(view, /Automated tests only/i);
  assert.match(view, /Proves internal consistency, not an external notarisation|not an external notarisation/i);
  assert.match(view, /never claim a penetration test|never claim.*penetration/i);
  assert.match(view, /"tested"/);
  assert.match(view, /"partial"/);
  assert.match(view, /"not_tested"/);

  // Secret values are masked; only names/references are displayable.
  assert.match(view, /masked_value/);
  assert.match(view, /Values are never returned, logged or displayed/i);
  assert.doesNotMatch(view, /secret\.value|\.value\b.*secret/i);

  // Upload/privacy notes explicitly warn against card data.
  assert.match(view, /no card numbers or CVV/i);
});

test("premium stylesheet includes security center styling", () => {
  const css = read("frontend/css/premium.css");
  for (const selector of [
    ".security-grid",
    ".security-stat",
    ".security-actions",
    ".security-audit",
    ".security-settings",
    ".security-frameworks",
    ".security-json",
    ".switch-row",
    ".panel-actions",
  ]) {
    assert.ok(css.includes(selector), `stylesheet is missing ${selector}`);
  }
});

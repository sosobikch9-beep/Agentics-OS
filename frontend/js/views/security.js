import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, formatDate, formatNumber, timeAgo, truncate } from "../utils.js";
import {
  badge,
  confirmDialog,
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  toast,
} from "../components/ui.js";

/* Security, Privacy & Trust Center (Phase 10).
 *
 * Every value on this page comes from a stored backend record. There is no
 * invented security score, no fabricated test result and no penetration-test
 * claim. Untested controls are shown as NOT TESTED. Secret values are never
 * available to this view: the API only returns names, references and masked
 * status.
 */

const RISK_ORDER = { critical: 0, high: 1, medium: 2, low: 3 };

function tile(label, value, tone = "violet", iconName = "shield", sub = "") {
  return `<div class="monitor-tile tone-${tone}">
    <span class="monitor-tile-icon">${icon(iconName)}</span>
    <span class="monitor-tile-value">${escapeHtml(String(formatNumber(value)))}</span>
    <span class="monitor-tile-label">${escapeHtml(label)}</span>
    ${sub ? `<span class="monitor-tile-sub">${escapeHtml(sub)}</span>` : ""}
  </div>`;
}

function riskBadge(risk) {
  return badge(risk || "medium", `${risk || "medium"} risk`);
}

function testBadge(status) {
  if (status === "tested") return badge("verified", "tested");
  if (status === "partial") return badge("degraded", "partial");
  return badge("unknown", "NOT TESTED");
}

function section(title, subtitle, body, extra = "") {
  return `<section class="panel cc-panel">
    <div class="panel-head"><div><div class="panel-title">${escapeHtml(title)}</div><div class="panel-sub">${escapeHtml(subtitle)}</div></div>${extra}</div>
    <div class="panel-body">${body}</div>
  </section>`;
}

function empty(iconName, title, text) {
  return emptyState({ iconName, title, text });
}

function readValue(root, id) {
  return root.querySelector(`#${id}`)?.value?.trim() || "";
}

function checked(root, id) {
  return Boolean(root.querySelector(`#${id}`)?.checked);
}

function openForm({ title, subtitle, body, saveLabel, onSave }) {
  const dialog = openModal({
    title,
    subtitle,
    body,
    footer: `<button class="btn btn-secondary" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="security-save">${escapeHtml(saveLabel)}</button>`,
  });
  dialog.overlay.querySelector("#security-save")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      await onSave(dialog);
      dialog.close();
    } catch (error) {
      toast(error?.message || "The action failed.", "error");
    } finally {
      button.disabled = false;
    }
  });
  return dialog;
}

/* ------------------------------------------------------------------ */
/* Row renderers                                                       */
/* ------------------------------------------------------------------ */

function sessionRow(item, canManage) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.workspace_name || item.workspace_id)}
        ${item.current ? badge("verified", "this session") : ""}</div>
      <div class="platform-row-sub">created ${escapeHtml(timeAgo(item.created_at))} · expires ${escapeHtml(
        item.expires_at ? formatDate(item.expires_at) : "unknown",
      )} · last seen ${escapeHtml(item.last_seen_at ? timeAgo(item.last_seen_at) : "never")}</div>
    </div>
    <div class="platform-row-side">
      ${badge(item.status === "active" ? "active" : item.status, item.status)}
      ${
        canManage && !item.current && item.status === "active"
          ? `<button class="btn btn-ghost btn-xs" data-revoke-session="${escapeHtml(item.id)}">Revoke</button>`
          : ""
      }
    </div>
  </div>`;
}

function secretRow(item, canWrite) {
  const rotation = item.rotation_due
    ? badge("degraded", "rotation due")
    : item.rotation_age_days == null
      ? badge("unknown", "never rotated")
      : badge("active", `${formatNumber(item.rotation_age_days)}d old`);
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.name)} <span class="muted">${escapeHtml(item.reference)}</span></div>
      <div class="platform-row-sub">${escapeHtml(item.kind)} · ${escapeHtml(item.masked_value || "value not configured")} · exposure ${escapeHtml(
        item.exposure_status,
      )}${item.exposure_checked_at ? ` (${escapeHtml(timeAgo(item.exposure_checked_at))})` : ""}</div>
    </div>
    <div class="platform-row-side">
      ${badge(item.status === "active" ? "active" : item.status, item.status)}
      ${rotation}
      ${
        canWrite
          ? `<button class="btn btn-ghost btn-xs" data-check-secret="${escapeHtml(item.id)}">Check exposure</button>
             ${
               item.status === "rotating"
                 ? `<button class="btn btn-ghost btn-xs" data-rotate-secret="${escapeHtml(item.id)}" data-stage="complete">Complete rotation</button>`
                 : `<button class="btn btn-ghost btn-xs" data-rotate-secret="${escapeHtml(item.id)}" data-stage="start">Start rotation</button>`
             }`
          : ""
      }
    </div>
  </div>`;
}

function privacyRow(item, canWrite) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.subject_email)} <span class="muted">${escapeHtml(item.kind)}</span></div>
      <div class="platform-row-sub">requested ${escapeHtml(timeAgo(item.requested_at))} · due ${escapeHtml(
        item.due_at ? formatDate(item.due_at) : "not set",
      )}${item.legal_hold ? " · legal hold" : ""}</div>
    </div>
    <div class="platform-row-side">
      ${badge(item.status, item.status)}
      ${item.legal_hold ? badge("blocked", "legal hold") : ""}
      ${canWrite ? `<button class="btn btn-ghost btn-xs" data-privacy-request="${escapeHtml(item.id)}">Open</button>` : ""}
    </div>
  </div>`;
}

function policyRow(item) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.name)}</div>
      <div class="platform-row-sub">${escapeHtml(item.target_label || item.target_table)} · ${formatNumber(
        item.retention_days,
      )} days · ${escapeHtml(item.action)} · last run ${escapeHtml(
        item.last_run_at ? timeAgo(item.last_run_at) : "never",
      )}</div>
    </div>
    <div class="platform-row-side">
      ${item.enabled ? badge("active", "enabled") : badge("paused", "disabled")}
      <button class="btn btn-ghost btn-xs" data-run-policy="${escapeHtml(item.id)}" data-dry="true">Preview</button>
      <button class="btn btn-ghost btn-xs" data-run-policy="${escapeHtml(item.id)}" data-dry="false">Run</button>
    </div>
  </div>`;
}

function assetRow(item) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.name)} <span class="muted">${escapeHtml(item.category)}</span></div>
      <div class="platform-row-sub">${escapeHtml(item.source_table || "no table")} · ${
        item.contains_personal_data ? "personal data" : "no personal data"
      } · ${escapeHtml(item.lawful_basis || "basis not recorded")}</div>
    </div>
    <div class="platform-row-side">
      ${badge(item.classification, item.classification)}
    </div>
  </div>`;
}

function threatRow(item, canWrite) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.component.replaceAll("_", " "))}</div>
      <div class="platform-row-sub">${escapeHtml(truncate(item.existing_protection, 190))}</div>
      ${
        item.missing_protection
          ? `<div class="platform-row-error">Gap: ${escapeHtml(truncate(item.missing_protection, 190))}</div>`
          : ""
      }
      <div class="platform-row-sub">remediation ${escapeHtml(item.remediation_status)} · assessed ${escapeHtml(
        item.last_assessed_at ? timeAgo(item.last_assessed_at) : "never",
      )}</div>
    </div>
    <div class="platform-row-side">
      ${riskBadge(item.risk_rating)}
      ${testBadge(item.test_status)}
      ${canWrite ? `<button class="btn btn-ghost btn-xs" data-threat="${escapeHtml(item.id)}">Update</button>` : ""}
    </div>
  </div>`;
}

function eventRow(item) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.event_type)} <span class="muted">${escapeHtml(item.severity)}</span></div>
      <div class="platform-row-sub">${escapeHtml(item.message || "no message")}</div>
      <div class="platform-row-sub">${escapeHtml(timeAgo(item.created_at))}${
        item.ip_address ? ` · ${escapeHtml(item.ip_address)}` : ""
      }${item.session_id ? ` · session ${escapeHtml(item.session_id.slice(0, 10))}` : ""}</div>
    </div>
    <div class="platform-row-side">${badge(item.severity, item.severity)}</div>
  </div>`;
}

function reportRow(item, canRead) {
  const summary = item.summary || {};
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.report_type)} report <span class="muted">${escapeHtml(
        timeAgo(item.created_at),
      )}</span></div>
      <div class="platform-row-sub">threats ${formatNumber(summary?.threats?.total || 0)} · assets ${formatNumber(
        summary?.data_inventory?.total || 0,
      )} · privacy requests ${formatNumber(summary?.privacy_requests?.total || 0)} · penetration test performed: <strong>no</strong></div>
    </div>
    <div class="platform-row-side">
      ${canRead ? `<button class="btn btn-ghost btn-xs" data-report="${escapeHtml(item.id)}">Inspect</button>` : ""}
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ */
/* View                                                               */
/* ------------------------------------------------------------------ */

export async function renderSecurity(view, _params, ctx) {
  view.innerHTML = `<div class="loading-panel"><span class="loading-dot"></span><span class="loading-dot"></span><span class="loading-dot"></span><span>Loading security records…</span></div>`;
  let latest = { threats: [], reports: [] };

  async function load() {
    try {
      const overview = await api.securityOverview();
      const [settings, assets, policies, privacy, secrets, credential, threats, events, reports, sessions] =
        await Promise.all([
          api.securitySettings().catch(() => ({})),
          api.dataAssets().catch(() => ({ assets: [] })),
          api.retentionPolicies().catch(() => ({ policies: [] })),
          api.privacyRequests().catch(() => ({ requests: [] })),
          api.secrets().catch(() => ({ secrets: [] })),
          api.credentialAccess({ limit: 50 }).catch(() => ({ events: [] })),
          api.securityThreats().catch(() => ({ threats: [] })),
          api.securityEvents({ limit: 100 }).catch(() => ({ events: [] })),
          api.securityReports().catch(() => ({ reports: [] })),
          api.authSessions().catch(() => ({ sessions: [] })),
        ]);
      if (!ctx.isActive()) return;

      const assetRows = Array.isArray(assets?.assets) ? assets.assets : [];
      const policyRows = Array.isArray(policies?.policies) ? policies.policies : [];
      const privacyRows = Array.isArray(privacy?.requests) ? privacy.requests : [];
      const secretRows = Array.isArray(secrets?.secrets) ? secrets.secrets : [];
      const credentialRows = Array.isArray(credential?.events) ? credential.events : [];
      const threatRows = Array.isArray(threats?.threats) ? threats.threats : [];
      const eventRows = Array.isArray(events?.events) ? events.events : [];
      const reportRows = Array.isArray(reports?.reports) ? reports.reports : [];
      const sessionRows = Array.isArray(sessions?.sessions) ? sessions.sessions : [];
      const frameworks = Array.isArray(settings?.privacy_frameworks)
        ? settings.privacy_frameworks
        : overview?.privacy?.frameworks || [];
      const chain = overview?.audit_chain || {};
      const threatCounts = overview?.threat_map || {};
      const canWrite = can("security.write");
      const canPrivacy = can("privacy.write");
      const canPrivacyExecute = can("privacy.execute");
      const canSecrets = can("secret.write");
      const canThreats = can("threat.write");
      const canAudit = can("security.audit");
      const canReport = can("security.report.generate");
      latest = { threats: threatRows, reports: reportRows };

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Security, privacy & trust",
          title: "Security & Trust Center",
          sub: "Access, sessions, secret references, privacy requests, retention, threat map and tamper-evident audit evidence. Every count is read from stored records.",
          actions: `<button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}

        <div class="monitor-tiles">
          ${tile("Security events", overview?.security_events || 0, "violet", "shield")}
          ${tile("Last 7 days", overview?.security_events_last_7_days || 0, "slate", "activity")}
          ${tile("Pending privacy", overview?.privacy?.pending_requests || 0, "amber", "inbox", "export / deletion")}
          ${tile("Missing secrets", overview?.secrets?.missing || 0, "amber", "lock", "reference not set")}
          ${tile("Exposed secrets", overview?.secrets?.exposure_detected || 0, "rose", "alert", "stored text match")}
        </div>

        <div class="callout callout-warning">${icon("shield")}<div><strong>Automated tests only.</strong> No penetration test was performed and no security score is invented. Controls marked NOT TESTED have not been verified. ${escapeHtml(
          overview?.assessment?.disclaimer || "",
        )}</div></div>

        <section class="panel cc-panel">
          <div class="panel-head">
            <div><div class="panel-title">Posture overview</div><div class="panel-sub">Stored counts plus the live hash-chain result.</div></div>
            <div class="panel-actions">
              ${chain.valid ? badge("verified", "audit chain valid") : badge("critical", "audit chain broken")}
              <button class="btn btn-ghost btn-xs" type="button" data-verify-chain>Verify now</button>
            </div>
          </div>
          <div class="panel-body">
            <div class="security-grid">
              <div class="security-stat"><span>Audit entries</span><strong>${formatNumber(chain.entries || 0)}</strong></div>
              <div class="security-stat"><span>Threats tracked</span><strong>${formatNumber(threatCounts.total || 0)}</strong></div>
              <div class="security-stat"><span>High / critical</span><strong>${formatNumber(threatCounts.by_risk?.high || 0)} / ${formatNumber(
                threatCounts.by_risk?.critical || 0,
              )}</strong></div>
              <div class="security-stat"><span>NOT TESTED</span><strong>${formatNumber(threatCounts.untested || 0)}</strong></div>
              <div class="security-stat"><span>Privacy frameworks</span><strong>${escapeHtml(frameworks.join(", ") || "none")}</strong></div>
              <div class="security-stat"><span>Retention policies</span><strong>${formatNumber(
                overview?.privacy?.active_retention_policies || 0,
              )}</strong></div>
            </div>
          </div>
        </section>

        ${section(
          "Access & sessions",
          "Sessions are listed without tokens. Revoking a session takes effect on its next request.",
          `${
            sessionRows.length
              ? `<div class="platform-list">${sessionRows.map((item) => sessionRow(item, true)).join("")}</div>`
              : empty("shield", "No sessions", "Sign in to create a session record.")
          }
          <div class="security-actions">
            <button class="btn btn-secondary btn-sm" type="button" data-revoke-others>Revoke all other sessions</button>
            <a class="btn btn-ghost btn-sm" href="#/team">${icon("users")}Manage roles in Team &amp; Access</a>
          </div>`,
        )}

        ${section(
          "Secret references",
          "Only environment-variable names are stored. Values are never returned, logged or displayed.",
          `${
            secretRows.length
              ? `<div class="platform-list">${secretRows.map((item) => secretRow(item, canSecrets)).join("")}</div>`
              : empty("lock", "No secret references", "Register an environment-variable reference to track rotation and exposure.")
          }
          <div class="security-actions">
            ${canSecrets ? `<button class="btn btn-secondary btn-sm" type="button" data-new-secret>${icon("plus")}Register reference</button>
            <button class="btn btn-ghost btn-sm" type="button" data-validate-env>${icon("check")}Validate environment</button>` : ""}
          </div>
          <div class="panel-sub" style="margin-top:14px">Credential access audit (latest ${formatNumber(credentialRows.length)})</div>
          ${
            credentialRows.length
              ? `<div class="platform-list">${credentialRows
                  .map(
                    (item) => `<div class="platform-row">
                      <div class="platform-row-main"><div class="platform-row-title">${escapeHtml(item.reference)} <span class="muted">${escapeHtml(item.context)}</span></div>
                      <div class="platform-row-sub">${escapeHtml(timeAgo(item.created_at))} · ${escapeHtml(item.outcome)}</div></div>
                      <div class="platform-row-side">${badge(item.outcome === "used" ? "active" : item.outcome, item.outcome)}</div>
                    </div>`,
                  )
                  .join("")}</div>`
              : `<div class="panel-sub">No credential access has been recorded yet.</div>`
          }`,
        )}

        ${section(
          "Privacy requests",
          "Export and deletion requests are scoped to the workspace. Legal holds block execution and are recorded in request history.",
          `${
            privacyRows.length
              ? `<div class="platform-list">${privacyRows.map((item) => privacyRow(item, canPrivacy)).join("")}</div>`
              : empty("inbox", "No privacy requests", "Create an export or deletion request for a data subject.")
          }
          <div class="security-actions">
            ${canPrivacy ? `<button class="btn btn-secondary btn-sm" type="button" data-new-privacy>${icon("plus")}New request</button>` : ""}
          </div>`,
        )}

        ${section(
          "Data inventory & classification",
          "Assets are declared records, not an automated discovery result.",
          `${
            assetRows.length
              ? `<div class="platform-list">${assetRows.map(assetRow).join("")}</div>`
              : empty("layers", "No data assets", "Record the categories of data this workspace processes.")
          }
          <div class="security-actions">
            ${canPrivacy ? `<button class="btn btn-secondary btn-sm" type="button" data-new-asset>${icon("plus")}Add data asset</button>` : ""}
          </div>`,
        )}

        ${section(
          "Retention & secure deletion",
          "Retention only targets a whitelisted set of operational tables. Audit and security logs are exempt so the chain stays intact.",
          `${
            policyRows.length
              ? `<div class="platform-list">${policyRows.map(policyRow).join("")}</div>`
              : empty("clock", "No retention policies", "Create a policy to preview or run retention.")
          }
          <div class="security-actions">
            ${canPrivacy ? `<button class="btn btn-secondary btn-sm" type="button" data-new-policy>${icon("plus")}New policy</button>` : ""}
            ${canPrivacyExecute ? `<button class="btn btn-ghost btn-sm" type="button" data-backup-expiry>${icon("file")}Backup expiry preview</button>` : ""}
          </div>
          <div id="security-backup-result"></div>`,
        )}

        ${section(
          "Threat map",
          "Initial ratings are a starting assessment. Status reflects automated coverage only; untested surfaces stay NOT TESTED.",
          `${
            threatRows.length
              ? `<div class="platform-list">${threatRows
                  .slice()
                  .sort((a, b) => (RISK_ORDER[a.risk_rating] ?? 9) - (RISK_ORDER[b.risk_rating] ?? 9))
                  .map((item) => threatRow(item, canThreats))
                  .join("")}</div>`
              : empty("shield", "No threat records", "The workspace threat map is seeded on first startup.")
          }`,
          `${badge("unknown", `${formatNumber(threatCounts.untested || 0)} NOT TESTED`)}`,
        )}

        ${section(
          "Security events",
          canAudit
            ? "Hash-chained events are append-only. Editing a row breaks verification."
            : "Your role cannot read the security event log.",
          `${
            eventRows.length
              ? `<div class="platform-list">${eventRows.map(eventRow).join("")}</div>`
              : `<div class="panel-sub">No security events recorded yet.</div>`
          }`,
        )}

        ${section(
          "Audit integrity",
          "The chain is recomputed from stored rows. A valid result proves internal consistency, not an external notarisation.",
          `<div class="security-audit ${chain.valid ? "tone-green" : "tone-rose"}">
            ${icon(chain.valid ? "check" : "alert")}
            <div>
              <strong>${chain.valid ? "Chain verified" : "Chain verification failed"}</strong>
              <div class="panel-sub">${formatNumber(chain.entries || 0)} entries · checked ${escapeHtml(
                chain.checked_at ? timeAgo(chain.checked_at) : "not yet",
              )}${chain.broken_at ? ` · first broken entry ${escapeHtml(String(chain.broken_at))}` : ""}</div>
            </div>
            <button class="btn btn-secondary btn-sm" type="button" data-verify-chain>Re-verify</button>
          </div>`,
        )}

        ${section(
          "Reports",
          "Reports snapshot stored records. They never claim a penetration test or external certification.",
          `${
            reportRows.length
              ? `<div class="platform-list">${reportRows.map((item) => reportRow(item, canReport)).join("")}</div>`
              : empty("chart", "No reports", "Generate a posture, privacy or access report from stored records.")
          }
          <div class="security-actions">
            ${canReport ? `<button class="btn btn-secondary btn-sm" type="button" data-generate-report>${icon("chart")}Generate posture report</button>` : ""}
          </div>`,
        )}

        ${section(
          "Privacy configuration",
          "Frameworks configure workflow language and retention defaults. The software does not determine legal applicability.",
          `<div class="security-settings">
            <div class="panel-sub">${escapeHtml(
              settings?.legal_disclaimer ||
                "Configurable controls do not claim automatic legal compliance.",
            )}</div>
            <div class="security-frameworks">
              ${["gdpr", "uk_gdpr", "ccpa", "pipeda"]
                .map(
                  (framework) => `<label class="switch-row"><input type="checkbox" id="framework-${framework}" ${
                    frameworks.includes(framework) ? "checked" : ""
                  } ${canWrite ? "" : "disabled"} /><span>${escapeHtml(framework.replaceAll("_", " ").toUpperCase())}</span></label>`,
                )
                .join("")}
            </div>
            <div class="form-grid">
              <label class="field"><span>Session timeout (days)</span><input id="session-timeout" type="number" min="1" max="365" value="${escapeHtml(
                String(settings?.session_timeout_days ?? 30),
              )}" ${canWrite ? "" : "disabled"} /></label>
              <label class="switch-row"><input type="checkbox" id="retention-dry-run" ${
                settings?.retention_dry_run !== false ? "checked" : ""
              } ${canWrite ? "" : "disabled"} /><span>Retention defaults to preview</span></label>
              <label class="switch-row"><input type="checkbox" id="data-export-enabled" ${
                settings?.data_export_enabled !== false ? "checked" : ""
              } ${canWrite ? "" : "disabled"} /><span>Customer export enabled</span></label>
              <label class="switch-row"><input type="checkbox" id="deletion-enabled" ${
                settings?.deletion_enabled !== false ? "checked" : ""
              } ${canWrite ? "" : "disabled"} /><span>Deletion workflow enabled</span></label>
            </div>
            ${canWrite ? `<div class="security-actions"><button class="btn btn-primary btn-sm" type="button" data-save-settings>Save settings</button></div>` : ""}
          </div>`,
        )}
      `;

      bind();
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  function bind() {
    view.querySelector("[data-refresh]")?.addEventListener("click", load);

    view.querySelector("[data-verify-chain]")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const result = await api.verifyAuditChain();
        toast(
          result.valid
            ? `Audit chain valid across ${formatNumber(result.entries)} entries.`
            : `Audit chain broken at entry ${result.broken_at}.`,
          result.valid ? "info" : "error",
        );
        await load();
      } catch (error) {
        toast(error?.message || "Chain verification failed.", "error");
      } finally {
        button.disabled = false;
      }
    });

    view.querySelector("[data-revoke-others]")?.addEventListener("click", async () => {
      const ok = await confirmDialog({
        title: "Revoke other sessions?",
        message: "Every other active session for your account will be signed out. Your current session stays active.",
        confirmLabel: "Revoke others",
        danger: true,
      });
      if (!ok) return;
      try {
        const result = await api.revokeOtherSessions();
        toast(`${formatNumber(result.revoked || 0)} session(s) revoked.`, "info");
        await load();
      } catch (error) {
        toast(error?.message || "Could not revoke sessions.", "error");
      }
    });

    view.querySelectorAll("[data-revoke-session]").forEach((button) => {
      button.addEventListener("click", async () => {
        try {
          await api.revokeSession(button.getAttribute("data-revoke-session"));
          toast("Session revoked.", "info");
          await load();
        } catch (error) {
          toast(error?.message || "Could not revoke the session.", "error");
        }
      });
    });

    view.querySelectorAll("[data-check-secret]").forEach((button) => {
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const result = await api.checkSecretExposure(button.getAttribute("data-check-secret"));
          if (result.status === "value_missing_or_too_short") {
            toast("The referenced environment variable is not set, so exposure was not scanned.", "error");
          } else {
            toast(
              result.matches
                ? `${result.matches} stored match(es) found. Values were not returned.`
                : "No stored match found for this secret value.",
              result.matches ? "error" : "info",
            );
          }
          await load();
        } catch (error) {
          toast(error?.message || "Exposure check failed.", "error");
        } finally {
          button.disabled = false;
        }
      });
    });

    view.querySelectorAll("[data-rotate-secret]").forEach((button) => {
      button.addEventListener("click", async () => {
        const stage = button.getAttribute("data-stage");
        try {
          await api.rotateSecret(button.getAttribute("data-rotate-secret"), { stage });
          toast(stage === "start" ? "Rotation started." : "Rotation completed.", "info");
          await load();
        } catch (error) {
          toast(error?.message || "Rotation step failed.", "error");
        }
      });
    });

    view.querySelector("[data-validate-env]")?.addEventListener("click", async () => {
      try {
        const result = await api.validateSecurityEnv();
        const secretFindings = Array.isArray(result.secret_findings) ? result.secret_findings : [];
        const deployFindings = Array.isArray(result.deployment_findings) ? result.deployment_findings : [];
        openModal({
          title: "Environment validation",
          subtitle: "Only reference names and issue classes are shown. Secret values are never included.",
          body: `<div class="platform-list">
            ${
              secretFindings.length || deployFindings.length
                ? [
                    ...secretFindings.map(
                      (item) => `<div class="platform-row"><div class="platform-row-main"><div class="platform-row-title">${escapeHtml(
                        item.reference,
                      )}</div><div class="platform-row-sub">${escapeHtml(item.issue)}</div></div><div class="platform-row-side">${badge(
                        item.severity === "critical" ? "critical" : "degraded",
                        item.severity,
                      )}</div></div>`,
                    ),
                    ...deployFindings.map(
                      (item) => `<div class="platform-row"><div class="platform-row-main"><div class="platform-row-title">${escapeHtml(
                        item.issue,
                      )}</div><div class="platform-row-sub">deployment finding</div></div><div class="platform-row-side">${badge(
                        item.severity === "critical" ? "critical" : "degraded",
                        item.severity,
                      )}</div></div>`,
                    ),
                  ].join("")
                : `<div class="panel-sub">No secret or deployment findings were returned.</div>`
            }
          </div>`,
        });
      } catch (error) {
        toast(error?.message || "Environment validation failed.", "error");
      }
    });

    view.querySelector("[data-new-secret]")?.addEventListener("click", () => {
      openForm({
        title: "Register secret reference",
        subtitle: "Enter an environment-variable name only. Never paste the secret value.",
        body: `<div class="form-grid">
          <label class="field"><span>Display name</span><input id="secret-name" maxlength="120" placeholder="AI provider key" /></label>
          <label class="field"><span>Environment variable</span><input id="secret-reference" maxlength="120" placeholder="OPENAI_API_KEY" /></label>
          <label class="field"><span>Kind</span><select id="secret-kind"><option value="env">env</option><option value="provider">provider</option><option value="integration">integration</option></select></label>
          <label class="field"><span>Rotation due (days)</span><input id="secret-rotation" type="number" min="1" max="3650" value="90" /></label>
        </div>`,
        saveLabel: "Register reference",
        onSave: async (dialog) => {
          const name = readValue(dialog.overlay, "secret-name");
          const reference = readValue(dialog.overlay, "secret-reference");
          if (!name || !reference) throw new Error("Name and environment variable are required.");
          await api.createSecret({
            name,
            reference,
            kind: readValue(dialog.overlay, "secret-kind") || "env",
            rotation_due_days: Number(readValue(dialog.overlay, "secret-rotation") || 90),
          });
          toast("Secret reference registered.", "info");
          await load();
        },
      });
    });

    view.querySelector("[data-new-privacy]")?.addEventListener("click", () => {
      openForm({
        title: "New privacy request",
        subtitle: "Requests are scoped to this workspace and recorded in history.",
        body: `<div class="form-grid">
          <label class="field"><span>Request kind</span><select id="privacy-kind"><option value="export">export</option><option value="deletion">deletion</option><option value="rectification">rectification</option></select></label>
          <label class="field"><span>Data subject email</span><input id="privacy-email" type="email" maxlength="254" placeholder="person@example.com" /></label>
          <label class="field field-wide"><span>Notes (no card numbers or CVV)</span><textarea id="privacy-notes" rows="3" maxlength="2000"></textarea></label>
        </div>`,
        saveLabel: "Create request",
        onSave: async (dialog) => {
          const email = readValue(dialog.overlay, "privacy-email");
          if (!email) throw new Error("Data subject email is required.");
          await api.createPrivacyRequest({
            kind: readValue(dialog.overlay, "privacy-kind") || "export",
            subject_email: email,
            notes: readValue(dialog.overlay, "privacy-notes"),
          });
          toast("Privacy request created.", "info");
          await load();
        },
      });
    });

    view.querySelector("[data-new-asset]")?.addEventListener("click", () => {
      openForm({
        title: "Add data asset",
        subtitle: "Declare a category of data and its classification.",
        body: `<div class="form-grid">
          <label class="field"><span>Name</span><input id="asset-name" maxlength="160" placeholder="Customer invoices" /></label>
          <label class="field"><span>Category</span><input id="asset-category" maxlength="80" value="operational" /></label>
          <label class="field"><span>Classification</span><select id="asset-classification"><option value="internal">internal</option><option value="confidential">confidential</option><option value="restricted">restricted</option><option value="public">public</option></select></label>
          <label class="field"><span>Source table</span><input id="asset-table" maxlength="80" placeholder="invoices" /></label>
          <label class="switch-row"><input type="checkbox" id="asset-personal" /><span>Contains personal data</span></label>
          <label class="field field-wide"><span>Lawful basis</span><input id="asset-basis" maxlength="200" placeholder="Contract / legal obligation" /></label>
        </div>`,
        saveLabel: "Add asset",
        onSave: async (dialog) => {
          const name = readValue(dialog.overlay, "asset-name");
          if (!name) throw new Error("Data asset name is required.");
          await api.createDataAsset({
            name,
            category: readValue(dialog.overlay, "asset-category") || "operational",
            classification: readValue(dialog.overlay, "asset-classification") || "internal",
            source_table: readValue(dialog.overlay, "asset-table"),
            contains_personal_data: checked(dialog.overlay, "asset-personal"),
            lawful_basis: readValue(dialog.overlay, "asset-basis"),
          });
          toast("Data asset added.", "info");
          await load();
        },
      });
    });

    view.querySelector("[data-new-policy]")?.addEventListener("click", () => {
      openForm({
        title: "New retention policy",
        subtitle: "Only operational tables are eligible. Audit and security logs are excluded.",
        body: `<div class="form-grid">
          <label class="field"><span>Name</span><input id="policy-name" maxlength="160" placeholder="Activity 90 days" /></label>
          <label class="field"><span>Target table</span><select id="policy-target">
            <option value="activities">activities</option>
            <option value="usage_events">usage_events</option>
            <option value="integration_health_events">integration_health_events</option>
            <option value="job_events">job_events</option>
            <option value="delivery_qa_results">delivery_qa_results</option>
            <option value="outreach_drafts">outreach_drafts</option>
            <option value="backups">backups</option>
            <option value="tool_executions">tool_executions</option>
            <option value="sessions">sessions</option>
          </select></label>
          <label class="field"><span>Retention (days)</span><input id="policy-days" type="number" min="1" max="36500" value="90" /></label>
          <label class="field"><span>Action</span><select id="policy-action"><option value="delete">delete</option><option value="anonymize">anonymize (leads only)</option></select></label>
          <label class="field field-wide"><span>Legal basis</span><input id="policy-basis" maxlength="200" placeholder="Operational necessity" /></label>
        </div>`,
        saveLabel: "Create policy",
        onSave: async (dialog) => {
          const name = readValue(dialog.overlay, "policy-name");
          if (!name) throw new Error("Policy name is required.");
          await api.createRetentionPolicy({
            name,
            target_table: readValue(dialog.overlay, "policy-target"),
            data_category: readValue(dialog.overlay, "policy-target"),
            retention_days: Number(readValue(dialog.overlay, "policy-days") || 90),
            action: readValue(dialog.overlay, "policy-action") || "delete",
            legal_basis: readValue(dialog.overlay, "policy-basis"),
          });
          toast("Retention policy created.", "info");
          await load();
        },
      });
    });

    view.querySelectorAll("[data-run-policy]").forEach((button) => {
      button.addEventListener("click", async () => {
        const policyId = button.getAttribute("data-run-policy");
        const dryRun = button.getAttribute("data-dry") === "true";
        if (!dryRun) {
          const ok = await confirmDialog({
            title: "Run retention now?",
            message: "Matching rows will be deleted permanently. Audit and security records are never touched. Use Preview first.",
            confirmLabel: "Run retention",
            danger: true,
          });
          if (!ok) return;
        }
        try {
          const result = await api.runRetentionPolicy(policyId, { dry_run: dryRun });
          toast(
            dryRun
              ? `Preview matched ${formatNumber(result.matched)} row(s). No rows changed.`
              : `Retention affected ${formatNumber(result.affected)} row(s).`,
            dryRun ? "info" : "error",
          );
          await load();
        } catch (error) {
          toast(error?.message || "Retention run failed.", "error");
        }
      });
    });

    view.querySelector("[data-backup-expiry]")?.addEventListener("click", async () => {
      try {
        const result = await api.backupExpiry({ older_than_days: 30 });
        const target = view.querySelector("#security-backup-result");
        if (target) {
          target.innerHTML = `<div class="callout callout-info">${icon("file")}<div>Backup expiry preview: ${formatNumber(
            result.count || 0,
          )} record(s) older than ${escapeHtml(String(result.older_than_days))} days. No files were removed. ${escapeHtml(
            result.note || "",
          )}</div></div>`;
        }
        toast("Backup expiry preview complete. No files were deleted.", "info");
      } catch (error) {
        toast(error?.message || "Backup expiry preview failed.", "error");
      }
    });

    view.querySelectorAll("[data-threat]").forEach((button) => {
      button.addEventListener("click", () => {
        const threat = latest.threats.find(
          (item) => item.id === button.getAttribute("data-threat"),
        );
        if (!threat) return;
        openForm({
          title: `Update ${threat.component.replaceAll("_", " ")}`,
          subtitle: "Status changes are stored with an audit event.",
          body: `<div class="form-grid">
            <label class="field"><span>Risk rating</span><select id="threat-risk">
              ${["low", "medium", "high", "critical"].map((value) => `<option value="${value}" ${threat.risk_rating === value ? "selected" : ""}>${value}</option>`).join("")}
            </select></label>
            <label class="field"><span>Test status</span><select id="threat-status">
              ${["not_tested", "partial", "tested"].map((value) => `<option value="${value}" ${threat.test_status === value ? "selected" : ""}>${value}</option>`).join("")}
            </select></label>
            <label class="field"><span>Remediation</span><select id="threat-remediation">
              ${["open", "in_progress", "mitigated", "accepted"].map((value) => `<option value="${value}" ${threat.remediation_status === value ? "selected" : ""}>${value}</option>`).join("")}
            </select></label>
            <label class="switch-row"><input type="checkbox" id="threat-assessed" checked /><span>Mark as assessed now</span></label>
            <label class="field field-wide"><span>Remediation notes</span><textarea id="threat-notes" rows="3" maxlength="2000">${escapeHtml(threat.remediation_notes || "")}</textarea></label>
          </div>`,
          saveLabel: "Save threat",
          onSave: async (dialog) => {
            await api.updateSecurityThreat(threat.id, {
              risk_rating: readValue(dialog.overlay, "threat-risk"),
              test_status: readValue(dialog.overlay, "threat-status"),
              remediation_status: readValue(dialog.overlay, "threat-remediation"),
              remediation_notes: readValue(dialog.overlay, "threat-notes"),
              assessed: checked(dialog.overlay, "threat-assessed"),
            });
            toast("Threat record updated.", "info");
            await load();
          },
        });
      });
    });

    view.querySelectorAll("[data-privacy-request]").forEach((button) => {
      button.addEventListener("click", async () => {
        try {
          const request = await api.privacyRequest(button.getAttribute("data-privacy-request"));
          const events = Array.isArray(request.events) ? request.events : [];
          const canExecute =
            can("privacy.execute") &&
            request.status !== "completed" &&
            request.status !== "rejected" &&
            !request.legal_hold;
          const dialog = openModal({
            title: `${request.kind} request`,
            subtitle: `${request.subject_email} · status ${request.status}`,
            size: "lg",
            body: `<div class="platform-list">
              <div class="platform-row"><div class="platform-row-main"><div class="platform-row-title">Request detail</div>
                <div class="platform-row-sub">requested ${escapeHtml(timeAgo(request.requested_at))} · due ${escapeHtml(
                  request.due_at ? formatDate(request.due_at) : "not set",
                )} · legal hold ${request.legal_hold ? "yes" : "no"}</div>
                <div class="platform-row-sub">${escapeHtml(request.notes || "No notes.")}</div></div>
                <div class="platform-row-side">${badge(request.status, request.status)}</div></div>
              ${
                request.has_export
                  ? `<div class="callout callout-info">${icon("layers")}<div>An export snapshot exists. Counts: ${escapeHtml(
                      JSON.stringify(request.export?.counts || {}),
                    )}. Password hashes and credential values are excluded.</div></div>`
                  : ""
              }
              ${
                can("privacy.write")
                  ? `<div class="security-actions">
                      <button class="btn btn-secondary btn-xs" type="button" data-privacy-decision="approve">Approve</button>
                      <button class="btn btn-ghost btn-xs" type="button" data-privacy-decision="reject">Reject</button>
                      <button class="btn btn-ghost btn-xs" type="button" data-privacy-decision="hold">Legal hold</button>
                      <button class="btn btn-ghost btn-xs" type="button" data-privacy-decision="release">Release hold</button>
                    </div>`
                  : ""
              }
              ${
                canExecute
                  ? `<div class="security-actions"><button class="btn btn-primary btn-sm" type="button" data-privacy-execute>Execute ${escapeHtml(
                      request.kind,
                    )}</button></div>`
                  : ""
              }
              <div class="panel-sub">Request history</div>
              ${
                events.length
                  ? events
                      .map(
                        (event) => `<div class="platform-row"><div class="platform-row-main"><div class="platform-row-title">${escapeHtml(
                          event.event_type,
                        )}</div><div class="platform-row-sub">${escapeHtml(event.message || "")} · ${escapeHtml(
                          timeAgo(event.created_at),
                        )}</div></div></div>`,
                      )
                      .join("")
                  : `<div class="panel-sub">No history yet.</div>`
              }
            </div>`,
          });
          const overlay = dialog.overlay;
          overlay?.querySelectorAll("[data-privacy-decision]").forEach((decisionButton) => {
            decisionButton.addEventListener("click", async () => {
              try {
                await api.decidePrivacyRequest(request.id, {
                  decision: decisionButton.getAttribute("data-privacy-decision"),
                  notes: "",
                });
                toast("Privacy request updated.", "info");
                overlay.querySelector("[data-close]")?.click();
                await load();
              } catch (error) {
                toast(error?.message || "Decision failed.", "error");
              }
            });
          });
          overlay?.querySelector("[data-privacy-execute]")?.addEventListener("click", async (event) => {
            const buttonEl = event.currentTarget;
            buttonEl.disabled = true;
            try {
              await api.executePrivacyRequest(request.id);
              toast(
                request.kind === "export" ? "Export generated." : "Deletion workflow completed.",
                request.kind === "export" ? "info" : "error",
              );
              overlay.querySelector("[data-close]")?.click();
              await load();
            } catch (error) {
              toast(error?.message || "Execution failed.", "error");
              buttonEl.disabled = false;
            }
          });
        } catch (error) {
          toast(error?.message || "Could not load the request.", "error");
        }
      });
    });

    view.querySelector("[data-generate-report]")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        await api.generateSecurityReport({ report_type: "posture" });
        toast("Posture report generated.", "info");
        await load();
      } catch (error) {
        toast(error?.message || "Report generation failed.", "error");
      } finally {
        button.disabled = false;
      }
    });

    view.querySelectorAll("[data-report]").forEach((button) => {
      button.addEventListener("click", () => {
        const report = latest.reports.find(
          (item) => item.id === button.getAttribute("data-report"),
        );
        if (!report) return;
        openModal({
          title: `${report.report_type} report`,
          subtitle: `Generated ${formatDate(report.created_at)}`,
          size: "lg",
          body: `<pre class="security-json">${escapeHtml(JSON.stringify(report.summary, null, 2))}</pre>`,
        });
      });
    });

    view.querySelector("[data-save-settings]")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      const frameworksSelected = ["gdpr", "uk_gdpr", "ccpa", "pipeda"].filter((framework) =>
        checked(view, `framework-${framework}`),
      );
      button.disabled = true;
      try {
        await api.updateSecuritySettings({
          privacy_frameworks: frameworksSelected,
          session_timeout_days: Number(readValue(view, "session-timeout") || 30),
          retention_dry_run: checked(view, "retention-dry-run"),
          data_export_enabled: checked(view, "data-export-enabled"),
          deletion_enabled: checked(view, "deletion-enabled"),
        });
        toast("Security settings saved.", "info");
        await load();
      } catch (error) {
        toast(error?.message || "Could not save settings.", "error");
      } finally {
        button.disabled = false;
      }
    });
  }

  await load();
}

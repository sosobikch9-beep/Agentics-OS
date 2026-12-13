import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, formatNumber, timeAgo } from "../utils.js";
import {
  badge,
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  toast,
} from "../components/ui.js";

function tile(label, value, tone = "violet", iconName = "workflow", sub = "") {
  return `<div class="monitor-tile tone-${tone}">
    <span class="monitor-tile-icon">${icon(iconName)}</span>
    <span class="monitor-tile-value">${formatNumber(value)}</span>
    <span class="monitor-tile-label">${escapeHtml(label)}</span>
    ${sub ? `<span class="monitor-tile-sub">${escapeHtml(sub)}</span>` : ""}
  </div>`;
}

const KINDS = ["manual", "webhook", "openai_compatible", "ollama", "email", "storage", "crm"];

function integrationRow(item, canWrite) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.name)} <span class="muted">${escapeHtml(item.kind)}</span></div>
      <div class="platform-row-sub">health ${escapeHtml(item.health_status || "unknown")} · ${
        item.credential_env
          ? item.credential_configured
            ? `credential env ${escapeHtml(item.credential_env)} present`
            : `credential env ${escapeHtml(item.credential_env)} missing`
          : "no credential env"
      }${item.last_error ? ` · ${escapeHtml(item.last_error)}` : ""}</div>
    </div>
    <div class="platform-row-side">
      ${badge(item.status || "configured", item.status || "configured")}
      ${canWrite ? `<button class="btn btn-ghost btn-xs" data-check-integration="${escapeHtml(item.id)}">Probe</button>` : ""}
    </div>
  </div>`;
}

function sourceRow(source) {
  const stale = source.stale === true;
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(source.name)} <span class="muted">${escapeHtml(source.kind)}</span></div>
      <div class="platform-row-sub">confidence ${Math.round(Number(source.confidence || 0) * 100)}% · ${
        source.age_seconds == null ? "never synced" : `last sync ${timeAgo(source.last_synced_at)}`
      } · freshness ${source.freshness_seconds == null ? "not set" : `${formatNumber(source.freshness_seconds)}s`}</div>
    </div>
    <div class="platform-row-side">
      ${stale ? badge("degraded", "stale") : source.verified ? badge("verified", "verified") : badge("unknown", "unverified")}
    </div>
  </div>`;
}

function issueRow(issue, canWrite) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(issue.issue_type)} <span class="muted">${escapeHtml(issue.severity)}</span></div>
      <div class="platform-row-sub">${escapeHtml(issue.description || "no description")} · ${escapeHtml(timeAgo(issue.created_at))}</div>
    </div>
    <div class="platform-row-side">
      ${badge(issue.status, issue.status)}
      ${canWrite && issue.status === "open" ? `<button class="btn btn-ghost btn-xs" data-resolve-issue="${escapeHtml(issue.id)}">Resolve</button>` : ""}
    </div>
  </div>`;
}

export async function renderIntegrations(view, _params, ctx) {
  async function load() {
    try {
      const [integrations, sources, quality] = await Promise.all([
        api.businessIntegrations().catch(() => ({})),
        api.dataSources().catch(() => ({})),
        api.dataQuality().catch(() => ({ summary: {}, issues: [] })),
      ]);
      if (!ctx.isActive()) return;

      const integrationRows = Array.isArray(integrations?.integrations) ? integrations.integrations : [];
      const sourceRows = Array.isArray(sources?.sources) ? sources.sources : [];
      const issues = Array.isArray(quality?.issues) ? quality.issues : [];
      const canWrite = can("integration.write");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Integration intelligence",
          title: "Integrations & Trust",
          sub: "Authorised connections, honest health probes and data freshness. Credentials are referenced by environment-variable name, never stored as values.",
          actions: `${canWrite ? `<button class="btn btn-primary btn-sm" type="button" id="new-integration">${icon("plus")}New integration</button>
            <button class="btn btn-secondary btn-sm" type="button" id="new-source">${icon("database")}New data source</button>` : ""}
            <button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}

        <div class="monitor-tiles">
          ${tile("Integrations", integrations.total || integrationRows.length, "violet", "workflow")}
          ${tile("Connected", integrations.connected || 0, "green", "check")}
          ${tile("Degraded", integrations.degraded || 0, "amber", "alert")}
          ${tile("Unknown health", integrations.unknown_health || 0, "slate", "info", "no adapter or not probed")}
          ${tile("Open data issues", sources.open_issues || integrations.open_data_quality_issues || 0, "rose", "shield")}
        </div>

        <div class="callout callout-info">${icon("info")}<div>A probe only runs for Ollama, OpenAI-compatible and webhook integrations with an explicit target. Other kinds stay <strong>unknown</strong> rather than being marked healthy.</div></div>

        <div class="cc-split">
          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">Integrations</div><div class="panel-sub">Health is recorded per probe; failures are never hidden.</div></div></div>
            <div class="panel-body">
              ${
                integrationRows.length
                  ? `<div class="platform-list">${integrationRows.map((item) => integrationRow(item, canWrite)).join("")}</div>`
                  : emptyState({ iconName: "workflow", title: "No integrations", text: "Register an authorised connection with an explicit probe target." })
              }
            </div>
          </section>

          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">Data sources</div><div class="panel-sub">Freshness is computed from the stored last-sync time.</div></div></div>
            <div class="panel-body">
              ${
                sourceRows.length
                  ? `<div class="platform-list">${sourceRows.map(sourceRow).join("")}</div>`
                  : emptyState({ iconName: "database", title: "No data sources", text: "Track a source and its freshness threshold." })
              }
            </div>
          </section>
        </div>

        <section class="panel cc-panel">
          <div class="panel-head"><div><div class="panel-title">Data quality issues</div><div class="panel-sub">Issues exist only when they were recorded through the API.</div></div>${badge(
            "open",
            `${formatNumber(issues.filter((issue) => issue.status === "open").length)} open`,
          )}</div>
          <div class="panel-body">
            ${
              issues.length
                ? `<div class="platform-list">${issues.map((issue) => issueRow(issue, canWrite)).join("")}</div>`
                : emptyState({ iconName: "shield", title: "No quality issues", text: "Record an issue when a source is stale, duplicated or unverified." })
            }
          </div>
        </section>`;

      view.querySelector("[data-refresh]")?.addEventListener("click", load);
      view.querySelector("#new-integration")?.addEventListener("click", () => {
        const dialog = openModal({
          title: "New integration",
          subtitle: "Never paste a secret here. Reference an environment variable instead.",
          body: `<div class="form-grid">
            <label class="field"><span>Name</span><input id="integration-name" maxlength="120" placeholder="Internal Ollama" /></label>
            <label class="field"><span>Kind</span><select id="integration-kind">${KINDS.map((kind) => `<option value="${kind}">${kind}</option>`).join("")}</select></label>
            <label class="field"><span>Provider</span><input id="integration-provider" maxlength="120" placeholder="ollama" /></label>
            <label class="field"><span>Credential env var</span><input id="integration-credential" maxlength="120" placeholder="MY_PROVIDER_API_KEY" /></label>
            <label class="field field-wide"><span>Probe base URL (Ollama / OpenAI-compatible)</span><input id="integration-url" maxlength="500" placeholder="http://127.0.0.1:11434" /></label>
            <label class="field field-wide"><span>Webhook health URL</span><input id="integration-health-url" maxlength="500" placeholder="https://example.com/health" /></label>
          </div>`,
          footer: `<button class="btn btn-secondary" type="button" data-close>Cancel</button>
            <button class="btn btn-primary" type="button" id="save-integration">Create integration</button>`,
        });
        dialog.overlay.querySelector("#save-integration")?.addEventListener("click", async (event) => {
          const button = event.currentTarget;
          const value = (id) => dialog.overlay.querySelector(`#${id}`)?.value?.trim() || "";
          if (!value("integration-name")) {
            toast("Integration name is required.", "error");
            return;
          }
          const config = {};
          if (value("integration-url")) config.base_url = value("integration-url");
          if (value("integration-health-url")) config.health_url = value("integration-health-url");
          button.disabled = true;
          try {
            await api.createBusinessIntegration({
              name: value("integration-name"),
              kind: value("integration-kind") || "manual",
              provider: value("integration-provider"),
              credential_env: value("integration-credential"),
              config,
            });
            dialog.close();
            toast("Integration created.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
            button.disabled = false;
          }
        });
      });
      view.querySelector("#new-source")?.addEventListener("click", () => {
        const dialog = openModal({
          title: "New data source",
          subtitle: "Freshness is measured against the threshold you set.",
          body: `<div class="form-grid">
            <label class="field"><span>Name</span><input id="source-name" maxlength="120" placeholder="CRM contacts" /></label>
            <label class="field"><span>Kind</span><select id="source-kind"><option value="manual">manual</option><option value="import">import</option><option value="crm">crm</option><option value="integration">integration</option><option value="webhook">webhook</option></select></label>
            <label class="field"><span>Owner</span><input id="source-owner" maxlength="120" placeholder="Operations" /></label>
            <label class="field"><span>Freshness (seconds)</span><input id="source-freshness" type="number" min="0" placeholder="86400" /></label>
            <label class="field field-wide"><span>Notes</span><textarea id="source-notes" rows="3" maxlength="2000"></textarea></label>
          </div>`,
          footer: `<button class="btn btn-secondary" type="button" data-close>Cancel</button>
            <button class="btn btn-primary" type="button" id="save-source">Create source</button>`,
        });
        dialog.overlay.querySelector("#save-source")?.addEventListener("click", async (event) => {
          const button = event.currentTarget;
          const value = (id) => dialog.overlay.querySelector(`#${id}`)?.value?.trim() || "";
          if (!value("source-name")) {
            toast("Source name is required.", "error");
            return;
          }
          button.disabled = true;
          try {
            await api.createDataSource({
              name: value("source-name"),
              kind: value("source-kind") || "manual",
              owner: value("source-owner"),
              freshness_seconds: value("source-freshness") ? Number(value("source-freshness")) : null,
              notes: value("source-notes"),
            });
            dialog.close();
            toast("Data source created.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
            button.disabled = false;
          }
        });
      });
      view.querySelectorAll("[data-check-integration]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            const result = await api.checkBusinessIntegration(button.dataset.checkIntegration);
            toast(`Probe result: ${result.health_status || "unknown"}.`, "info");
            await load();
          } catch (error) {
            toast(error.message, "error");
          }
        });
      });
      view.querySelectorAll("[data-resolve-issue]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            await api.resolveDataIssue(button.dataset.resolveIssue);
            toast("Issue resolved.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
          }
        });
      });
    } catch (error) {
      if (ctx.isActive()) mountError(view, error, load);
    }
  }

  await load();
  ctx.onRefresh(load);
}

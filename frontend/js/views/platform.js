import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, formatNumber, timeAgo } from "../utils.js";
import {
  badge,
  emptyState,
  icon,
  mountError,
  pageHead,
  toast,
} from "../components/ui.js";

function tile(label, value, tone = "violet", iconName = "cpu", sub = "") {
  return `<div class="monitor-tile tone-${tone}">
    <span class="monitor-tile-icon">${icon(iconName)}</span>
    <span class="monitor-tile-value">${formatNumber(value)}</span>
    <span class="monitor-tile-label">${escapeHtml(label)}</span>
    ${sub ? `<span class="monitor-tile-sub">${escapeHtml(sub)}</span>` : ""}
  </div>`;
}

function jobRow(job, canExecute) {
  const status = job.status || "pending";
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(job.job_type || "job")} <span class="muted mono">${escapeHtml(job.id.slice(0, 8))}</span></div>
      <div class="platform-row-sub">queue ${escapeHtml(job.queue || "default")} · attempt ${formatNumber(job.attempts)}/${formatNumber(job.max_attempts)} · priority ${formatNumber(job.priority)}</div>
      ${job.last_error ? `<div class="platform-row-error">${escapeHtml(job.last_error)}</div>` : ""}
    </div>
    <div class="platform-row-side">
      ${badge(status, status)}
      <span class="muted">${escapeHtml(timeAgo(job.updated_at || job.created_at))}</span>
      ${
        canExecute && !["succeeded", "dead", "cancelled"].includes(status)
          ? `<button class="btn btn-ghost btn-xs" data-cancel-job="${escapeHtml(job.id)}">Cancel</button>`
          : ""
      }
      ${
        canExecute && ["dead", "failed", "cancelled"].includes(status)
          ? `<button class="btn btn-ghost btn-xs" data-retry-job="${escapeHtml(job.id)}">Retry</button>`
          : ""
      }
    </div>
  </div>`;
}

function workerRow(worker) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(worker.name)} <span class="muted">${escapeHtml(worker.kind)}</span></div>
      <div class="platform-row-sub">${formatNumber(worker.active_jobs)} active · ${formatNumber(worker.concurrency_limit)} slots · heartbeat ${escapeHtml(timeAgo(worker.last_heartbeat_at))}</div>
    </div>
    <div class="platform-row-side">${badge(worker.online ? "online" : worker.status, worker.online ? "online" : worker.status)}</div>
  </div>`;
}

function listBlock(title, sub, body, action = "") {
  return `<section class="panel cc-panel">
    <div class="panel-head"><div><div class="panel-title">${escapeHtml(title)}</div><div class="panel-sub">${escapeHtml(sub)}</div></div>${action}</div>
    <div class="panel-body">${body}</div>
  </section>`;
}

export async function renderPlatform(view, _params, ctx) {
  async function load() {
    try {
      const [overview, jobsData, workersData, policiesData, adiData] = await Promise.all([
        api.platformOverview().catch(() => null),
        api.jobs({ limit: 25 }).catch(() => ({ jobs: [] })),
        api.workers().catch(() => ({ workers: [] })),
        api.capacityPolicies().catch(() => ({ policies: [] })),
        api.adiOverview().catch(() => null),
      ]);
      if (!ctx.isActive()) return;

      const summary = overview || {};
      const jobs = Array.isArray(jobsData?.jobs) ? jobsData.jobs : [];
      const workers = Array.isArray(workersData?.workers) ? workersData.workers : [];
      const policies = Array.isArray(policiesData?.policies) ? policiesData.policies : [];
      const providers = Array.isArray(adiData?.providers) ? adiData.providers : [];
      const servers = Array.isArray(adiData?.servers) ? adiData.servers : [];
      const jobStats = summary.jobs || {};
      const workerStats = summary.workers || {};
      const canExecute = can("platform.execute");
      const adapter = summary.capacity?.adapter || "none";

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Platform operations",
          title: "AI Platform",
          sub: "Providers, model servers, durable jobs, worker fleet and capacity — every number comes from a stored record.",
          actions: `<button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}

        <div class="monitor-tiles">
          ${tile("Queue depth", jobStats.pending || 0, "amber", "tasks", "pending jobs")}
          ${tile("Active jobs", jobStats.active || 0, "violet", "cpu", "claimed or running")}
          ${tile("Dead-letter", jobStats.dead || 0, "rose", "alert", "exhausted retries")}
          ${tile("Workers online", workerStats.online || 0, "green", "monitor", `${workerStats.total || 0} registered`)}
          ${tile("AI providers", summary.ai?.providers_enabled || 0, "violet", "bot", `${summary.ai?.servers_registered || 0} servers`)}
        </div>

        <div class="callout ${adapter === "none" ? "callout-warning" : "callout-success"}">${icon("info")}
          <div><strong>Infrastructure adapter: ${escapeHtml(adapter)}.</strong>
          ${
            adapter === "none"
              ? " Autoscaling evaluates policies and records recommendations only; no infrastructure is provisioned and no worker is started automatically."
              : " Scaling actions are delegated to the connected adapter."
          }</div>
        </div>

        <div class="cc-split">
          ${listBlock(
            "Durable queue",
            "Atomic claims, leases, exponential backoff and a dead-letter state.",
            jobs.length
              ? `<div class="platform-list">${jobs.map((job) => jobRow(job, canExecute)).join("")}</div>`
              : emptyState({ iconName: "tasks", title: "No jobs yet", text: "Enqueue a job through the API or a worker action." }),
          )}
          ${listBlock(
            "Worker fleet",
            "Workers run as separate processes; the web app never starts one for you.",
            workers.length
              ? `<div class="platform-list">${workers.map(workerRow).join("")}</div>`
              : emptyState({ iconName: "monitor", title: "No registered workers", text: "Start backend/worker.py to register a worker process." }),
          )}
        </div>

        <div class="cc-split">
          ${listBlock(
            "Providers & servers",
            "Credentials are referenced by environment-variable name only.",
            providers.length || servers.length
              ? `<div class="platform-list">
                  ${providers
                    .map(
                      (provider) => `<div class="platform-row"><div class="platform-row-main">
                        <div class="platform-row-title">${escapeHtml(provider.name)} <span class="muted">${escapeHtml(provider.kind)}</span></div>
                        <div class="platform-row-sub">${escapeHtml(provider.base_url || "no base url")} · ${provider.credential_configured ? "credential present" : "no credential env set"}</div>
                      </div><div class="platform-row-side">${badge(provider.enabled ? "configured" : "disabled", provider.enabled ? "enabled" : "disabled")}
                        ${canExecute ? `<button class="btn btn-ghost btn-xs" data-check-provider="${escapeHtml(provider.id)}">Check</button>` : ""}</div></div>`,
                    )
                    .join("")}
                  ${servers
                    .map(
                      (server) => `<div class="platform-row"><div class="platform-row-main">
                        <div class="platform-row-title">${escapeHtml(server.name)} <span class="muted">${escapeHtml(server.status || "unknown")}</span></div>
                        <div class="platform-row-sub">${formatNumber(server.active_jobs)}/${formatNumber(server.max_concurrency)} concurrency · priority ${formatNumber(server.priority)}</div>
                      </div><div class="platform-row-side">${badge(server.status || "unknown", server.status || "unknown")}
                        ${canExecute ? `<button class="btn btn-ghost btn-xs" data-check-server="${escapeHtml(server.id)}">Check</button>` : ""}</div></div>`,
                    )
                    .join("")}
                </div>`
              : emptyState({ iconName: "cpu", title: "No providers configured", text: "Register an Ollama, OpenAI-compatible or mock provider to route AI work." }),
          )}
          ${listBlock(
            "Capacity policies",
            "Recommendations are recorded; the default adapter executes nothing.",
            policies.length
              ? `<div class="platform-list">${policies
                  .map(
                    (policy) => `<div class="platform-row"><div class="platform-row-main">
                      <div class="platform-row-title">${escapeHtml(policy.name)}</div>
                      <div class="platform-row-sub">queue ${escapeHtml(policy.queue)} · ${formatNumber(policy.min_workers)}–${formatNumber(policy.max_workers)} workers · target depth ${formatNumber(policy.target_queue_depth)}</div>
                    </div><div class="platform-row-side">${badge(policy.enabled ? "active" : "disabled", policy.enabled ? "enabled" : "disabled")}</div></div>`,
                  )
                  .join("")}</div>`
              : emptyState({ iconName: "chart", title: "No capacity policy", text: "A default policy is created on first evaluation." }),
            canExecute
              ? `<button class="btn btn-primary btn-sm" type="button" id="evaluate-capacity">${icon("chart")}Evaluate</button>`
              : "",
          )}
        </div>`;

      view.querySelector("[data-refresh]")?.addEventListener("click", load);
      view.querySelector("#evaluate-capacity")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          const result = await api.evaluateCapacity();
          const executed = Boolean(result?.recommendation?.executed);
          toast(
            executed
              ? "Capacity recommendation executed by the connected adapter."
              : "Capacity recommendation recorded. No infrastructure adapter is connected.",
            executed ? "success" : "info",
          );
          await load();
        } catch (error) {
          toast(error.message, "error");
        } finally {
          button.disabled = false;
        }
      });
      view.querySelectorAll("[data-cancel-job]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            await api.cancelJob(button.dataset.cancelJob);
            toast("Job cancelled.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
          }
        });
      });
      view.querySelectorAll("[data-retry-job]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            await api.retryJob(button.dataset.retryJob);
            toast("Job queued for retry.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
          }
        });
      });
      view.querySelectorAll("[data-check-provider]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            const result = await api.checkProvider(button.dataset.checkProvider);
            toast(`Provider check: ${result.health_status || result.status || "unknown"}.`, "info");
            await load();
          } catch (error) {
            toast(error.message, "error");
          }
        });
      });
      view.querySelectorAll("[data-check-server]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            const result = await api.checkAiServer(button.dataset.checkServer);
            toast(`Server check: ${result.status || "unknown"}.`, "info");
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

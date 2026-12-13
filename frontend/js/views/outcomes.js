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

function tile(label, value, tone = "violet", iconName = "shield", sub = "") {
  return `<div class="monitor-tile tone-${tone}">
    <span class="monitor-tile-icon">${icon(iconName)}</span>
    <span class="monitor-tile-value">${formatNumber(value)}</span>
    <span class="monitor-tile-label">${escapeHtml(label)}</span>
    ${sub ? `<span class="monitor-tile-sub">${escapeHtml(sub)}</span>` : ""}
  </div>`;
}

function checkRow(check, canWrite, outcomeId) {
  const status = check.status || "pending";
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(check.criterion)} ${check.required ? "" : '<span class="muted">optional</span>'}</div>
      <div class="platform-row-sub">${
        check.evidence_ref ? `evidence: ${escapeHtml(check.evidence_ref)}` : "no evidence recorded"
      } · ${check.checked_at ? escapeHtml(timeAgo(check.checked_at)) : "not checked"}</div>
    </div>
    <div class="platform-row-side">
      ${badge(status, status)}
      ${
        canWrite
          ? `<button class="btn btn-ghost btn-xs" data-check-status="pass" data-check-id="${escapeHtml(check.id)}" data-outcome="${escapeHtml(outcomeId)}">Pass</button>
             <button class="btn btn-ghost btn-xs" data-check-status="fail" data-check-id="${escapeHtml(check.id)}" data-outcome="${escapeHtml(outcomeId)}">Fail</button>
             <button class="btn btn-ghost btn-xs" data-check-status="waived" data-check-id="${escapeHtml(check.id)}" data-outcome="${escapeHtml(outcomeId)}">Waive</button>`
          : ""
      }
    </div>
  </div>`;
}

function outcomeRow(outcome, canRead) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(outcome.title)}</div>
      <div class="platform-row-sub">${formatNumber((outcome.acceptance_criteria || []).length)} criteria · ${escapeHtml(timeAgo(outcome.created_at))}${
        outcome.service_order_id ? ` · order ${escapeHtml(outcome.service_order_id.slice(0, 8))}` : ""
      }</div>
    </div>
    <div class="platform-row-side">
      ${badge(outcome.status || "draft", outcome.status || "draft")}
      ${canRead ? `<button class="btn btn-ghost btn-xs" data-open-outcome="${escapeHtml(outcome.id)}">Open</button>` : ""}
    </div>
  </div>`;
}

export async function renderOutcomes(view, _params, ctx) {
  async function load() {
    try {
      const [data, reliability] = await Promise.all([
        api.outcomes().catch(() => ({ summary: {}, outcomes: [] })),
        api.reliabilitySummary().catch(() => ({})),
      ]);
      if (!ctx.isActive()) return;

      const rows = Array.isArray(data?.outcomes) ? data.outcomes : [];
      const summary = data?.summary || {};
      const canWrite = can("outcome.write");
      const canExecute = can("outcome.execute");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Outcome assurance",
          title: "Outcome Assurance",
          sub: "Acceptance criteria and evidence are recorded here. Verification is strict and never marks a service order delivered or messages a customer.",
          actions: `${canWrite ? `<button class="btn btn-primary btn-sm" type="button" id="new-outcome">${icon("plus")}New outcome</button>` : ""}
            <button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}

        <div class="monitor-tiles">
          ${tile("Outcomes", summary.total || rows.length, "violet", "shield")}
          ${tile("Verified", summary.verified || 0, "green", "check", summary.verification_rate == null ? "none yet" : `${Math.round(summary.verification_rate * 100)}% rate`)}
          ${tile("Pending checks", summary.pending_checks || 0, "amber", "clock")}
          ${tile("Failed", summary.failed || 0, "rose", "alert")}
          ${tile("Open alerts", reliability.open_alerts || 0, "rose", "alert", `${reliability.dead_jobs || 0} dead jobs`)}
        </div>

        <div class="callout callout-info">${icon("info")}<div>An outcome can only be verified when every required check has passed or been explicitly waived by a human. Delivery remains governed by the existing Phase 7 gates.</div></div>

        <section class="panel cc-panel">
          <div class="panel-head"><div><div class="panel-title">Outcomes</div><div class="panel-sub">Evidence references point at records; they are never fabricated.</div></div>${badge("draft", `${formatNumber(rows.length)} total`)}</div>
          <div class="panel-body">
            ${
              rows.length
                ? `<div class="platform-list">${rows.map((outcome) => outcomeRow(outcome, can("outcome.read"))).join("")}</div>`
                : emptyState({ iconName: "shield", title: "No outcomes yet", text: "Define a deliverable with acceptance criteria to begin assurance." })
            }
          </div>
        </section>`;

      view.querySelector("[data-refresh]")?.addEventListener("click", load);
      view.querySelector("#new-outcome")?.addEventListener("click", () => {
        const dialog = openModal({
          title: "New outcome",
          subtitle: "Add one acceptance criterion per line.",
          body: `<div class="form-grid">
            <label class="field field-wide"><span>Title</span><input id="outcome-title" maxlength="200" placeholder="Website launch acceptance" /></label>
            <label class="field field-wide"><span>Description</span><textarea id="outcome-description" rows="2" maxlength="4000"></textarea></label>
            <label class="field field-wide"><span>Acceptance criteria (one per line)</span><textarea id="outcome-criteria" rows="5" placeholder="All pages load under 2s\nAnalytics events verified\nClient approved copy"></textarea></label>
          </div>`,
          footer: `<button class="btn btn-secondary" type="button" data-close>Cancel</button>
            <button class="btn btn-primary" type="button" id="save-outcome">Create outcome</button>`,
        });
        dialog.overlay.querySelector("#save-outcome")?.addEventListener("click", async (event) => {
          const button = event.currentTarget;
          const value = (id) => dialog.overlay.querySelector(`#${id}`)?.value?.trim() || "";
          if (value("outcome-title").length < 3) {
            toast("A title of at least 3 characters is required.", "error");
            return;
          }
          const criteria = value("outcome-criteria")
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean);
          button.disabled = true;
          try {
            await api.createOutcome({
              title: value("outcome-title"),
              description: value("outcome-description"),
              acceptance_criteria: criteria,
            });
            dialog.close();
            toast("Outcome created.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
            button.disabled = false;
          }
        });
      });

      view.querySelectorAll("[data-open-outcome]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            const outcome = await api.outcome(button.dataset.openOutcome);
            const dialog = openModal({
              title: outcome.title,
              subtitle: `${outcome.status || "draft"} · ${outcome.checks?.length || 0} check(s)`,
              body: `<div class="platform-list">${(outcome.checks || [])
                .map((check) => checkRow(check, canWrite, outcome.id))
                .join("")}</div>
                ${outcome.description ? `<div class="callout callout-info">${icon("info")}<div>${escapeHtml(outcome.description)}</div></div>` : ""}`,
              footer: `${
                canExecute && outcome.status !== "verified"
                  ? `<button class="btn btn-primary" type="button" id="verify-outcome">Verify outcome</button>`
                  : ""
              }<button class="btn btn-secondary" type="button" data-close>Close</button>`,
            });
            dialog.overlay.querySelectorAll("[data-check-status]").forEach((action) => {
              action.addEventListener("click", async () => {
                try {
                  await api.recordOutcomeCheck(action.dataset.outcome, action.dataset.checkId, {
                    status: action.dataset.checkStatus,
                  });
                  toast("Check recorded.", "success");
                  dialog.close();
                  await load();
                } catch (error) {
                  toast(error.message, "error");
                }
              });
            });
            dialog.overlay.querySelector("#verify-outcome")?.addEventListener("click", async (event) => {
              const verifyButton = event.currentTarget;
              verifyButton.disabled = true;
              try {
                await api.verifyOutcome(outcome.id, {});
                dialog.close();
                toast("Outcome verified.", "success");
                await load();
              } catch (error) {
                toast(error.message, "error");
                verifyButton.disabled = false;
              }
            });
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

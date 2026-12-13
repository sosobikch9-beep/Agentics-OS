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

function tile(label, value, tone = "violet", iconName = "layers", sub = "") {
  return `<div class="monitor-tile tone-${tone}">
    <span class="monitor-tile-icon">${icon(iconName)}</span>
    <span class="monitor-tile-value">${formatNumber(value)}</span>
    <span class="monitor-tile-label">${escapeHtml(label)}</span>
    ${sub ? `<span class="monitor-tile-sub">${escapeHtml(sub)}</span>` : ""}
  </div>`;
}

function splitList(value) {
  return String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function assessmentRow(item, canExecute) {
  return `<div class="platform-row">
    <div class="platform-row-main">
      <div class="platform-row-title">${escapeHtml(item.company_name)} <span class="muted">${escapeHtml(item.industry || "no industry")}</span></div>
      <div class="platform-row-sub">${formatNumber(item.problem_count || 0)} problems · completeness ${Math.round(Number(item.completeness || 0) * 100)}% · ${escapeHtml(timeAgo(item.created_at))}</div>
    </div>
    <div class="platform-row-side">
      ${badge(item.status || "draft", item.status || "draft")}
      ${
        canExecute
          ? `<button class="btn btn-ghost btn-xs" data-diagnose="${escapeHtml(item.id)}">Diagnose</button>
             <button class="btn btn-ghost btn-xs" data-architect="${escapeHtml(item.id)}">Architect</button>`
          : ""
      }
    </div>
  </div>`;
}

export async function renderBusiness(view, _params, ctx) {
  async function load() {
    try {
      const [summary, assessments, intelligence, categories] = await Promise.all([
        api.businessSummary().catch(() => ({})),
        api.businessAssessments().catch(() => ({ assessments: [] })),
        api.businessIntelligence().catch(() => null),
        api.businessCategories().catch(() => ({ categories: [] })),
      ]);
      if (!ctx.isActive()) return;

      const rows = Array.isArray(assessments?.assessments) ? assessments.assessments : [];
      const cats = Array.isArray(categories?.categories) ? categories.categories : [];
      const metrics = intelligence || {};
      const canWrite = can("business.write");
      const canExecute = can("business.execute");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Business solution engine",
          title: "Business Solutions",
          sub: "Assess operations, diagnose problems from supplied evidence and propose scoped solutions. Recommendations always require human approval.",
          actions: `${canWrite ? `<button class="btn btn-primary btn-sm" type="button" id="new-assessment">${icon("plus")}New assessment</button>` : ""}
            <button class="btn btn-secondary btn-sm" type="button" data-refresh>${icon("refresh")}Refresh</button>`,
        })}

        <div class="monitor-tiles">
          ${tile("Assessments", summary.assessments || rows.length, "violet", "layers")}
          ${tile("Problems found", summary.problems || 0, "amber", "alert")}
          ${tile("Recommendations", summary.recommendations || 0, "green", "check")}
          ${tile("Verified outcomes", metrics.outcomes?.verified || 0, "green", "shield", metrics.outcomes?.verification_rate == null ? "no outcomes yet" : `${Math.round(metrics.outcomes.verification_rate * 100)}% rate`)}
          ${tile("AI cost (recorded)", `$${((metrics.operational_cost_cents || 0) / 100).toFixed(2)}`, "slate", "chart", "usage-based only")}
        </div>

        <div class="cc-split">
          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">Assessments</div><div class="panel-sub">Problem counts are stored diagnoses, not estimates.</div></div>${badge("draft", `${formatNumber(rows.length)} total`)}</div>
            <div class="panel-body">
              ${
                rows.length
                  ? `<div class="platform-list">${rows.map((item) => assessmentRow(item, canExecute)).join("")}</div>`
                  : emptyState({
                      iconName: "layers",
                      title: "No assessments yet",
                      text: "Create an assessment with the customer's supplied goals, tools, processes and pain points.",
                    })
              }
            </div>
          </section>

          <section class="panel cc-panel">
            <div class="panel-head"><div><div class="panel-title">Solution categories</div><div class="panel-sub">A fixed taxonomy of operational problems and their integration footprint.</div></div></div>
            <div class="panel-body">
              <div class="platform-list">
                ${cats
                  .slice(0, 10)
                  .map(
                    (category) => `<div class="platform-row"><div class="platform-row-main">
                      <div class="platform-row-title">${escapeHtml(category.label)}</div>
                      <div class="platform-row-sub">${escapeHtml(
                        (category.integrations || []).join(", ") || "no integrations",
                      )} · effort ${escapeHtml(category.effort)} · impact ${escapeHtml(category.impact)}</div>
                    </div><div class="platform-row-side">${category.template_id ? badge("configured", category.template_id) : ""}</div></div>`,
                  )
                  .join("")}
              </div>
            </div>
          </section>
        </div>

        <div class="callout callout-info">${icon("info")}<div>Nothing is provisioned automatically. A recommendation is a proposal and every setup step still requires approval.</div></div>`;

      view.querySelector("[data-refresh]")?.addEventListener("click", load);
      view.querySelector("#new-assessment")?.addEventListener("click", () => {
        const dialog = openModal({
          title: "New business assessment",
          subtitle: "Only the information you enter is used; the engine never invents evidence.",
          body: `<div class="form-grid">
            <label class="field"><span>Company name</span><input id="assessment-company" maxlength="160" placeholder="Acme Ltd" /></label>
            <label class="field"><span>Industry</span><input id="assessment-industry" maxlength="120" placeholder="Professional services" /></label>
            <label class="field"><span>Company size</span><input id="assessment-size" maxlength="60" placeholder="10-50" /></label>
            <label class="field field-wide"><span>Goals (comma separated)</span><input id="assessment-goals" placeholder="reduce manual reporting, faster onboarding" /></label>
            <label class="field field-wide"><span>Tools (comma separated)</span><input id="assessment-tools" placeholder="HubSpot, Slack, Google Sheets" /></label>
            <label class="field field-wide"><span>Processes (comma separated)</span><input id="assessment-processes" placeholder="sales intake, onboarding, support" /></label>
            <label class="field field-wide"><span>Pain points (comma separated)</span><input id="assessment-pains" placeholder="duplicate data entry, missed follow-ups" /></label>
            <label class="field field-wide"><span>Notes</span><textarea id="assessment-notes" rows="3" maxlength="4000"></textarea></label>
          </div>`,
          footer: `<button class="btn btn-secondary" type="button" data-close>Cancel</button>
            <button class="btn btn-primary" type="button" id="save-assessment">Create assessment</button>`,
        });
        dialog.overlay.querySelector("#save-assessment")?.addEventListener("click", async (event) => {
          const button = event.currentTarget;
          const value = (id) => dialog.overlay.querySelector(`#${id}`)?.value?.trim() || "";
          if (!value("assessment-company")) {
            toast("Company name is required.", "error");
            return;
          }
          button.disabled = true;
          try {
            await api.createAssessment({
              company_name: value("assessment-company"),
              industry: value("assessment-industry"),
              company_size: value("assessment-size"),
              goals: splitList(value("assessment-goals")),
              tools: splitList(value("assessment-tools")),
              processes: splitList(value("assessment-processes")),
              pain_points: splitList(value("assessment-pains")),
              notes: value("assessment-notes"),
            });
            dialog.close();
            toast("Assessment created.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
            button.disabled = false;
          }
        });
      });
      view.querySelectorAll("[data-diagnose]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            const result = await api.diagnoseAssessment(button.dataset.diagnose);
            toast(`Diagnosis complete: ${formatNumber(result.problem_count)} problem(s) recorded.`, "success");
            await load();
          } catch (error) {
            toast(error.message, "error");
          }
        });
      });
      view.querySelectorAll("[data-architect]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            const result = await api.architectAssessment(button.dataset.architect);
            toast(`${formatNumber(result.count)} solution recommendation(s) proposed.`, "success");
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

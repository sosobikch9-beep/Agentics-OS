import { api } from "../api.js";
import { state } from "../store.js";
import { escapeHtml, formatDate, timeAgo } from "../utils.js";
import {
  agentInline,
  badge,
  emptyState,
  icon,
  markdownOutput,
  mountError,
  pageHead,
  priorityBadge,
  setButtonLoading,
  toast,
} from "../components/ui.js";

function taskAgent(task) {
  return {
    id: task.agent_id,
    name: task.agent_name || task.agent_id || "Unassigned",
    title: task.agent_title || "",
    color: task.agent_color || "#5b8cff",
  };
}

function taskCard(task, index) {
  const agent = taskAgent(task);
  const canRun = task.status === "pending" || task.status === "failed";
  const needsApprovalRequest =
    task.approval_required &&
    task.approval_status !== "approved" &&
    !task.approval_status &&
    task.status === "pending";
  let approval = "";
  if (task.approval_required && task.status !== "completed") {
    const rejected = task.approval_status === "rejected";
    const approved = task.approval_status === "approved";
    const tone = approved ? "callout-success" : rejected ? "callout-danger" : "callout-warn";
    const headline = approved
      ? "Approved by a human."
      : rejected
        ? "Rejected by a human; the task was cancelled."
        : "Human approval required.";
    const detail = approved || rejected
      ? task.approval_reason || ""
      : task.approval_reason || "This task affects the outside world and cannot run until approved.";
    approval = `<div class="callout ${tone} mt-12">${icon(
      approved ? "check" : rejected ? "alert" : "lock",
    )}<div><strong>${headline}</strong> ${escapeHtml(detail)}</div></div>`;
  }

  return `<article class="task-card" data-task-id="${escapeHtml(task.id)}">
    <div class="task-card-head" role="button" tabindex="0" aria-expanded="false">
      <span class="task-card-num">${String(index + 1).padStart(2, "0")}</span>
      <div class="task-card-main">
        <div class="task-card-title">${escapeHtml(task.title)}</div>
        <div class="task-card-meta">
          ${agentInline(agent)}
          <span>·</span>
          ${priorityBadge(task.priority)}
          ${task.approval_required ? `<span class="badge no-dot badge-approval">${icon("lock")} approval</span>` : ""}
        </div>
      </div>
      <div class="task-card-right">
        ${badge(task.status)}
        <span class="icon-btn icon-btn-sm" aria-hidden="true">${icon("chevronDown")}</span>
      </div>
    </div>
    <div class="task-card-body">
      <div class="task-card-desc">${escapeHtml(task.description || "No task brief was provided.")}</div>
      ${approval}
      ${task.error ? `<div class="task-error"><strong>Execution error:</strong> ${escapeHtml(task.error)}</div>` : ""}
      ${
        task.output
          ? `<div class="task-detail-label mt-16">Stored deliverable</div><div class="task-output">${markdownOutput(
              task.output,
            )}</div>`
          : ""
      }
      <div class="task-card-actions">
        ${
          canRun
            ? `<button class="btn btn-primary btn-sm" type="button" data-execute="${escapeHtml(task.id)}">${icon(
                "play",
              )}${needsApprovalRequest ? "Request approval" : "Execute task"}</button>`
            : ""
        }
        ${
          task.status === "waiting_approval" || (task.approval_required && task.status === "pending")
            ? `<a class="btn btn-outline btn-sm" href="#/approvals">${icon("approvals")}Approval Center</a>`
            : ""
        }
        <span class="muted" style="font-size:.68rem;align-self:center">Updated ${escapeHtml(
          timeAgo(task.updated_at),
        )}</span>
      </div>
    </div>
  </article>`;
}

function taskStack(objective) {
  if (!objective.tasks?.length) {
    return emptyState({
      iconName: "sparkles",
      title: "No execution plan yet",
      text: "Ask the CEO to decompose this objective into agent-assigned tasks. Planning does not execute anything.",
    });
  }
  return `<div class="task-stack">${objective.tasks.map(taskCard).join("")}</div>`;
}

function objectiveHead(objective) {
  const tasks = objective.tasks || [];
  const pending = tasks.filter((task) => task.status === "pending").length;
  const approvals = tasks.filter(
    (task) => task.approval_required && task.approval_status !== "approved" && task.status !== "completed",
  ).length;
  const planBadge =
    objective.plan_mode === "ai"
      ? `<span class="badge badge-ai no-dot">${icon("sparkles")} AI plan</span>`
      : objective.plan_mode
        ? `<span class="badge badge-local no-dot">${icon("cpu")} deterministic plan</span>`
        : "";

  return `<section class="panel panel-accent workspace-head">
    <div style="min-width:0">
      <div class="flex flex-wrap gap-8 mb-8">
        ${badge(objective.status)}
        ${planBadge}
        <span class="badge no-dot">${tasks.length} tasks</span>
        ${approvals ? `<span class="badge badge-approval no-dot">${icon("lock")}${approvals} gated</span>` : ""}
      </div>
      <h2 class="workspace-title">${escapeHtml(objective.title)}</h2>
      <p class="workspace-desc">${escapeHtml(objective.description || "No additional context was provided.")}</p>
      <div class="workspace-meta">
        <span class="muted" style="font-size:.7rem">Created ${escapeHtml(formatDate(objective.created_at))}</span>
        ${objective.reviewed_at ? `<span class="muted" style="font-size:.7rem">· Reviewed ${escapeHtml(formatDate(objective.reviewed_at))}</span>` : ""}
      </div>
    </div>
    <div class="workspace-actions">
      ${
        tasks.length === 0
          ? `<button class="btn btn-primary" type="button" id="plan-objective">${icon("sparkles")}Plan with CEO</button>`
          : ""
      }
      ${
        pending > 0
          ? `<button class="btn btn-primary" type="button" id="run-pending">${icon("play")}Run ${pending} pending</button>`
          : ""
      }
      ${
        tasks.length > 0
          ? `<button class="btn btn-secondary" type="button" id="delegate-objective">${icon("agents")}Delegate to executive</button>`
          : ""
      }
      ${
        tasks.length > 0
          ? `<button class="btn btn-secondary" type="button" id="generate-report">${icon("file")}Generate report</button>`
          : ""
      }
      ${
        tasks.length > 0
          ? `<a class="btn btn-ghost" href="#/tasks?objective=${encodeURIComponent(objective.id)}">${icon("tasks")}Task manager</a>`
          : ""
      }
      <a class="btn btn-ghost" href="#/executive?tab=projects">${icon("agents")}Executive projects</a>
    </div>
  </section>`;
}

function planPanel(objective) {
  if (!objective.plan_summary) return "";
  const fallback = objective.plan_mode !== "ai";
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">CEO plan rationale</div>
        <div class="panel-sub">Why the objective was decomposed this way.</div>
      </div>
      ${badge(objective.plan_mode === "ai" ? "planned" : "pending", objective.plan_mode === "ai" ? "AI planned" : "Fallback plan")}
    </div>
    <div class="panel-body">
      <div class="plan-summary">${escapeHtml(objective.plan_summary)}</div>
      ${
        fallback
          ? `<div class="callout callout-warn mt-12">${icon("alert")}<div><strong>This is a deterministic fallback plan.</strong> The local model was unavailable, disabled, or returned an invalid plan. The tasks are real, but no AI planning or execution has happened.</div></div>`
          : ""
      }
    </div>
  </section>`;
}

function reportPanel(objective) {
  const hasTasks = Boolean(objective.tasks?.length);
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Consolidated report</div>
        <div class="panel-sub">The CEO reviews stored task records — completed, failed, and pending are reported honestly.</div>
      </div>
      ${objective.report_mode ? badge(objective.report_mode === "ai" ? "planned" : "pending", objective.report_mode === "ai" ? "AI consolidated" : "Local compile") : ""}
    </div>
    <div class="panel-body">
      ${
        objective.report
          ? `${objective.report_mode === "local" ? `<div class="callout callout-info mb-12">${icon("file")}<div><strong>Compiled locally without AI.</strong> This report was generated deterministically from stored task records.</div></div>` : ""}
             <div class="report-content">${markdownOutput(objective.report)}</div>`
          : `<div class="report-empty">${
              hasTasks
                ? "No report has been generated yet. Use “Generate report” after executing tasks to consolidate the actual results."
                : "Plan and execute tasks first. A report can only summarize stored task results."
            }</div>`
      }
    </div>
  </section>`;
}

function workspace(objective, objectiveError) {
  if (!objective) {
    return `<section class="panel"><div class="panel-body">${emptyState({
      iconName: objectiveError ? "alert" : "target",
      title: objectiveError ? "Objective not found" : "Select an objective",
      text: objectiveError
        ? objectiveError.message
        : "Choose an objective from the list, or create a new one to have the CEO build a plan.",
    })}</div></section>`;
  }
  const waiting = (objective.tasks || []).filter((task) => task.status === "waiting_approval").length;
  return `<div class="workspace">
    ${objectiveHead(objective)}
    ${
      waiting
        ? `<div class="callout callout-warn">${icon("lock")}<div><strong>${waiting} task(s) are blocked by the approval gate.</strong> A human must approve the external action before execution. <a href="#/approvals">Open Approval Center</a>.</div></div>`
        : ""
    }
    ${planPanel(objective)}
    <section class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-title">Execution plan</div>
          <div class="panel-sub">Open a task to see its brief, stored deliverable, or error. Execute tasks individually or run all pending.</div>
        </div>
        <span class="badge no-dot">${(objective.tasks || []).filter((task) => task.status === "completed").length} / ${(
          objective.tasks || []
        ).length} completed</span>
      </div>
      <div class="panel-body">
        <div class="muted mb-12" style="font-size:.73rem;display:none" id="run-progress"></div>
        ${taskStack(objective)}
      </div>
    </section>
    ${reportPanel(objective)}
  </div>`;
}

export async function renderCeo(view, params, ctx) {
  async function load() {
    try {
      ctx.onRefresh(load);
      const list = await api.objectives({ limit: 60 });
      if (!ctx.isActive()) return;

      const objectives = list.objectives || [];
      let selectedId = params.get("objective");
      if (!selectedId && objectives.length) selectedId = objectives[0].id;

      let objective = null;
      let objectiveError = null;
      if (selectedId) {
        try {
          objective = await api.objective(selectedId);
        } catch (error) {
          if (error.status === 404) objectiveError = error;
          else throw error;
        }
      }
      if (!ctx.isActive()) return;

      const offline = state.llmStatus && !state.llmStatus.available;
      const objectiveOptions = objectives
        .map(
          (item) => `<button class="objective-pick ${item.id === selectedId ? "is-active" : ""}" type="button" data-select-objective="${escapeHtml(
            item.id,
          )}">
            <span class="objective-pick-top"><span class="truncate">${escapeHtml(item.title)}</span>${badge(item.status)}</span>
            <span class="objective-pick-sub">${item.task_count || 0} tasks · ${item.completed_count || 0} completed · ${escapeHtml(
              timeAgo(item.created_at),
            )}</span>
          </button>`,
        )
        .join("");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Executive office",
          title: "CEO Command Center",
          sub: "Astra turns objectives into delegated tasks. The CEO plans, agents execute, and every result is stored — nothing is marked complete without a real deliverable.",
          actions: `<button class="btn btn-secondary" type="button" id="focus-objective-form">${icon("plus")}New objective</button>`,
        })}

        <div class="command-layout">
          <aside class="command-side">
            <section class="panel" id="objective-form-panel">
              <div class="panel-head">
                <div>
                  <div class="panel-title">New objective</div>
                  <div class="panel-sub">State the outcome. The CEO builds the plan.</div>
                </div>
                ${icon("target", "muted")}
              </div>
              <div class="panel-body">
                <form id="objective-form" class="settings-form" autocomplete="off">
                  <div class="field">
                    <label for="objective-title">Objective</label>
                    <input id="objective-title" name="title" type="text" required minlength="3" maxlength="200" placeholder="e.g. Launch a paid pilot for the newsletter" />
                  </div>
                  <div class="field">
                    <label for="objective-description">Context & constraints</label>
                    <textarea id="objective-description" name="description" maxlength="5000" placeholder="Audience, budget, deadline, what success looks like, what must not happen…"></textarea>
                    <span class="help">More context produces a better plan. Do not include secrets or credentials.</span>
                  </div>
                  <label class="checkbox">
                    <input type="checkbox" name="use_ai" checked />
                    <span>Use the local model for planning
                      <span class="help" style="display:block">If Ollama is unavailable, a clearly labelled deterministic fallback plan is used instead.</span>
                    </span>
                  </label>
                  ${
                    offline
                      ? `<div class="callout callout-warn">${icon("alert")}<div><strong>Ollama is offline.</strong> Planning will use the deterministic fallback and execution will fail until the model is running. <a href="#/settings">Check settings</a>.</div></div>`
                      : ""
                  }
                  <button class="btn btn-primary btn-block" type="submit" id="create-objective-btn">${icon(
                    "sparkles",
                  )}Create & plan</button>
                  <div class="callout">${icon("shield")}<div>Creating and planning are safe internal actions. Execution of external actions always requires human approval.</div></div>
                </form>
              </div>
            </section>

            <section class="panel">
              <div class="panel-head">
                <div>
                  <div class="panel-title">Objectives</div>
                  <div class="panel-sub">${objectives.length} total</div>
                </div>
              </div>
              <div class="panel-body">
                ${
                  objectiveOptions
                    ? `<div class="objective-list">${objectiveOptions}</div>`
                    : emptyState({
                        iconName: "target",
                        title: "No objectives",
                        text: "Create the first objective using the form above.",
                      })
                }
              </div>
            </section>
          </aside>

          <div id="workspace-slot">${workspace(objective, objectiveError)}</div>
        </div>`;

      const form = view.querySelector("#objective-form");
      const titleInput = view.querySelector("#objective-title");
      const submitButton = view.querySelector("#create-objective-btn");
      const progress = view.querySelector("#run-progress");

      view.querySelector("#focus-objective-form")?.addEventListener("click", () => {
        titleInput?.focus();
        view.querySelector("#objective-form-panel")?.scrollIntoView({ behavior: "smooth", block: "start" });
      });

      view.querySelectorAll("[data-select-objective]").forEach((button) => {
        button.addEventListener("click", () => {
          location.hash = `#/ceo?objective=${encodeURIComponent(button.dataset.selectObjective)}`;
        });
      });

      form?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const formData = new FormData(form);
        const title = String(formData.get("title") || "").trim();
        const description = String(formData.get("description") || "").trim();
        const useAi = formData.get("use_ai") === "on";
        if (title.length < 3) {
          toast("Give the objective a title of at least 3 characters.", "error");
          titleInput?.focus();
          return;
        }
        setButtonLoading(submitButton, true);
        try {
          const created = await api.createObjective({ title, description });
          let warning = null;
          try {
            const planned = await api.planObjective(created.id, { use_ai: useAi });
            warning = planned.warning;
            toast(
              planned.plan_mode === "ai"
                ? `CEO planned ${planned.tasks.length} task(s) with the local model.`
                : `CEO created a deterministic fallback plan with ${planned.tasks.length} task(s).`,
              "success",
            );
          } catch (planError) {
            toast(`Objective created, but planning failed: ${planError.message}`, "error");
          }
          if (warning) toast(warning, "info", 6500);
          location.hash = `#/ceo?objective=${encodeURIComponent(created.id)}`;
        } catch (error) {
          toast(error.message, "error");
          setButtonLoading(submitButton, false);
        }
      });

      view.querySelectorAll(".task-card-head").forEach((head) => {
        const toggle = () => {
          const card = head.closest(".task-card");
          const open = card.classList.toggle("is-open");
          head.setAttribute("aria-expanded", open ? "true" : "false");
        };
        head.addEventListener("click", (event) => {
          if (event.target.closest("a,button")) return;
          toggle();
        });
        head.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            toggle();
          }
        });
      });

      view.querySelectorAll("[data-execute]").forEach((button) => {
        button.addEventListener("click", async () => {
          setButtonLoading(button, true);
          try {
            const result = await api.executeTask(button.dataset.execute);
            if (result.task.status === "completed") {
              toast(`Task completed. Output stored in company memory.`, "success");
            } else if (result.task.status === "waiting_approval") {
              toast(result.message, "info");
            } else {
              toast(result.task.error || result.message || "Task failed.", "error", 6500);
            }
            await load();
          } catch (error) {
            toast(error.message, "error");
            setButtonLoading(button, false);
          }
        });
      });

      view.querySelector("#plan-objective")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        setButtonLoading(button, true);
        try {
          const result = await api.planObjective(objective.id, { use_ai: true });
          toast(
            result.plan_mode === "ai"
              ? "CEO plan created with the local model. No tasks have been executed."
              : "Deterministic fallback plan created. No tasks have been executed.",
            "success",
          );
          if (result.warning) toast(result.warning, "info", 6500);
          await load();
        } catch (error) {
          toast(error.message, "error");
          setButtonLoading(button, false);
        }
      });

      view.querySelector("#generate-report")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        setButtonLoading(button, true);
        try {
          const result = await api.reportObjective(objective.id, { use_ai: true });
          toast(
            result.report_mode === "ai"
              ? "Consolidated report generated by the CEO."
              : "Consolidated report compiled locally from stored records.",
            "success",
          );
          if (result.warning) toast(result.warning, "info", 6500);
          await load();
        } catch (error) {
          toast(error.message, "error");
          setButtonLoading(button, false);
        }
      });

      view.querySelector("#delegate-objective")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        setButtonLoading(button, true);
        try {
          const result = await api.orchestrateObjective(objective.id, { use_ai: true });
          const departments = (result.departments || []).length;
          toast(
            `CEO delegated this objective to ${departments} department(s) across ${(result.tasks || []).length} task(s). No task was executed automatically.`,
            "success",
            7000,
          );
          if (result.warning) toast(result.warning, "info", 6500);
          const projectId = result.project?.id;
          if (projectId) {
            location.hash = `#/executive?tab=projects&project=${encodeURIComponent(projectId)}`;
          } else {
            await load();
          }
        } catch (error) {
          toast(error.message, "error", 7000);
          setButtonLoading(button, false);
        }
      });

      view.querySelector("#run-pending")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        const pendingTasks = (objective.tasks || []).filter((task) => task.status === "pending");
        if (!pendingTasks.length) {
          toast("There are no pending tasks to execute.", "info");
          return;
        }
        setButtonLoading(button, true);
        if (progress) {
          progress.style.display = "block";
          progress.textContent = `Starting ${pendingTasks.length} task(s) sequentially…`;
        }
        let completed = 0;
        let stopped = false;
        for (let index = 0; index < pendingTasks.length; index += 1) {
          if (!ctx.isActive()) return;
          const task = pendingTasks[index];
          if (progress) {
            progress.textContent = `Running ${index + 1} of ${pendingTasks.length}: ${task.title}`;
          }
          try {
            const result = await api.executeTask(task.id);
            if (result.task.status === "completed") {
              completed += 1;
            } else if (result.task.status === "waiting_approval") {
              toast(`“${task.title}” is waiting for human approval. Stopped the run.`, "info", 6000);
              stopped = true;
              break;
            } else {
              toast(`“${task.title}” failed: ${result.task.error || result.message}`, "error", 7000);
              stopped = true;
              break;
            }
          } catch (error) {
            toast(error.message, "error", 6500);
            stopped = true;
            break;
          }
        }
        if (!ctx.isActive()) return;
        if (progress) progress.style.display = "none";
        toast(
          completed
            ? `${completed} task(s) completed and stored.${stopped ? " The run stopped early." : ""}`
            : "No tasks completed.",
          completed ? "success" : "error",
        );
        await load();
      });
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

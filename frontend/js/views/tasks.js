import { api } from "../api.js";
import { loadAgents, state } from "../store.js";
import {
  debounce,
  escapeHtml,
  formatDate,
  humanizeEvent,
  timeAgo,
  truncate,
} from "../utils.js";
import {
  agentInline,
  badge,
  confirmDialog,
  emptyState,
  icon,
  loadingPanel,
  markdownOutput,
  mountError,
  openDrawer,
  openModal,
  pageHead,
  priorityBadge,
  setButtonLoading,
  toast,
} from "../components/ui.js";

const STATUS_OPTIONS = [
  ["", "All statuses"],
  ["pending", "Pending"],
  ["running", "Running"],
  ["waiting_approval", "Awaiting approval"],
  ["completed", "Completed"],
  ["failed", "Failed"],
  ["cancelled", "Cancelled"],
];

function taskAgent(task) {
  return {
    id: task.agent_id,
    name: task.agent_name || task.agent_id || "Unassigned",
    title: task.agent_title || "",
    color: task.agent_color || "#5b8cff",
  };
}

function filterTasks(tasks, filters) {
  const query = filters.q.trim().toLowerCase();
  return tasks.filter((task) => {
    if (filters.status && task.status !== filters.status) return false;
    if (filters.agent_id && task.agent_id !== filters.agent_id) return false;
    if (filters.objective_id && task.objective_id !== filters.objective_id) return false;
    if (!query) return true;
    const haystack = [
      task.title,
      task.description,
      task.agent_name,
      task.agent_id,
      task.objective_title,
      task.error,
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });
}

function taskRow(task) {
  return `<article class="task-row" data-task-id="${escapeHtml(task.id)}" role="button" tabindex="0" aria-label="Open task: ${escapeHtml(
    task.title,
  )}">
    <div style="min-width:0">
      <div class="task-row-title">${escapeHtml(task.title)}</div>
      <div class="task-row-meta">
        ${agentInline(taskAgent(task))}
        ${
          task.objective_title
            ? `<span class="muted truncate" style="max-width:26ch">${escapeHtml(task.objective_title)}</span>`
            : `<span class="muted">Standalone task</span>`
        }
        ${priorityBadge(task.priority)}
        ${task.approval_required ? `<span class="badge no-dot badge-approval">${icon("lock")} approval</span>` : ""}
      </div>
    </div>
    <div class="task-row-side">
      ${badge(task.status)}
      ${task.error ? `<span class="muted" title="${escapeHtml(task.error)}">${icon("alert")}</span>` : ""}
      <span class="icon-btn icon-btn-sm" aria-hidden="true">${icon("chevronRight")}</span>
    </div>
  </article>`;
}

function renderList(container, countEl, tasks, filters) {
  const filtered = filterTasks(tasks, filters);
  container.innerHTML = filtered.length
    ? filtered.map(taskRow).join("")
    : emptyState({
        iconName: "search",
        title: tasks.length ? "No matching tasks" : "No tasks yet",
        text: tasks.length
          ? "Adjust the search or filters to see other tasks."
          : "The CEO creates tasks when you plan an objective. You can also add a manual task.",
        action: `<button class="btn btn-secondary btn-sm" type="button" data-create-task>${icon("plus")}Create task</button>`,
      });
  if (countEl) {
    countEl.textContent = `${filtered.length} of ${tasks.length} task${tasks.length === 1 ? "" : "s"}`;
  }
  container.querySelector("[data-create-task]")?.addEventListener("click", () => {
    container.dispatchEvent(new CustomEvent("task-create", { bubbles: true }));
  });
}

async function openTaskDrawer(taskId, { onChanged } = {}) {
  const drawer = openDrawer({
    title: "Task detail",
    subtitle: "Loading stored task record…",
    body: loadingPanel("Loading task detail…"),
  });

  let task;
  try {
    task = await api.task(taskId);
  } catch (error) {
    drawer.bodyEl.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div>${escapeHtml(
      error.message,
    )}</div></div>`;
    toast(error.message, "error");
    return;
  }

  const titleEl = drawer.drawer.querySelector(".drawer-head h2");
  const subEl = drawer.drawer.querySelector(".drawer-sub");
  if (titleEl) titleEl.textContent = task.title;
  if (subEl) {
    subEl.textContent = `${task.agent_name || task.agent_id || "Unassigned"} · ${humanizeEvent(task.status)}`;
  }

  const approvals = (task.approvals || [])
    .map(
      (approval) => `<div class="history-row">
        <span class="timeline-mark ${approval.status === "approved" ? "is-green" : approval.status === "rejected" ? "is-rose" : "is-amber"}">${icon(
          approval.status === "approved" ? "check" : approval.status === "rejected" ? "x" : "clock",
        )}</span>
        <span class="history-main">
          <span class="history-title">${escapeHtml(approval.summary || "External action approval")}</span>
          <span class="history-sub">${escapeHtml(humanizeEvent(approval.status))} · requested ${escapeHtml(
            timeAgo(approval.created_at),
          )}${approval.decision_note ? ` · note: ${escapeHtml(truncate(approval.decision_note, 160))}` : ""}</span>
        </span>
        ${badge(approval.status)}
      </div>`,
    )
    .join("");

  const canRun = ["pending", "failed"].includes(task.status);
  const canCancel = ["pending", "waiting_approval", "failed"].includes(task.status);
  const canDelete = task.status !== "running";
  const needsApproval =
    task.approval_required && task.approval_status !== "approved" && task.status !== "completed";
  // A gated task has no approval record until execution is requested. Running it
  // creates the pending approval; it never calls the model before approval.
  const needsApprovalRequest = needsApproval && !task.approval_status && task.status === "pending";

  drawer.bodyEl.innerHTML = `
    <div class="task-detail-head">
      <div style="min-width:0;flex:1">
        <div class="task-detail-title">${escapeHtml(task.title)}</div>
        <div class="task-detail-meta">
          ${badge(task.status)}
          ${priorityBadge(task.priority)}
          ${task.approval_required ? `<span class="badge badge-approval no-dot">${icon("lock")} human gate</span>` : ""}
          <span class="badge no-dot mono">${escapeHtml(task.id.slice(0, 8))}</span>
        </div>
      </div>
    </div>

    <div class="kv mt-16">
      <dt>Agent</dt><dd>${escapeHtml(task.agent_name || task.agent_id || "Unassigned")}${
        task.agent_title ? ` · ${escapeHtml(task.agent_title)}` : ""
      }</dd>
      <dt>Objective</dt><dd>${
        task.objective_title
          ? `<a href="#/ceo?objective=${encodeURIComponent(task.objective_id)}">${escapeHtml(task.objective_title)}</a>`
          : "Standalone task"
      }</dd>
      <dt>Created</dt><dd>${escapeHtml(formatDate(task.created_at))}</dd>
      ${task.started_at ? `<dt>Started</dt><dd>${escapeHtml(formatDate(task.started_at))}</dd>` : ""}
      ${task.completed_at ? `<dt>Completed</dt><dd>${escapeHtml(formatDate(task.completed_at))}</dd>` : ""}
      <dt>Updated</dt><dd>${escapeHtml(timeAgo(task.updated_at))}</dd>
    </div>

    ${
      needsApproval
        ? `<div class="callout callout-warn mt-16">${icon("lock")}<div><strong>This task is blocked by the human approval gate.</strong> ${
            task.approval_status === "pending"
              ? "An approval is waiting in the Approval Center. Execution will not call the model until a human approves."
              : task.approval_status === "rejected"
                ? "A human rejected this external action, so the task was cancelled and cannot run. Create a new task if it is still needed."
                : task.status === "waiting_approval"
                  ? "A human decision is required. Execution will not call the model until the approval is granted."
                  : "Requesting approval creates a decision for a human in the Approval Center. The model is not called until it is approved."
          } <a href="#/approvals">Review approvals</a>.</div></div>`
        : task.approval_status === "approved"
          ? `<div class="callout callout-success mt-16">${icon("check")}<div><strong>External action approved by a human.</strong> The task may now run; the approval itself did not perform any external action.</div></div>`
          : ""
    }

    ${
      task.approval_reason
        ? `<div class="callout callout-info mt-12">${icon("shield")}<div><strong>Approval reason:</strong> ${escapeHtml(
            task.approval_reason,
          )}</div></div>`
        : ""
    }

    <div class="task-detail-section">
      <div class="task-detail-label">Task brief</div>
      <div class="task-detail-text">${escapeHtml(task.description || "No task brief was provided.")}</div>
    </div>

    ${
      task.error
        ? `<div class="task-detail-section">
            <div class="task-detail-label">Execution error</div>
            <div class="task-error">${escapeHtml(task.error)}</div>
          </div>`
        : ""
    }

    <div class="task-detail-section">
      <div class="task-detail-label">Stored deliverable</div>
      ${
        task.output
          ? `<div class="output-block">${markdownOutput(task.output)}</div>
             <div class="muted mt-8" style="font-size:.68rem">Completed outputs are automatically saved to Company Memory.</div>`
          : `<div class="report-empty">${
              task.status === "completed"
                ? "This task is marked completed, but no output is stored. That should not happen — verify the record."
                : "No deliverable yet. A task only receives output after a real model response is stored."
            }</div>`
      }
    </div>

    ${
      approvals
        ? `<div class="task-detail-section">
            <div class="task-detail-label">Approval history</div>
            <div class="list">${approvals}</div>
          </div>`
        : ""
    }

    <div class="task-detail-section">
      <div class="task-detail-label">Actions</div>
      <div class="flex flex-wrap gap-8">
        ${
          canRun
            ? `<button class="btn btn-primary btn-sm" type="button" data-run-task>${icon("play")}${
                needsApprovalRequest ? "Request approval" : "Execute task"
              }</button>`
            : ""
        }
        ${
          task.status === "waiting_approval"
            ? `<a class="btn btn-outline btn-sm" href="#/approvals">${icon("approvals")}Open Approval Center</a>`
            : ""
        }
        ${canCancel ? `<button class="btn btn-outline btn-sm" type="button" data-cancel-task>${icon("x")}Cancel task</button>` : ""}
        ${canDelete ? `<button class="btn btn-danger btn-sm" type="button" data-delete-task>${icon("trash")}Delete</button>` : ""}
      </div>
      <div class="callout mt-16">${icon("shield")}<div>Deleting a task removes its record permanently. Completed outputs already copied to Company Memory are not deleted.</div></div>
    </div>`;

  const runButton = drawer.bodyEl.querySelector("[data-run-task]");
  const cancelButton = drawer.bodyEl.querySelector("[data-cancel-task]");
  const deleteButton = drawer.bodyEl.querySelector("[data-delete-task]");

  runButton?.addEventListener("click", async () => {
    setButtonLoading(runButton, true);
    try {
      const result = await api.executeTask(task.id);
      if (result.task.status === "completed") {
        toast("Task completed. Output stored in company memory.", "success");
      } else if (result.task.status === "waiting_approval") {
        toast(result.message, "info", 6000);
      } else {
        toast(result.task.error || result.message || "Task failed.", "error", 7000);
      }
      drawer.close();
      await onChanged?.();
      await openTaskDrawer(task.id, { onChanged });
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(runButton, false);
    }
  });

  cancelButton?.addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "Cancel this task?",
      message: "<strong>The task will be marked cancelled.</strong> Any pending approval will be rejected. This cannot be undone, but you can create a new task later.",
      confirmLabel: "Cancel task",
      danger: true,
    });
    if (!ok) return;
    setButtonLoading(cancelButton, true);
    try {
      await api.cancelTask(task.id);
      toast("Task cancelled.", "success");
      drawer.close();
      await onChanged?.();
    } catch (error) {
      toast(error.message, "error");
      setButtonLoading(cancelButton, false);
    }
  });

  deleteButton?.addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "Delete this task?",
      message: "<strong>This permanently removes the task record.</strong> This cannot be undone. Company Memory entries created from this task are kept.",
      confirmLabel: "Delete permanently",
      danger: true,
    });
    if (!ok) return;
    setButtonLoading(deleteButton, true);
    try {
      await api.deleteTask(task.id);
      toast("Task deleted.", "success");
      drawer.close();
      await onChanged?.();
    } catch (error) {
      toast(error.message, "error");
      setButtonLoading(deleteButton, false);
    }
  });
}

function openCreateTaskModal({ objectives, onCreated }) {
  const agentOptions = state.agents
    .map((agent) => `<option value="${escapeHtml(agent.id)}">${escapeHtml(agent.name)} — ${escapeHtml(agent.title)}</option>`)
    .join("");
  const objectiveOptions = objectives
    .map(
      (objective) =>
        `<option value="${escapeHtml(objective.id)}">${escapeHtml(truncate(objective.title, 90))}</option>`,
    )
    .join("");

  const modal = openModal({
    title: "Create a task",
    subtitle: "Assign a concrete deliverable to one specialist agent.",
    size: "modal-lg",
    body: `<form id="manual-task-form" class="settings-form" autocomplete="off">
      <div class="field">
        <label for="manual-task-title">Task title</label>
        <input id="manual-task-title" name="title" type="text" required minlength="3" maxlength="200" placeholder="e.g. Draft the launch announcement" />
      </div>
      <div class="field">
        <label for="manual-task-description">Brief & acceptance criteria</label>
        <textarea id="manual-task-description" name="description" maxlength="5000" placeholder="What exactly should the agent produce? What does a good result look like?"></textarea>
        <span class="help">The agent receives the objective context, this brief, and relevant company memory.</span>
      </div>
      <div class="field-row cols-2">
        <div class="field">
          <label for="manual-task-agent">Assign to</label>
          <select id="manual-task-agent" name="agent_id" required>${agentOptions}</select>
        </div>
        <div class="field">
          <label for="manual-task-priority">Priority</label>
          <select id="manual-task-priority" name="priority">
            <option value="medium" selected>Medium</option>
            <option value="high">High</option>
            <option value="low">Low</option>
          </select>
        </div>
      </div>
      <div class="field">
        <label for="manual-task-objective">Objectives</label>
        <select id="manual-task-objective" name="objective_id">
          <option value="">Standalone task (no objective)</option>
          ${objectiveOptions}
        </select>
      </div>
      <label class="checkbox">
        <input type="checkbox" name="approval_required" />
        <span>Require human approval before execution
          <span class="help" style="display:block">External-action wording (publish, send, deploy, purchase…) also forces this gate automatically.</span>
        </span>
      </label>
      <div class="field">
        <label for="manual-task-approval-reason">Approval reason (optional)</label>
        <input id="manual-task-approval-reason" name="approval_reason" type="text" maxlength="500" placeholder="Why does this need a human decision?" />
      </div>
      <div class="callout">${icon("shield")}<div>Creating a task is an internal action. Executing it only produces a draft deliverable — no external action is performed by this system.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="submit" form="manual-task-form" id="manual-task-submit">${icon("plus")}Create task</button>`,
  });

  const form = modal.modal.querySelector("#manual-task-form");
  const submit = modal.modal.querySelector("#manual-task-submit");
  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const title = String(data.get("title") || "").trim();
    const description = String(data.get("description") || "").trim();
    const agentId = String(data.get("agent_id") || "");
    const objectiveId = String(data.get("objective_id") || "");
    const priority = String(data.get("priority") || "medium");
    const approvalRequired = data.get("approval_required") === "on";
    const approvalReason = String(data.get("approval_reason") || "").trim();

    if (title.length < 3) {
      toast("Give the task a title of at least 3 characters.", "error");
      return;
    }
    if (!agentId) {
      toast("Choose an agent to assign the task to.", "error");
      return;
    }

    setButtonLoading(submit, true);
    try {
      const created = await api.createTask({
        title,
        description,
        agent_id: agentId,
        objective_id: objectiveId || null,
        priority,
        approval_required: approvalRequired,
        approval_reason: approvalReason || null,
      });
      modal.close();
      toast(
        created.approval_required
          ? "Task created. It is gated by human approval before it can run."
          : "Task created and ready to execute.",
        "success",
      );
      await onCreated?.(created);
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(submit, false);
    }
  });
}

export async function renderTasks(view, params, ctx) {
  const initialTask = params.get("task");
  const filters = {
    q: params.get("q") || "",
    status: params.get("status") || "",
    agent_id: params.get("agent") || "",
    objective_id: params.get("objective") || "",
  };
  let tasks = [];
  let objectives = [];

  function syncHash() {
    const search = new URLSearchParams();
    Object.entries(filters).forEach(([key, value]) => {
      if (value) search.set(key, value);
    });
    const query = search.toString();
    // Filter state belongs in the hash so the router can restore it on reload.
    history.replaceState(null, "", `#/tasks${query ? `?${query}` : ""}`);
  }

  async function load() {
    try {
      ctx.onRefresh(load);
      const [, taskData, objectiveData] = await Promise.all([
        loadAgents(),
        api.tasks({ limit: 300 }),
        api.objectives({ limit: 200 }),
      ]);
      if (!ctx.isActive()) return;
      tasks = taskData.tasks || [];
      objectives = objectiveData.objectives || [];

      const agentOptions = state.agents
        .map(
          (agent) =>
            `<option value="${escapeHtml(agent.id)}" ${filters.agent_id === agent.id ? "selected" : ""}>${escapeHtml(
              agent.name,
            )}</option>`,
        )
        .join("");
      const objectiveOptions = objectives
        .map(
          (objective) =>
            `<option value="${escapeHtml(objective.id)}" ${
              filters.objective_id === objective.id ? "selected" : ""
            }>${escapeHtml(truncate(objective.title, 80))}</option>`,
        )
        .join("");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Work in progress",
          title: "Task manager",
          sub: "Every task is assigned to one specialist and records the real deliverable or the real failure. Execution is separate from planning.",
          actions: `<button class="btn btn-primary" type="button" id="create-task-btn">${icon("plus")}New task</button>`,
        })}

        <div class="callout callout-info mb-16">${icon("shield")}<div><strong>Execution is explicit.</strong> A task only becomes completed after a non-empty model response is stored. External actions stay blocked until a human approves them in the Approval Center.</div></div>

        <div class="toolbar">
          <label class="search">
            ${icon("search")}
            <input type="search" id="task-search" value="${escapeHtml(filters.q)}" placeholder="Search tasks, briefs, agents…" aria-label="Search tasks" />
          </label>
          <select id="task-status-filter" aria-label="Filter by status">
            ${STATUS_OPTIONS.map(
              ([value, label]) =>
                `<option value="${value}" ${filters.status === value ? "selected" : ""}>${escapeHtml(label)}</option>`,
            ).join("")}
          </select>
          <select id="task-agent-filter" aria-label="Filter by agent">
            <option value="">All agents</option>
            ${agentOptions}
          </select>
          <select id="task-objective-filter" aria-label="Filter by objective">
            <option value="">All objectives</option>
            ${objectiveOptions}
          </select>
          <span class="toolbar-spacer"></span>
          <span class="muted" style="font-size:.74rem" id="task-count">${tasks.length} tasks</span>
        </div>

        <section class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">Task queue</div>
              <div class="panel-sub">Open a task to inspect its brief, approval state, stored output, or failure reason.</div>
            </div>
            <button class="btn btn-secondary btn-sm" type="button" id="clear-task-filters">${icon("refresh")}Clear filters</button>
          </div>
          <div class="panel-body">
            <div id="task-list"></div>
          </div>
        </section>`;

      const list = view.querySelector("#task-list");
      const count = view.querySelector("#task-count");
      const searchInput = view.querySelector("#task-search");
      const statusSelect = view.querySelector("#task-status-filter");
      const agentSelect = view.querySelector("#task-agent-filter");
      const objectiveSelect = view.querySelector("#task-objective-filter");

      const redraw = () => renderList(list, count, tasks, filters);

      const onSearch = debounce((value) => {
        filters.q = value;
        syncHash();
        redraw();
      }, 180);

      searchInput?.addEventListener("input", (event) => onSearch(event.target.value));
      statusSelect?.addEventListener("change", (event) => {
        filters.status = event.target.value;
        syncHash();
        redraw();
      });
      agentSelect?.addEventListener("change", (event) => {
        filters.agent_id = event.target.value;
        syncHash();
        redraw();
      });
      objectiveSelect?.addEventListener("change", (event) => {
        filters.objective_id = event.target.value;
        syncHash();
        redraw();
      });

      view.querySelector("#clear-task-filters")?.addEventListener("click", () => {
        filters.q = "";
        filters.status = "";
        filters.agent_id = "";
        filters.objective_id = "";
        searchInput.value = "";
        statusSelect.value = "";
        agentSelect.value = "";
        objectiveSelect.value = "";
        syncHash();
        redraw();
      });

      view.querySelector("#create-task-btn")?.addEventListener("click", () => {
        openCreateTaskModal({
          objectives,
          onCreated: async (created) => {
            filters.q = "";
            filters.status = "";
            filters.agent_id = "";
            filters.objective_id = created.objective_id || "";
            syncHash();
            await load();
            await openTaskDrawer(created.id, { onChanged: load });
          },
        });
      });

      list.addEventListener("task-create", () => {
        openCreateTaskModal({
          objectives,
          onCreated: async (created) => {
            await load();
            await openTaskDrawer(created.id, { onChanged: load });
          },
        });
      });

      const openFromRow = (row) => {
        if (!row) return;
        openTaskDrawer(row.dataset.taskId, { onChanged: load });
      };

      list.addEventListener("click", (event) => {
        const row = event.target.closest("[data-task-id]");
        if (!row) return;
        openFromRow(row);
      });

      list.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        const row = event.target.closest("[data-task-id]");
        if (!row) return;
        event.preventDefault();
        openFromRow(row);
      });

      redraw();
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();

  if (initialTask && ctx.isActive()) {
    openTaskDrawer(initialTask, { onChanged: load });
  }
}

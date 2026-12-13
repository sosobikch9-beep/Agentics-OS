import { api } from "../api.js";
import { can, loadAgents, state } from "../store.js";
import { escapeHtml, formatDate, timeAgo } from "../utils.js";
import {
  agentInline,
  badge,
  emptyState,
  icon,
  markdownOutput,
  mountError,
  openDrawer,
  openModal,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

function labelize(value) {
  return String(value || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function tabs(active) {
  const items = [
    ["departments", "Departments"],
    ["projects", "Projects"],
    ["messages", "Communication"],
  ];
  return `<div class="tabs" role="tablist" aria-label="Executive team views">${items
    .map(
      ([key, label]) =>
        `<button class="tab ${active === key ? "is-active" : ""}" type="button" data-exec-tab="${key}" role="tab" aria-selected="${
          active === key
        }">${label}</button>`,
    )
    .join("")}</div>`;
}

/* ------------------------------------------------------------------ */
/* Departments                                                        */
/* ------------------------------------------------------------------ */

function departmentCard(department) {
  const agentDetails = department.agent_details || [];
  return `<article class="department-card" data-department="${escapeHtml(department.id)}" tabindex="0" role="button">
    <div class="department-card-top">
      <span class="department-mark" style="--dept-color:${escapeHtml(department.color || "#6C8CFF")}">${icon("agents")}</span>
      <div class="department-card-heading">
        <div class="department-card-name">${escapeHtml(department.name)}</div>
        <div class="department-card-desc">${escapeHtml(department.description)}</div>
      </div>
    </div>
    <div class="department-card-agents">
      ${agentDetails.map((agent) => agentInline(agent)).join("")}
    </div>
    <div class="department-card-stats">
      <span class="chip">${department.task_count || 0} tasks</span>
      <span class="chip">${department.completed_count || 0} done</span>
      <span class="chip">${department.report_count || 0} reports</span>
    </div>
    <div class="flex flex-wrap gap-6 mt-12">${(department.powers || [])
      .slice(0, 5)
      .map((power) => `<span class="chip chip-muted">${escapeHtml(power)}</span>`)
      .join("")}</div>
  </article>`;
}

async function openDepartmentDrawer(departmentId) {
  try {
    const detail = await api.department(departmentId);
    const department = detail.department;
    const performance = detail.performance || {};
    const tasks = detail.tasks || [];
    const reports = detail.reports || [];

    const panel = openDrawer({
      title: department.name,
      subtitle: department.description,
      body: `<div class="agent-drawer-section">
        <div class="agent-drawer-section-title">Instructions</div>
        <p class="muted">${escapeHtml(department.instructions || "No instructions recorded.")}</p>
        <div class="kv mt-12">
          <div><span>Head agent</span><strong>${escapeHtml(department.head_agent_id)}</strong></div>
          <div><span>Completion rate</span><strong>${performance.completion_rate ?? 0}%</strong></div>
          <div><span>Total tasks</span><strong>${performance.total_tasks ?? 0}</strong></div>
          <div><span>Reports</span><strong>${performance.report_count ?? 0}</strong></div>
        </div>
        <div class="task-detail-label mt-16">Permissions</div>
        <div class="flex flex-wrap gap-6">${(department.permissions || []).map((permission) => `<span class="chip chip-muted">${escapeHtml(permission)}</span>`).join("") || `<span class="muted">—</span>`}</div>
      </div>
      <div class="agent-drawer-section">
        <div class="agent-drawer-section-title">Agents</div>
        ${(department.agent_details || []).map((agent) => agentInline(agent)).join("") || `<span class="muted">No agents.</span>`}
      </div>
      <div class="agent-drawer-section">
        <div class="agent-drawer-section-title">Task history</div>
        ${
          tasks.length
            ? `<div class="list">${tasks
                .slice(0, 20)
                .map(
                  (task) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(task.title)}</span><span class="list-sub">${escapeHtml(labelize(task.priority))} · ${escapeHtml(timeAgo(task.updated_at))}</span></span>${badge(task.status)}</div>`,
                )
                .join("")}</div>`
            : `<span class="muted">No task history yet.</span>`
        }
      </div>
      <div class="agent-drawer-section">
        <div class="agent-drawer-section-title">Reports</div>
        ${
          reports.length
            ? reports
                .map(
                  (report) => `<div class="callout callout-info mt-8">${icon("file")}<div><strong>${escapeHtml(report.report_mode || "stored")} report</strong> · ${escapeHtml(timeAgo(report.created_at))}</div></div>`,
                )
                .join("")
            : `<span class="muted">No department reports yet.</span>`
        }
      </div>`,
    });
    return panel;
  } catch (error) {
    toast(error.message, "error");
    return null;
  }
}

/* ------------------------------------------------------------------ */
/* Projects                                                           */
/* ------------------------------------------------------------------ */

function projectTaskRow(task) {
  const agent = {
    id: task.agent_id,
    name: task.agent_name || task.agent_id,
    title: task.agent_title || "",
    color: task.agent_color || "#5b8cff",
  };
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(task.title)}</span>
      <span class="list-sub">${escapeHtml(agent.name)} · ${escapeHtml(labelize(task.priority))}${task.error ? ` · ${escapeHtml(task.error)}` : ""}</span>
    </span>
    ${badge(task.status)}
  </div>`;
}

function projectDetail(project) {
  const editable = can("project.write");
  const runner = can("task.execute");
  const reviewer = can("report.generate");
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">${escapeHtml(project.title)}</div>
        <div class="panel-sub">${escapeHtml(project.description || "No project brief.")}</div>
      </div>
      ${badge(project.status)}
    </div>
    <div class="panel-body">
      <div class="kv mb-12">
        <div><span>Owner</span><strong>${escapeHtml(project.owner_agent_id || "ceo")}</strong></div>
        <div><span>Plan mode</span><strong>${escapeHtml(project.plan_mode || "—")}</strong></div>
        <div><span>Tasks</span><strong>${(project.tasks || []).length}</strong></div>
        <div><span>Reports</span><strong>${(project.reports || []).length}</strong></div>
        <div><span>Objective</span><strong>${project.objective_id ? `<a href="#/ceo?objective=${encodeURIComponent(project.objective_id)}">${escapeHtml(project.objective_id)}</a>` : "—"}</strong></div>
        <div><span>Created</span><strong>${escapeHtml(formatDate(project.created_at))}</strong></div>
      </div>
      <div class="form-actions spread mb-12">
        <div class="flex flex-wrap gap-8">
          ${runner ? `<button class="btn btn-primary btn-sm" type="button" id="run-project">${icon("play")}Run project</button>` : ""}
          ${reviewer ? `<button class="btn btn-secondary btn-sm" type="button" id="review-project">${icon("file")}Review &amp; report</button>` : ""}
        </div>
        ${
          editable
            ? `<select id="project-status" style="max-width:190px">
                ${["new", "delegated", "active", "awaiting_approval", "review", "reviewed", "cancelled"]
                  .map((status) => `<option value="${status}" ${status === project.status ? "selected" : ""}>${escapeHtml(labelize(status))}</option>`)
                  .join("")}
              </select>`
            : ""
        }
      </div>
      <div class="task-detail-label">Tasks</div>
      ${
        (project.tasks || []).length
          ? `<div class="list">${project.tasks.map(projectTaskRow).join("")}</div>`
          : `<div class="muted">No tasks. Use “Delegate” from a planned objective to populate this project.</div>`
      }
      ${
        (project.reports || []).length
          ? `<div class="task-detail-label mt-16">Department reports</div>${project.reports
              .map(
                (report) => `<div class="callout callout-info mt-8">${icon("file")}<div><strong>${escapeHtml(report.department_id)}</strong> · ${escapeHtml(report.report_mode)} · ${escapeHtml(timeAgo(report.created_at))}</div></div>`,
              )
              .join("")}`
          : ""
      }
      ${
        project.final_report
          ? `<div class="task-detail-label mt-16">Final CEO report</div>${markdownOutput(project.final_report)}`
          : ""
      }
    </div>
  </section>`;
}

function openProjectModal(reload, objectives) {
  const options = (objectives || [])
    .map((objective) => `<option value="${escapeHtml(objective.id)}">${escapeHtml(objective.title)}</option>`)
    .join("");
  const modal = openModal({
    title: "Create an executive project",
    subtitle: "Projects coordinate departmental work. They do not send messages or deploy anything.",
    body: `<form id="project-form" class="settings-form">
      <div class="field"><label for="project-title">Title</label><input id="project-title" name="title" type="text" required minlength="3" maxlength="200" placeholder="Launch the pilot" /></div>
      <div class="field"><label for="project-description">Brief</label><textarea id="project-description" name="description" maxlength="5000" placeholder="Scope, constraints, and definition of done"></textarea></div>
      <div class="field"><label for="project-objective">Linked objective (optional)</label><select id="project-objective" name="objective_id"><option value="">None</option>${options}</select></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="save-project">${icon("plus")}Create project</button>`,
  });
  modal.modal.querySelector("#save-project").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const form = modal.modal.querySelector("#project-form");
    const data = new FormData(form);
    const title = String(data.get("title") || "").trim();
    if (title.length < 3) {
      toast("Give the project a title.", "error");
      return;
    }
    const body = { title, description: String(data.get("description") || "").trim() };
    const objectiveId = String(data.get("objective_id") || "");
    if (objectiveId) body.objective_id = objectiveId;
    setButtonLoading(button, true);
    try {
      const project = await api.createProject(body);
      toast("Project created.", "success");
      modal.close();
      location.hash = `#/executive?tab=projects&project=${encodeURIComponent(project.id)}`;
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

/* ------------------------------------------------------------------ */
/* Communication                                                      */
/* ------------------------------------------------------------------ */

function openMessageModal(reload, departments, agents) {
  const recipients = [
    ...departments.map(
      (department) => `<option value="dept:${department.id}">Department · ${escapeHtml(department.name)}</option>`,
    ),
    ...agents.map((agent) => `<option value="agent:${agent.id}">Agent · ${escapeHtml(agent.name)}</option>`),
  ].join("");
  const modal = openModal({
    title: "Send an internal message",
    subtitle: "Messages are stored inside this workspace. Nothing is emailed or sent externally.",
    body: `<form id="message-form" class="settings-form">
      <div class="field"><label for="message-to">Recipient</label><select id="message-to" name="to">${recipients}</select></div>
      <div class="field"><label for="message-subject">Subject</label><input id="message-subject" name="subject" type="text" required minlength="2" maxlength="200" /></div>
      <div class="field"><label for="message-body">Body</label><textarea id="message-body" name="body" required maxlength="20000" style="min-height:160px"></textarea></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="send-message">${icon("send")}Store message</button>`,
  });
  modal.modal.querySelector("#send-message").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const form = modal.modal.querySelector("#message-form");
    const data = new FormData(form);
    const target = String(data.get("to") || "");
    const [kind, value] = target.split(":");
    const body = {
      from_agent_id: "ceo",
      subject: String(data.get("subject") || "").trim(),
      body: String(data.get("body") || "").trim(),
    };
    if (kind === "dept") body.to_department_id = value;
    else body.to_agent_id = value;
    setButtonLoading(button, true);
    try {
      await api.sendMessage(body);
      toast("Message stored in the workspace.", "success");
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

/* ------------------------------------------------------------------ */
/* Main render                                                        */
/* ------------------------------------------------------------------ */

export async function renderExecutive(view, params, ctx) {
  const tab = ["departments", "projects", "messages"].includes(params.get("tab"))
    ? params.get("tab")
    : "departments";
  const selectedProjectId = params.get("project") || null;

  async function load() {
    try {
      ctx.onRefresh(load);
      const departments = (await api.departments()).departments || [];
      let projects = [];
      let selectedProject = null;
      let objectives = [];
      let messages = [];
      let agents = state.agents;

      if (tab === "projects") {
        projects = (await api.projects()).projects || [];
        if (selectedProjectId) {
          try {
            selectedProject = await api.project(selectedProjectId);
          } catch {
            selectedProject = null;
          }
        }
        objectives = (await api.objectives({ limit: 60 })).objectives || [];
      }
      if (tab === "messages") {
        messages = (await api.messages({ limit: 200 })).messages || [];
      }
      if (tab === "messages" || tab === "departments") {
        agents = await loadAgents();
      }
      if (!ctx.isActive()) return;

      const write = can("project.write");
      let content = "";
      if (tab === "departments") {
        content = `<div class="department-grid">${departments.map(departmentCard).join("")}</div>`;
      } else if (tab === "projects") {
        content = `<div class="grid-2">
          <section class="panel">
            <div class="panel-head">
              <div><div class="panel-title">Projects</div><div class="panel-sub">${projects.length} total</div></div>
              ${write ? `<button class="btn btn-secondary btn-sm" type="button" id="new-project">${icon("plus")}New</button>` : ""}
            </div>
            <div class="panel-body">
              ${
                projects.length
                  ? `<div class="list">${projects
                      .map(
                        (project) => `<button class="list-row ${project.id === selectedProjectId ? "is-active" : ""}" type="button" data-project="${escapeHtml(project.id)}">
                          <span class="list-main">
                            <span class="list-title">${escapeHtml(project.title)}</span>
                            <span class="list-sub">${project.task_count || 0} tasks · ${project.report_count || 0} reports · ${escapeHtml(timeAgo(project.created_at))}</span>
                          </span>
                          ${badge(project.status)}
                        </button>`,
                      )
                      .join("")}</div>`
                  : emptyState({
                      iconName: "tasks",
                      title: "No projects",
                      text: "Create a project or delegate a planned objective from the CEO Command Center.",
                    })
              }
            </div>
          </section>
          <div>${
            selectedProject
              ? projectDetail(selectedProject)
              : `<section class="panel"><div class="panel-body">${emptyState({ iconName: "tasks", title: "Select a project", text: "Choose a project to run it, review it, and read its stored reports." })}</div></section>`
          }</div>
        </div>`;
      } else {
        content = `<section class="panel">
          <div class="panel-head">
            <div><div class="panel-title">Department communication</div><div class="panel-sub">${messages.length} internal message(s). Nothing leaves the workspace.</div></div>
            ${write ? `<button class="btn btn-secondary btn-sm" type="button" id="new-message">${icon("send")}Compose</button>` : ""}
          </div>
          <div class="panel-body">
            ${
              messages.length
                ? `<div class="list">${messages
                    .map(
                      (message) => `<div class="list-row">
                        <span class="list-main">
                          <span class="list-title">${escapeHtml(message.subject)} ${message.read_at ? "" : `<span class="chip chip-amber">unread</span>`}</span>
                          <span class="list-sub">${escapeHtml(message.from_agent_id)} → ${escapeHtml(message.to_department_id || message.to_agent_id || "team")} · ${escapeHtml(timeAgo(message.created_at))}</span>
                          <span class="muted" style="font-size:.76rem;display:block;margin-top:6px">${escapeHtml(String(message.body || "").slice(0, 240))}</span>
                        </span>
                      </div>`,
                    )
                    .join("")}</div>`
                : emptyState({
                    iconName: "send",
                    title: "No messages",
                    text: "Compose an internal message to a department or agent.",
                  })
            }
          </div>
        </section>`;
      }

      view.innerHTML = `
        ${pageHead({
          eyebrow: "AI executive team",
          title: "Executive Team",
          sub: "The CEO delegates to CTO, COO, CFO, CMO, CRO and Research. Departments share instructions, permissions, task history and stored reports.",
        })}
        <div class="flex flex-wrap gap-12 mb-16">${tabs(tab)}</div>
        ${content}`;

      /* Tabs */
      view.querySelectorAll("[data-exec-tab]").forEach((button) => {
        button.addEventListener("click", () => {
          location.hash = `#/executive?tab=${button.dataset.execTab}`;
        });
      });

      /* Departments */
      view.querySelectorAll("[data-department]").forEach((card) => {
        const open = () => openDepartmentDrawer(card.dataset.department);
        card.addEventListener("click", open);
        card.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            open();
          }
        });
      });

      /* Projects */
      view.querySelector("#new-project")?.addEventListener("click", () =>
        openProjectModal(load, objectives),
      );
      view.querySelectorAll("[data-project]").forEach((button) => {
        button.addEventListener("click", () => {
          location.hash = `#/executive?tab=projects&project=${encodeURIComponent(button.dataset.project)}`;
        });
      });
      view.querySelector("#run-project")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        setButtonLoading(button, true);
        try {
          const result = await api.runProject(selectedProjectId);
          const counts = result.counts || {};
          const parts = Object.entries(counts)
            .map(([status, count]) => `${count} ${labelize(status).toLowerCase()}`)
            .join(", ");
          toast(
            parts
              ? `Project run stored: ${parts}.`
              : "Project run finished. Check task rows for stored results.",
            "success",
            6500,
          );
          await load();
        } catch (error) {
          toast(error.message, "error", 7000);
          setButtonLoading(button, false);
        }
      });
      view.querySelector("#review-project")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        setButtonLoading(button, true);
        try {
          const result = await api.reviewProject(selectedProjectId, { use_ai: true });
          toast(
            result.report_mode === "ai"
              ? "Final report generated by the CEO."
              : "Final report compiled locally from stored records.",
            "success",
            6000,
          );
          await load();
        } catch (error) {
          toast(error.message, "error", 7000);
          setButtonLoading(button, false);
        }
      });
      view.querySelector("#project-status")?.addEventListener("change", async (event) => {
        try {
          await api.updateProject(selectedProjectId, { status: event.target.value });
          toast("Project status updated.", "success", 2200);
          await load();
        } catch (error) {
          toast(error.message, "error");
        }
      });

      /* Messages */
      view.querySelector("#new-message")?.addEventListener("click", () =>
        openMessageModal(load, departments, agents || []),
      );
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

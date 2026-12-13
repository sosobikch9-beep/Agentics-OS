import { api } from "../api.js";
import { loadAgents, state } from "../store.js";
import { escapeHtml, timeAgo } from "../utils.js";
import {
  avatar,
  badge,
  emptyState,
  icon,
  loadingPanel,
  mountError,
  openDrawer,
  pageHead,
  toast,
} from "../components/ui.js";

function agentCard(agent) {
  return `<button class="agent-card" type="button" data-agent-id="${escapeHtml(agent.id)}" style="--agent-color:${escapeHtml(
    agent.color,
  )}">
    <div class="agent-card-top">
      ${avatar({ name: agent.name, color: agent.color }, "lg")}
      <div style="min-width:0;flex:1">
        <div class="flex items-center justify-between gap-8">
          <h3 class="truncate">${escapeHtml(agent.name)}</h3>
          ${badge(agent.status === "active" ? "completed" : "cancelled", agent.status || "active")}
        </div>
        <div class="agent-card-role">${escapeHtml(agent.title)}</div>
      </div>
    </div>
    <p class="agent-card-desc clamp-3">${escapeHtml(agent.description)}</p>
    <div class="agent-card-stats">
      <span class="agent-stat"><b>${agent.active_count || 0}</b><span>active</span></span>
      <span class="agent-stat"><b>${agent.completed_count || 0}</b><span>completed</span></span>
      <span class="agent-stat"><b>${agent.task_count || 0}</b><span>total</span></span>
    </div>
  </button>`;
}

function renderGrid(container, agents, countEl) {
  if (!agents.length) {
    container.innerHTML = `<div style="grid-column:1/-1">${emptyState({
      iconName: "search",
      title: "No matching agents",
      text: "Try a different name, role, or responsibility.",
    })}</div>`;
  } else {
    container.innerHTML = agents.map(agentCard).join("");
  }
  if (countEl) countEl.textContent = `${agents.length} of ${state.agents.length} agents`;
}

async function openAgentDrawer(id) {
  let agent = state.agents.find((item) => item.id === id);
  const drawer = openDrawer({
    title: agent?.name || "Agent",
    subtitle: agent?.title || "Loading profile",
    body: loadingPanel("Loading agent profile…"),
  });

  try {
    const detail = await api.agent(id);
    agent = detail;
    drawer.bodyEl.innerHTML = `
      <div class="agent-profile" style="--agent-color:${escapeHtml(detail.color)}">
        ${avatar({ name: detail.name, color: detail.color }, "xl")}
        <div style="min-width:0">
          <div class="agent-profile-name">${escapeHtml(detail.name)}</div>
          <div class="agent-profile-role">${escapeHtml(detail.title)} · <span class="mono">${escapeHtml(
            detail.id,
          )}</span></div>
          <div class="agent-profile-tags">
            ${badge(detail.status === "active" ? "completed" : "cancelled", `Status: ${detail.status}`)}
            <span class="badge no-dot">${detail.stats.total} tasks</span>
            <span class="badge no-dot">${detail.stats.completed} completed</span>
          </div>
        </div>
      </div>

      <p class="agent-desc">${escapeHtml(detail.description)}</p>

      <div class="agent-drawer-section">
        <div class="section-label mb-8">Responsibilities</div>
        <ul class="responsibility-list" style="--agent-color:${escapeHtml(detail.color)}">
          ${(detail.responsibilities || []).map((item) => `<li>${escapeHtml(item)}</li>`).join("")}
        </ul>
      </div>

      <div class="agent-drawer-section">
        <div class="section-label mb-8">Recent tasks</div>
        ${
          detail.recent_tasks?.length
            ? detail.recent_tasks
                .map(
                  (task) => `<a class="list-row is-link" href="#/tasks?task=${encodeURIComponent(task.id)}" style="padding:10px 0">
                    <span class="timeline-mark" style="width:26px;height:26px;border-radius:8px">${icon("tasks")}</span>
                    <span class="list-main">
                      <span class="list-title">${escapeHtml(task.title)}</span>
                      <span class="list-sub">${escapeHtml(task.objective_title || "Standalone task")} · ${escapeHtml(
                        timeAgo(task.created_at),
                      )}</span>
                    </span>
                    ${badge(task.status)}
                  </a>`,
                )
                .join("")
            : `<div class="muted" style="font-size:.78rem">No tasks assigned yet.</div>`
        }
      </div>

      <div class="agent-drawer-section">
        <details>
          <summary class="section-label" style="cursor:pointer">System instructions</summary>
          <div class="prompt-box">${escapeHtml(detail.system_prompt)}</div>
        </details>
      </div>

      <div class="callout callout-info mt-24">${icon("lock")}<div>Agents only produce drafts and analysis. Any external action must pass the human approval gate before execution.</div></div>`;
  } catch (error) {
    drawer.bodyEl.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div>${escapeHtml(
      error.message,
    )}</div></div>`;
    toast(error.message, "error");
  }
}

export async function renderAgents(view, _params, ctx) {
  async function load() {
    try {
      ctx.onRefresh(load);
      const agents = await loadAgents({ force: true });
      if (!ctx.isActive()) return;
      view.innerHTML = `
        ${pageHead({
          eyebrow: "Company roster",
          title: "Agent directory",
          sub: "Specialist definitions are loaded from versioned JSON files and seeded into the database. Click an agent to inspect its mandate and instructions.",
          actions: `<a class="btn btn-secondary" href="#/ceo">${icon("ceo")}Assign work via CEO</a>`,
        })}

        <div class="toolbar">
          <label class="search">
            ${icon("search")}
            <input type="search" id="agent-search" placeholder="Search name, role, responsibility…" aria-label="Search agents" />
          </label>
          <span class="toolbar-spacer"></span>
          <span class="muted" style="font-size:.74rem" id="agent-count">${agents.length} agents</span>
        </div>

        <div class="agent-grid" id="agent-grid"></div>`;

      const grid = view.querySelector("#agent-grid");
      const count = view.querySelector("#agent-count");
      renderGrid(grid, agents, count);

      view.querySelector("#agent-search").addEventListener("input", (event) => {
        const query = event.target.value.trim().toLowerCase();
        const filtered = agents.filter((agent) => {
          const haystack = [
            agent.name,
            agent.title,
            agent.description,
            ...(agent.responsibilities || []),
          ]
            .join(" ")
            .toLowerCase();
          return haystack.includes(query);
        });
        renderGrid(grid, filtered, count);
      });

      grid.addEventListener("click", (event) => {
        const card = event.target.closest("[data-agent-id]");
        if (!card) return;
        openAgentDrawer(card.dataset.agentId);
      });
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

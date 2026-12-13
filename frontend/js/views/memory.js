import { api } from "../api.js";
import { loadAgents, state } from "../store.js";
import { debounce, escapeHtml, formatDate, timeAgo } from "../utils.js";
import {
  badge,
  confirmDialog,
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

function memoryCard(memory) {
  const long = (memory.content || "").length > 280;
  const source = memory.source || "";
  const taskId = source.startsWith("task:") ? source.slice(5) : null;
  return `<article class="memory-card" data-memory-id="${escapeHtml(memory.id)}">
    <div class="memory-card-top">
      <div style="min-width:0">
        <div class="memory-title">${escapeHtml(memory.title)}</div>
        <div class="memory-meta">
          <span class="badge no-dot">${escapeHtml(memory.category || "general")}</span>
          ${memory.agent_name ? `<span>${escapeHtml(memory.agent_name)}</span><span>·</span>` : ""}
          <span title="${escapeHtml(formatDate(memory.created_at))}">${escapeHtml(timeAgo(memory.created_at))}</span>
          ${
            taskId
              ? `<span>·</span><a href="#/tasks?task=${encodeURIComponent(taskId)}">source task</a>`
              : source
                ? `<span>·</span><span class="truncate" style="max-width:22ch">${escapeHtml(source)}</span>`
                : ""
          }
        </div>
      </div>
      <button class="icon-btn icon-btn-sm" type="button" data-delete-memory="${escapeHtml(
        memory.id,
      )}" title="Delete memory" aria-label="Delete memory">${icon("trash")}</button>
    </div>
    <div class="memory-content">${escapeHtml(memory.content)}</div>
    <div class="memory-card-actions">
      <span class="muted mono" style="font-size:.66rem">${escapeHtml(memory.id.slice(0, 8))}</span>
      ${
        long
          ? `<button class="btn btn-ghost btn-xs" type="button" data-toggle-memory>${icon("chevronDown")}Show full content</button>`
          : ""
      }
    </div>
  </article>`;
}

function renderGrid(container, memories, filters) {
  const query = filters.q.trim().toLowerCase();
  const filtered = memories.filter((memory) => {
    if (filters.category && memory.category !== filters.category) return false;
    if (!query) return true;
    const haystack = [memory.title, memory.content, memory.category, memory.agent_name, memory.source]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });

  container.innerHTML = filtered.length
    ? filtered.map(memoryCard).join("")
    : emptyState({
        iconName: "memory",
        title: memories.length ? "No matching memories" : "Company memory is empty",
        text: memories.length
          ? "Try a different search term or category."
          : "Completed task outputs are saved here automatically. You can also add durable context manually.",
        action: `<button class="btn btn-secondary btn-sm" type="button" data-add-memory>${icon("plus")}Add memory</button>`,
      });
  return filtered.length;
}

function openAddMemory({ onCreated } = {}) {
  const agentOptions = state.agents
    .map((agent) => `<option value="${escapeHtml(agent.id)}">${escapeHtml(agent.name)}</option>`)
    .join("");

  const modal = openModal({
    title: "Add company memory",
    subtitle: "Durable context the agents can reference in future work.",
    size: "modal-lg",
    body: `<form id="memory-form" class="settings-form" autocomplete="off">
      <div class="field">
        <label for="memory-title">Title</label>
        <input id="memory-title" name="title" type="text" required minlength="3" maxlength="160" placeholder="e.g. Brand voice guidelines" />
      </div>
      <div class="field-row cols-2">
        <div class="field">
          <label for="memory-category">Category</label>
          <input id="memory-category" name="category" type="text" required minlength="2" maxlength="40" value="general" list="memory-category-list" />
          <datalist id="memory-category-list">
            <option value="general"></option>
            <option value="strategy"></option>
            <option value="brand"></option>
            <option value="market"></option>
            <option value="technical"></option>
            <option value="decision"></option>
          </datalist>
        </div>
        <div class="field">
          <label for="memory-agent">Related agent (optional)</label>
          <select id="memory-agent" name="agent_id">
            <option value="">No specific agent</option>
            ${agentOptions}
          </select>
        </div>
      </div>
      <div class="field">
        <label for="memory-content">Memory content</label>
        <textarea id="memory-content" name="content" required maxlength="20000" style="min-height:190px" placeholder="Write the durable context, decision, or reference material. Do not store secrets or credentials."></textarea>
        <span class="help">The last few memory entries are included as context in planning and task execution. Treat memory as potentially incomplete.</span>
      </div>
      <div class="field">
        <label for="memory-source">Source / reference (optional)</label>
        <input id="memory-source" name="source" type="text" maxlength="300" placeholder="e.g. human note, workshop, approved strategy…" />
      </div>
      <div class="callout">${icon("shield")}<div>Do not store passwords, API keys, personal customer data, or other secrets in company memory. It is stored in the local SQLite database.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="submit" form="memory-form" id="memory-submit">${icon("plus")}Save memory</button>`,
  });

  const form = modal.modal.querySelector("#memory-form");
  const submit = modal.modal.querySelector("#memory-submit");
  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = new FormData(form);
    const title = String(data.get("title") || "").trim();
    const content = String(data.get("content") || "").trim();
    const category = String(data.get("category") || "general").trim();
    const source = String(data.get("source") || "").trim();
    const agentId = String(data.get("agent_id") || "");
    if (title.length < 3 || !content || category.length < 2) {
      toast("Add a title (3+ characters), a category, and content.", "error");
      return;
    }
    setButtonLoading(submit, true);
    try {
      await api.createMemory({
        title,
        content,
        category,
        source: source || null,
        agent_id: agentId || null,
      });
      modal.close();
      toast("Company memory saved.", "success");
      await onCreated?.();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(submit, false);
    }
  });
}

export async function renderMemory(view, params, ctx) {
  let memories = [];
  const filters = {
    q: "",
    category: params.get("category") || "",
  };

  async function load() {
    try {
      ctx.onRefresh(load);
      const [, data] = await Promise.all([loadAgents(), api.memory({ limit: 300 })]);
      if (!ctx.isActive()) return;
      memories = data.memories || [];

      const categories = [...new Set(memories.map((item) => item.category || "general"))].sort();
      const categoryOptions = categories
        .map(
          (category) =>
            `<option value="${escapeHtml(category)}" ${filters.category === category ? "selected" : ""}>${escapeHtml(
              category,
            )} (${memories.filter((item) => (item.category || "general") === category).length})</option>`,
        )
        .join("");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Institutional knowledge",
          title: "Company memory",
          sub: "Durable context and stored task deliverables. The CEO and agents can reference recent memory when planning and executing.",
          actions: `<button class="btn btn-primary" type="button" id="add-memory-btn">${icon("plus")}Add memory</button>`,
        })}

        <div class="callout callout-info mb-16">${icon("memory")}<div><strong>Memory is context, not proof.</strong> Completed task outputs are saved automatically. Agents are instructed to verify memory rather than assume it is complete or current.</div></div>

        <div class="toolbar">
          <label class="search">
            ${icon("search")}
            <input type="search" id="memory-search" value="${escapeHtml(filters.q)}" placeholder="Search titles and content…" aria-label="Search company memory" />
          </label>
          <select id="memory-category-filter" aria-label="Filter by category">
            <option value="">All categories</option>
            ${categoryOptions}
          </select>
          <span class="toolbar-spacer"></span>
          <span class="muted" style="font-size:.74rem" id="memory-count">${memories.length} memories</span>
        </div>

        <div class="memory-grid" id="memory-grid"></div>`;

      const grid = view.querySelector("#memory-grid");
      const count = view.querySelector("#memory-count");
      const search = view.querySelector("#memory-search");
      const categoryFilter = view.querySelector("#memory-category-filter");

      const redraw = () => {
        const shown = renderGrid(grid, memories, filters);
        if (count) count.textContent = `${shown} of ${memories.length} memories`;
      };

      const onSearch = debounce((value) => {
        filters.q = value;
        redraw();
      }, 170);

      search?.addEventListener("input", (event) => onSearch(event.target.value));
      categoryFilter?.addEventListener("change", (event) => {
        filters.category = event.target.value;
        redraw();
      });

      view.querySelector("#add-memory-btn")?.addEventListener("click", () => {
        openAddMemory({
          onCreated: async () => {
            filters.q = "";
            filters.category = "";
            await load();
          },
        });
      });

      grid.addEventListener("click", async (event) => {
        const add = event.target.closest("[data-add-memory]");
        if (add) {
          openAddMemory({ onCreated: load });
          return;
        }

        const toggle = event.target.closest("[data-toggle-memory]");
        if (toggle) {
          const card = toggle.closest(".memory-card");
          const expanded = card.classList.toggle("is-expanded");
          toggle.innerHTML = expanded
            ? `${icon("chevronDown")}Collapse content`
            : `${icon("chevronDown")}Show full content`;
          return;
        }

        const del = event.target.closest("[data-delete-memory]");
        if (!del) return;
        const card = del.closest(".memory-card");
        const memory = memories.find((item) => item.id === del.dataset.deleteMemory);
        const ok = await confirmDialog({
          title: "Delete this memory?",
          message: `<strong>“${escapeHtml(memory?.title || "This memory")}” will be permanently removed.</strong> Task records are not affected. This cannot be undone.`,
          confirmLabel: "Delete memory",
          danger: true,
        });
        if (!ok) return;
        setButtonLoading(del, true);
        try {
          await api.deleteMemory(del.dataset.deleteMemory);
          toast("Memory deleted.", "success");
          card?.remove();
          await load();
        } catch (error) {
          toast(error.message, "error");
          setButtonLoading(del, false);
        }
      });

      redraw();
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

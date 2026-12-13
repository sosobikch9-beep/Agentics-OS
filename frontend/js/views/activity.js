import { api } from "../api.js";
import { debounce, escapeHtml, formatDate, humanizeEvent, timeAgo } from "../utils.js";
import {
  activityMark,
  emptyState,
  icon,
  mountError,
  pageHead,
} from "../components/ui.js";

function dayKey(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Unknown date";
  return date.toLocaleDateString(undefined, {
    weekday: "short",
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function metadataDetails(metadata) {
  const entries = Object.entries(metadata || {}).filter(([, value]) => value !== null && value !== undefined && value !== "");
  if (!entries.length) return "";
  const pretty = entries
    .map(([key, value]) => `${humanizeEvent(key)}: ${typeof value === "string" ? value : JSON.stringify(value)}`)
    .join("\n");
  return `<details class="mt-8">
    <summary class="muted" style="font-size:.67rem;cursor:pointer">Metadata (${entries.length})</summary>
    <pre class="prompt-box" style="max-height:180px;margin-top:6px">${escapeHtml(pretty)}</pre>
  </details>`;
}

function activityItem(item) {
  const mark = activityMark(item.type);
  return `<article class="timeline-item">
    <span class="timeline-mark ${mark.tone}">${icon(mark.name)}</span>
    <div class="timeline-body">
      <div class="timeline-text">${escapeHtml(item.message)}</div>
      <div class="timeline-meta">
        ${
          item.agent_name
            ? `<span style="color:${escapeHtml(item.agent_color || "#8d9ab3")}">${escapeHtml(item.agent_name)}</span><span>·</span>`
            : ""
        }
        <span class="mono">${escapeHtml(humanizeEvent(item.type))}</span>
        <span>·</span>
        <span title="${escapeHtml(formatDate(item.created_at))}">${escapeHtml(timeAgo(item.created_at))}</span>
        ${item.task_id ? `<span>·</span><a href="#/tasks?task=${encodeURIComponent(item.task_id)}">task</a>` : ""}
        ${
          item.objective_id
            ? `<span>·</span><a href="#/ceo?objective=${encodeURIComponent(item.objective_id)}">objective</a>`
            : ""
        }
      </div>
      ${metadataDetails(item.metadata)}
    </div>
  </article>`;
}

function renderFeed(container, activities, filters) {
  const query = filters.q.trim().toLowerCase();
  const filtered = activities.filter((item) => {
    if (filters.type && item.type !== filters.type) return false;
    if (!query) return true;
    const haystack = [item.message, item.type, item.agent_name, item.task_id, item.objective_id]
      .join(" ")
      .toLowerCase();
    return haystack.includes(query);
  });

  if (!filtered.length) {
    container.innerHTML = emptyState({
      iconName: "activity",
      title: activities.length ? "No matching activity" : "No activity yet",
      text: activities.length
        ? "Try a different event type or search term."
        : "Planning an objective, executing a task, or saving a setting writes the first audit records.",
    });
    return filtered.length;
  }

  const groups = new Map();
  filtered.forEach((item) => {
    const key = dayKey(item.created_at);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  });

  container.innerHTML = [...groups.entries()]
    .map(
      ([day, items]) => `<section style="margin-bottom:20px">
        <div class="section-label" style="margin-bottom:10px">${escapeHtml(day)} <span class="mono" style="margin-left:5px">${items.length}</span></div>
        <div class="timeline">${items.map(activityItem).join("")}</div>
      </section>`,
    )
    .join("");
  return filtered.length;
}

export async function renderActivity(view, params, ctx) {
  let activities = [];
  const filters = {
    q: "",
    type: params.get("type") || "",
  };

  async function load() {
    try {
      ctx.onRefresh(load);
      const data = await api.activity({ limit: 300 });
      if (!ctx.isActive()) return;
      activities = data.activities || [];

      const typeCounts = new Map();
      activities.forEach((item) => typeCounts.set(item.type, (typeCounts.get(item.type) || 0) + 1));
      const typeOptions = [...typeCounts.entries()]
        .sort((a, b) => a[0].localeCompare(b[0]))
        .map(
          ([type, count]) =>
            `<option value="${escapeHtml(type)}" ${filters.type === type ? "selected" : ""}>${escapeHtml(
              humanizeEvent(type),
            )} (${count})</option>`,
        )
        .join("");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Audit trail",
          title: "Activity feed",
          sub: "An append-only record of what the company planned, executed, failed, and changed. Newest first.",
          actions: `<button class="btn btn-secondary" type="button" id="refresh-activity">${icon("refresh")}Refresh feed</button>`,
        })}

        <div class="callout callout-info mb-16">${icon("clock")}<div><strong>This is the company's audit trail.</strong> Entries are written by backend operations and are not editable in the dashboard. A completed task entry means a real model response was stored.</div></div>

        <div class="toolbar">
          <label class="search">
            ${icon("search")}
            <input type="search" id="activity-search" placeholder="Search messages, agents, IDs…" aria-label="Search activity" />
          </label>
          <select id="activity-type-filter" aria-label="Filter by event type">
            <option value="">All event types</option>
            ${typeOptions}
          </select>
          <span class="toolbar-spacer"></span>
          <span class="muted" style="font-size:.74rem" id="activity-count">${activities.length} events</span>
        </div>

        <section class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">Company timeline</div>
              <div class="panel-sub">Grouped by day. Open metadata for the stored event details.</div>
            </div>
            <button class="btn btn-secondary btn-sm" type="button" id="clear-activity-filters">${icon("refresh")}Clear filters</button>
          </div>
          <div class="panel-body">
            <div id="activity-feed"></div>
          </div>
        </section>`;

      const feed = view.querySelector("#activity-feed");
      const count = view.querySelector("#activity-count");
      const search = view.querySelector("#activity-search");
      const typeFilter = view.querySelector("#activity-type-filter");

      const redraw = () => {
        const shown = renderFeed(feed, activities, filters);
        if (count) count.textContent = `${shown} of ${activities.length} events`;
      };

      const onSearch = debounce((value) => {
        filters.q = value;
        redraw();
      }, 160);

      search?.addEventListener("input", (event) => onSearch(event.target.value));
      typeFilter?.addEventListener("change", (event) => {
        filters.type = event.target.value;
        redraw();
      });

      view.querySelector("#refresh-activity")?.addEventListener("click", load);
      view.querySelector("#clear-activity-filters")?.addEventListener("click", () => {
        filters.q = "";
        filters.type = "";
        search.value = "";
        typeFilter.value = "";
        redraw();
      });

      redraw();
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

import { escapeHtml, initials, markdownToHtml, statusLabel } from "../utils.js";

const ICON_PATHS = {
  overview:
    '<rect x="3" y="3" width="7.5" height="7.5" rx="2"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="2"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="2"/><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="2"/>',
  ceo: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z"/><path d="M18.5 15.2l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7.7-2Z"/>',
  agents:
    '<path d="M16 21v-1.8a4.2 4.2 0 0 0-4.2-4.2H6.2A4.2 4.2 0 0 0 2 19.2V21"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-1.8a4.2 4.2 0 0 0-3.1-4.1"/><path d="M16.5 3.2a4 4 0 0 1 0 7.6"/>',
  tasks:
    '<rect x="3" y="3" width="18" height="18" rx="3.2"/><path d="m8 12 2.6 2.6 5.9-6.1"/>',
  approvals:
    '<path d="M12 3 5 6v5.5c0 4.4 2.8 7.6 7 9.5 4.2-1.9 7-5.1 7-9.5V6l-7-3Z"/><path d="m9 12 2.1 2.1L15.5 9.7"/>',
  activity:
    '<path d="M3 12h4l2.2-6 3.6 12L15 12h6"/>',
  memory:
    '<ellipse cx="12" cy="5.5" rx="7.5" ry="3"/><path d="M4.5 5.5v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6"/><path d="M4.5 11.5v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6"/>',
  settings:
    '<path d="M4 7h10M18 7h2"/><circle cx="16" cy="7" r="2"/><path d="M4 17h4M12 17h8"/><circle cx="10" cy="17" r="2"/><path d="M4 12h5M13 12h7"/><circle cx="11" cy="12" r="2"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  play: '<path d="m8 5.5 10 6.5-10 6.5v-13Z"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 6.7"/><path d="M20 4v7h-7"/>',
  file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"/><path d="M14 3v5h5"/><path d="M9 13h6M9 17h5"/>',
  chevronDown: '<path d="m6 9 6 6 6-6"/>',
  chevronRight: '<path d="m9 6 6 6-6 6"/>',
  close: '<path d="M6 6l12 12M18 6 6 18"/>',
  alert: '<path d="M12 3 2.8 19.2a1.4 1.4 0 0 0 1.2 2.1h16a1.4 1.4 0 0 0 1.2-2.1L12 3Z"/><path d="M12 9v4.5"/><path d="M12 17.2h.01"/>',
  check: '<path d="m5 12.5 4.3 4.3L19 6.8"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7.5V12l3 2"/>',
  arrowRight: '<path d="M4 12h15M13 6l6 6-6 6"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.8-3.8"/>',
  trash: '<path d="M3.5 6.5h17"/><path d="M8.5 6.5V4.8A1.8 1.8 0 0 1 10.3 3h3.4a1.8 1.8 0 0 1 1.8 1.8v1.7"/><path d="M6 6.5 7 20a1.5 1.5 0 0 0 1.5 1.4h7A1.5 1.5 0 0 0 17 20l1-13.5"/><path d="M10 10.5v6M14 10.5v6"/>',
  external: '<path d="M14 4h6v6"/><path d="m20 4-9 9"/><path d="M18 13v4.5a2.5 2.5 0 0 1-2.5 2.5h-9A2.5 2.5 0 0 1 4 17.5v-9A2.5 2.5 0 0 1 6.5 6H11"/>',
  sparkles: '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z"/><path d="M5 16.5l.7 1.8 1.8.7-1.8.7L5 21.5l-.7-1.8-1.8-.7 1.8-.7.7-1.8Z"/>',
  bot: '<rect x="4" y="7" width="16" height="12" rx="3.5"/><path d="M12 3v4"/><circle cx="9" cy="13" r="1"/><circle cx="15" cy="13" r="1"/><path d="M9 16.5h6"/>',
  shield: '<path d="M12 3 5 6v5.5c0 4.4 2.8 7.6 7 9.5 4.2-1.9 7-5.1 7-9.5V6l-7-3Z"/>',
  send: '<path d="m21 3-9.5 18-2.2-7.3L2 11.5 21 3Z"/><path d="M9.3 13.7 21 3"/>',
  eye: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  target: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
  inbox: '<path d="M4 4h16v13H4z"/><path d="M4 13h4l1.5 3h5L16 13h4"/>',
  lock: '<rect x="4" y="10" width="16" height="11" rx="2.5"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 1.5V5M15 1.5V5M9 19v3.5M15 19v3.5M1.5 9H5M19 9h3.5M1.5 15H5M19 15h3.5"/>',
  arrowLeft: '<path d="M20 12H5M11 18l-6-6 6-6"/>',
  users:
    '<path d="M16 21v-1.8a4.2 4.2 0 0 0-4.2-4.2H5.2A4.2 4.2 0 0 0 1 19.2V21"/><circle cx="8.5" cy="7" r="4"/><path d="M22 21v-1.8a4.2 4.2 0 0 0-3.1-4.1"/><path d="M16.5 3.2a4 4 0 0 1 0 7.6"/>',
  userPlus:
    '<circle cx="9" cy="8" r="4"/><path d="M2 21v-1.8A4.2 4.2 0 0 1 6.2 15h5.6A4.2 4.2 0 0 1 16 19.2V21"/><path d="M19 8v6M16 11h6"/>',
  workflow:
    '<rect x="3" y="4" width="6" height="6" rx="1.6"/><rect x="15" y="14" width="6" height="6" rx="1.6"/><path d="M9 7h3.5A2.5 2.5 0 0 1 15 9.5V14"/><path d="m12.5 11.5 2.5 2.5 2.5-2.5"/>',
  package:
    '<path d="m21 8-9-5-9 5v8l9 5 9-5V8Z"/><path d="m3 8 9 5 9-5"/><path d="M12 13v8"/>',
  monitor:
    '<rect x="3" y="4" width="18" height="12" rx="2.2"/><path d="M8 20h8M12 16v4"/><path d="m6 10 2.4 2.4L11 9l2 2 2.6-3"/>',
  layers:
    '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5"/><path d="m3 16 9 5 9-5"/>',
  bell:
    '<path d="M18 8a6 6 0 1 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9"/><path d="M10 21h4"/>',
  calendar:
    '<rect x="3" y="5" width="18" height="16" rx="2.2"/><path d="M8 3v4M16 3v4M3 11h18"/>',
  logout:
    '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
  building:
    '<path d="M4 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16"/><path d="M16 9h2a2 2 0 0 1 2 2v10"/><path d="M8 7h4M8 11h4M8 15h4M8 21h8"/>',
  chevronsLeft: '<path d="m11 17-5-5 5-5"/><path d="m18 17-5-5 5-5"/>',
  chevronsRight: '<path d="m13 17 5-5-5-5"/><path d="m6 17 5-5-5-5"/>',
};

export function icon(name, className = "") {
  const path = ICON_PATHS[name] || ICON_PATHS.sparkles;
  return `<svg class="${className}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
}

export function logoMark() {
  return `<svg viewBox="0 0 64 64" aria-hidden="true">
    <defs><linearGradient id="brandGrad" x1="8" y1="6" x2="56" y2="58" gradientUnits="userSpaceOnUse"><stop stop-color="#6f9bff"/><stop offset=".52" stop-color="#8b5cf6"/><stop offset="1" stop-color="#4fd1c5"/></linearGradient></defs>
    <path d="M32 8 51 19.5v23L32 54 13 42.5v-23L32 8Z" fill="none" stroke="url(#brandGrad)" stroke-width="2.2"/>
    <circle cx="32" cy="31" r="8" fill="url(#brandGrad)" opacity=".92"/>
    <circle cx="32" cy="31" r="14" fill="none" stroke="url(#brandGrad)" stroke-width="1.2" opacity=".4"/>
    <circle cx="48" cy="20" r="2" fill="#a9c0ff"/>
    <circle cx="16" cy="42" r="2" fill="#7ee7db"/>
  </svg>`;
}

export function badge(status, label) {
  return `<span class="badge badge-${escapeHtml(status)}">${escapeHtml(label || statusLabel(status))}</span>`;
}

export function priorityBadge(priority) {
  return `<span class="badge no-dot badge-priority-${escapeHtml(priority)}">${escapeHtml(priority || "medium")} priority</span>`;
}

export function avatar(agent, size = "") {
  const data =
    typeof agent === "string"
      ? { id: agent, name: agent, color: "#5b8cff" }
      : agent || { name: "Agent", color: "#5b8cff" };
  const label = initials(data.name || data.id);
  return `<span class="agent-avatar ${size}" style="--agent-color:${escapeHtml(
    data.color || "#5b8cff",
  )}" title="${escapeHtml(data.name || data.id || "")}">${escapeHtml(label)}</span>`;
}

export function agentInline(agent) {
  const data =
    typeof agent === "string"
      ? { id: agent, name: agent, color: "#5b8cff", title: "" }
      : agent || { name: "Unassigned", color: "#5b8cff", title: "" };
  return `<span class="agent-inline">${avatar(data, "sm")}<span class="agent-ninfo" style="min-width:0">
      <span class="agent-name">${escapeHtml(data.name || data.id || "Unassigned")}</span>
      ${data.title ? `<span class="agent-role">${escapeHtml(data.title)}</span>` : ""}
    </span></span>`;
}

export function emptyState({ iconName = "inbox", title, text, action = "" }) {
  return `<div class="empty">
    <span class="empty-icon">${icon(iconName)}</span>
    <h3>${escapeHtml(title)}</h3>
    <p>${escapeHtml(text)}</p>
    ${action}
  </div>`;
}

export function loadingPanel(text = "Loading…") {
  return `<div class="loading-panel"><span class="loading-dot"></span><span class="loading-dot"></span><span class="loading-dot"></span><span>${escapeHtml(
    text,
  )}</span></div>`;
}

export function errorPanel(error, { retry = true } = {}) {
  return `<div class="error-state">
    <h2>Something went wrong</h2>
    <p>${escapeHtml(error?.message || String(error))}</p>
    ${retry ? `<button class="btn btn-secondary" type="button" data-retry>${icon("refresh")}Try again</button>` : ""}
  </div>`;
}

export function mountError(container, error, retry) {
  container.innerHTML = errorPanel(error);
  container.querySelector("[data-retry]")?.addEventListener("click", retry);
}

export function mountLoading(container, text = "Loading…") {
  container.innerHTML = loadingPanel(text);
}

export function pageHead({ eyebrow = "", title, sub = "", actions = "" }) {
  return `<div class="page-head">
    <div class="page-head-main">
      ${eyebrow ? `<div class="page-eyebrow">${icon("sparkles")}${escapeHtml(eyebrow)}</div>` : ""}
      <h1>${escapeHtml(title)}</h1>
      ${sub ? `<p class="page-sub">${escapeHtml(sub)}</p>` : ""}
    </div>
    ${actions ? `<div class="page-actions">${actions}</div>` : ""}
  </div>`;
}

export function markdownOutput(markdown) {
  if (!markdown || !String(markdown).trim()) {
    return `<p class="muted">No content.</p>`;
  }
  return `<div class="markdown">${markdownToHtml(markdown)}</div>`;
}

export function activityMark(type) {
  const value = String(type || "");
  if (value.startsWith("approval")) return { name: "shield", tone: "is-amber" };
  if (value === "task.completed" || value === "objective.reported") return { name: "check", tone: "is-green" };
  if (value === "task.failed" || value.includes("rejected")) return { name: "alert", tone: "is-rose" };
  if (value.startsWith("objective.planned")) return { name: "sparkles", tone: "is-violet" };
  if (value.startsWith("memory")) return { name: "memory", tone: "is-blue" };
  if (value.startsWith("settings")) return { name: "settings", tone: "is-violet" };
  if (value === "task.started") return { name: "play", tone: "is-blue" };
  if (value === "task.completed") return { name: "check", tone: "is-green" };
  if (value === "task.created" || value === "objective.created") return { name: "plus", tone: "is-blue" };
  return { name: "clock", tone: "" };
}

let scrollLocks = 0;

function lockScroll() {
  scrollLocks += 1;
  document.body.style.overflow = "hidden";
}

function unlockScroll() {
  scrollLocks = Math.max(0, scrollLocks - 1);
  if (scrollLocks === 0) document.body.style.overflow = "";
}

function onEscape(handler) {
  const listener = (event) => {
    if (event.key === "Escape") handler();
  };
  document.addEventListener("keydown", listener);
  return () => document.removeEventListener("keydown", listener);
}

export function toast(message, type = "info", timeout = 4800) {
  const root = document.getElementById("toasts");
  if (!root) return;
  const node = document.createElement("div");
  node.className = `toast toast-${type}`;
  const iconName = type === "success" ? "check" : type === "error" ? "alert" : "sparkles";
  node.innerHTML = `<span class="toast-icon">${icon(iconName)}</span><div class="toast-body">${escapeHtml(
    message,
  )}</div>`;
  root.append(node);
  const remove = () => {
    if (!node.isConnected) return;
    node.classList.add("is-leaving");
    setTimeout(() => node.remove(), 210);
  };
  const timer = setTimeout(remove, timeout);
  node.addEventListener("mouseenter", () => clearTimeout(timer));
  node.addEventListener("mouseleave", () => setTimeout(remove, 1200));
}

export function openModal({ title, subtitle = "", body = "", footer, size = "", onClose } = {}) {
  const root = document.getElementById("modal-root");
  const overlay = document.createElement("div");
  overlay.className = "overlay";
  overlay.innerHTML = `<div class="modal ${size}" role="dialog" aria-modal="true" aria-label="${escapeHtml(
    title,
  )}">
      <div class="modal-head">
        <div>
          <h2>${escapeHtml(title)}</h2>
          ${subtitle ? `<div class="modal-sub">${escapeHtml(subtitle)}</div>` : ""}
        </div>
        <button class="icon-btn icon-btn-sm" type="button" aria-label="Close dialog" data-close>${icon("close")}</button>
      </div>
      <div class="modal-body">${body}</div>
      <div class="modal-foot">${footer ?? `<button class="btn btn-secondary" type="button" data-close>Close</button>`}</div>
    </div>`;

  const modal = overlay.querySelector(".modal");
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    removeEscape();
    overlay.remove();
    unlockScroll();
    onClose?.();
  };
  const removeEscape = onEscape(close);

  overlay.addEventListener("click", (event) => {
    if (event.target === overlay) close();
  });
  overlay.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", close));

  root.append(overlay);
  lockScroll();
  setTimeout(() => {
    const focusable = modal.querySelector("input, textarea, select, button");
    focusable?.focus();
  }, 30);

  return { overlay, modal, close, bodyEl: modal.querySelector(".modal-body"), footerEl: modal.querySelector(".modal-foot") };
}

export function openDrawer({ title, subtitle = "", body = "", onClose } = {}) {
  const root = document.getElementById("drawer-root");
  const overlay = document.createElement("div");
  overlay.className = "drawer-overlay";
  const drawer = document.createElement("aside");
  drawer.className = "drawer";
  drawer.setAttribute("role", "dialog");
  drawer.setAttribute("aria-modal", "true");
  drawer.setAttribute("aria-label", title);
  drawer.innerHTML = `<div class="drawer-head">
      <div>
        <h2>${escapeHtml(title)}</h2>
        ${subtitle ? `<div class="drawer-sub">${escapeHtml(subtitle)}</div>` : ""}
      </div>
      <button class="icon-btn icon-btn-sm" type="button" aria-label="Close panel" data-close>${icon("close")}</button>
    </div>
    <div class="drawer-body">${body}</div>`;

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    removeEscape();
    overlay.remove();
    drawer.remove();
    unlockScroll();
    onClose?.();
  };
  const removeEscape = onEscape(close);
  overlay.addEventListener("click", close);
  drawer.querySelectorAll("[data-close]").forEach((button) => button.addEventListener("click", close));

  root.append(overlay, drawer);
  lockScroll();
  setTimeout(() => drawer.querySelector("[data-close]")?.focus(), 30);

  return { overlay, drawer, close, bodyEl: drawer.querySelector(".drawer-body") };
}

export function confirmDialog({
  title = "Confirm action",
  message = "",
  confirmLabel = "Confirm",
  danger = false,
} = {}) {
  return new Promise((resolve) => {
    let settled = false;
    const modal = openModal({
      title,
      body: `<div class="callout ${danger ? "callout-danger" : "callout-info"}">${icon(
        danger ? "alert" : "shield",
      )}<div>${message}</div></div>`,
      footer: `<button class="btn btn-ghost" type="button" data-cancel>Cancel</button>
        <button class="btn ${danger ? "btn-danger" : "btn-primary"}" type="button" data-confirm>${escapeHtml(
          confirmLabel,
        )}</button>`,
      onClose: () => {
        if (!settled) {
          settled = true;
          resolve(false);
        }
      },
    });
    modal.modal.querySelector("[data-cancel]").addEventListener("click", () => {
      settled = true;
      modal.close();
      resolve(false);
    });
    modal.modal.querySelector("[data-confirm]").addEventListener("click", () => {
      settled = true;
      modal.close();
      resolve(true);
    });
  });
}

export function setButtonLoading(button, loading) {
  if (!button) return;
  if (loading) {
    button.classList.add("is-loading");
    button.disabled = true;
  } else {
    button.classList.remove("is-loading");
    button.disabled = false;
  }
}

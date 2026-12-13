import { api } from "../api.js";
import { escapeHtml, initials } from "../utils.js";
import { currentRole, currentUserName, isAuthenticated, logout, state, switchWorkspace } from "../store.js";
import { openAuthGate } from "../views/auth.js";
import { NAV_GROUPS } from "../routes.js";
import { notificationsHtml, searchResultsHtml } from "../command-center.js";
import { emblemMarkup } from "./emblem.js";
import { icon, logoMark } from "./ui.js";

const SIDEBAR_KEY = "agentics.sidebar.collapsed";
const RANGE_KEY = "agentics.range.days";

function navItemsHtml(items) {
  return items
    .map(
      (item) => `<a class="nav-link" href="#${item.path}" data-route="${item.path}" title="${escapeHtml(
        item.label,
      )}" aria-label="${escapeHtml(item.label)}">
        ${icon(item.icon)}
        <span class="nav-link-label">${escapeHtml(item.label)}</span>
        ${item.badge ? `<span class="nav-badge" id="nav-approval-count" data-count="0"></span>` : ""}
      </a>`,
    )
    .join("");
}

function navHtml() {
  return NAV_GROUPS.map((group) => {
    if (group.collapsible) {
      return `<details class="nav-group nav-advanced">
        <summary class="nav-label">${escapeHtml(group.label)}${icon("chevronDown")}</summary>
        ${navItemsHtml(group.items)}
      </details>`;
    }
    return `<div class="nav-group">
      <div class="nav-label">${escapeHtml(group.label)}</div>
      ${navItemsHtml(group.items)}
    </div>`;
  }).join("");
}

export function renderLayout() {
  const sidebar = document.getElementById("sidebar");
  if (!sidebar) return;
  sidebar.innerHTML = `
    <div class="sidebar-brand-row">
      <a class="brand" href="#/overview" aria-label="Agentics OS home">
        <span class="brand-mark">${logoMark()}</span>
        <span class="brand-copy">
          <span class="brand-name">Agentics OS</span>
          <span class="brand-sub">Company OS <span class="version-chip">v0.8</span></span>
        </span>
      </a>
      <button class="icon-btn icon-btn-sm sidebar-collapse" id="sidebar-collapse" type="button" aria-label="Collapse navigation" title="Collapse navigation">${icon(
        "chevronsLeft",
      )}</button>
    </div>
    <div class="sidebar-account" id="sidebar-account"></div>
    <nav class="nav" aria-label="Sections">${navHtml()}</nav>
    <div class="sidebar-foot">
      <div class="status-card" id="sidebar-status" title="Model provider status">
        <div class="status-card-head"><span class="dot dot-idle" id="side-dot"></span>Local model</div>
        <div class="status-card-model" id="side-model">Checking provider…</div>
        <div class="status-card-note" id="side-note">Waiting for status</div>
      </div>
      <div class="sidebar-meta"><span>Local-first</span><span class="mono">v0.8.0</span></div>
    </div>`;
  applySidebarCollapsed(readSidebarCollapsed());
  updateAccountUI();
}

function readSidebarCollapsed() {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === "1";
  } catch {
    return false;
  }
}

function writeSidebarCollapsed(value) {
  try {
    localStorage.setItem(SIDEBAR_KEY, value ? "1" : "0");
  } catch {
    /* storage can be unavailable */
  }
}

export function applySidebarCollapsed(collapsed) {
  document.body.classList.toggle("sidebar-collapsed", Boolean(collapsed));
  const button = document.getElementById("sidebar-collapse");
  if (button) {
    button.innerHTML = icon(collapsed ? "chevronsRight" : "chevronsLeft");
    button.setAttribute("aria-label", collapsed ? "Expand navigation" : "Collapse navigation");
    button.title = collapsed ? "Expand navigation" : "Collapse navigation";
  }
}

function workspaceOptions() {
  const active = state.session?.workspace_id;
  return (state.workspaces || [])
    .map(
      (workspace) => `<option value="${escapeHtml(workspace.id)}" ${workspace.id === active ? "selected" : ""}>${escapeHtml(
        workspace.name || workspace.id,
      )}</option>`,
    )
    .join("");
}

export function updateAccountUI() {
  const region = document.getElementById("sidebar-account");
  const profileName = document.getElementById("account-name");
  const profileRole = document.getElementById("account-role");
  const profileAvatar = document.getElementById("account-avatar");
  const accountWorkspace = document.getElementById("account-workspace");

  if (!isAuthenticated()) {
    if (region) {
      region.innerHTML = `<div class="sidebar-user is-legacy">
        <div class="sidebar-user-copy">
          <span class="sidebar-user-name">Legacy access</span>
          <span class="sidebar-user-role">Default workspace</span>
        </div>
      </div>
      <button class="btn btn-primary btn-sm btn-block" type="button" id="sidebar-signin">${icon("lock")}Sign in</button>
      <div class="sidebar-account-hint">Create an account for isolated workspaces, roles and billing.</div>`;
      region.querySelector("#sidebar-signin")?.addEventListener("click", () =>
        openAuthGate({ dismissible: true, mode: "login" }),
      );
    }
    if (profileName) profileName.textContent = "Legacy access";
    if (profileRole) profileRole.textContent = "Default workspace";
    if (profileAvatar) profileAvatar.textContent = "AO";
    const legacyLarge = document.getElementById("account-avatar-lg");
    const legacyPopoverName = document.getElementById("account-popover-name");
    if (legacyLarge) legacyLarge.textContent = "AO";
    if (legacyPopoverName) legacyPopoverName.textContent = "Legacy access";
    if (accountWorkspace) accountWorkspace.textContent = "Default workspace";
    return;
  }

  const name = currentUserName();
  const role = currentRole() || "member";
  const workspaceName = state.session?.workspace_name || state.workspace?.name || "Workspace";
  const canSwitch = (state.workspaces || []).length > 1;

  if (region) {
    region.innerHTML = `<div class="workspace-switch">
        <span class="workspace-switch-label">Workspace</span>
        ${
          canSwitch
            ? `<select id="workspace-switch" class="workspace-select" aria-label="Switch workspace">${workspaceOptions()}</select>`
            : `<span class="workspace-switch-name">${escapeHtml(workspaceName)}</span>`
        }
      </div>
      <div class="sidebar-user">
        <span class="sidebar-avatar">${escapeHtml(initials(name))}</span>
        <div class="sidebar-user-copy">
          <span class="sidebar-user-name truncate">${escapeHtml(name)}</span>
          <span class="sidebar-user-role">${escapeHtml(role)}</span>
        </div>
        <button class="icon-btn icon-btn-sm" type="button" id="sidebar-signout" title="Sign out" aria-label="Sign out">${icon("logout")}</button>
      </div>`;

    region.querySelector("#workspace-switch")?.addEventListener("change", async (event) => {
      const select = event.currentTarget;
      select.disabled = true;
      try {
        await switchWorkspace(select.value);
        window.location.reload();
      } catch (error) {
        select.disabled = false;
        window.alert(error.message);
      }
    });

    region.querySelector("#sidebar-signout")?.addEventListener("click", async () => {
      await logout();
      window.location.reload();
    });
  }

  if (profileName) profileName.textContent = name;
  if (profileRole) profileRole.textContent = `${role} · ${workspaceName}`;
  if (profileAvatar) profileAvatar.textContent = initials(name);
  const largeAvatar = document.getElementById("account-avatar-lg");
  const popoverName = document.getElementById("account-popover-name");
  if (largeAvatar) largeAvatar.textContent = initials(name);
  if (popoverName) popoverName.textContent = name;
  if (accountWorkspace) accountWorkspace.textContent = workspaceName;

  const accountMenu = document.getElementById("account-menu-workspace");
  if (accountMenu) {
    accountMenu.innerHTML = canSwitch
      ? `<label class="account-field"><span>Workspace</span><select id="account-workspace-switch" class="workspace-select">${workspaceOptions()}</select></label>`
      : `<div class="account-workspace-static"><span>Workspace</span><strong>${escapeHtml(workspaceName)}</strong></div>`;
    accountMenu.querySelector("#account-workspace-switch")?.addEventListener("change", async (event) => {
      const select = event.currentTarget;
      select.disabled = true;
      try {
        await switchWorkspace(select.value);
        window.location.reload();
      } catch (error) {
        select.disabled = false;
        window.alert(error.message);
      }
    });
  }
}

export function setupMobileNav() {
  const sidebar = document.getElementById("sidebar");
  const overlay = document.getElementById("sidebar-overlay");
  const menuButton = document.getElementById("menu-btn");
  if (!sidebar || !menuButton) return;

  const open = () => {
    sidebar.classList.add("is-open");
    if (overlay) overlay.hidden = false;
    requestAnimationFrame(() => overlay?.classList.add("is-visible"));
    menuButton.setAttribute("aria-expanded", "true");
  };

  const close = () => {
    sidebar.classList.remove("is-open");
    overlay?.classList.remove("is-visible");
    menuButton.setAttribute("aria-expanded", "false");
    setTimeout(() => {
      if (overlay && !overlay.classList.contains("is-visible")) overlay.hidden = true;
    }, 240);
  };

  menuButton.addEventListener("click", () => {
    if (sidebar.classList.contains("is-open")) close();
    else open();
  });
  overlay?.addEventListener("click", close);
  sidebar.querySelectorAll("a[data-route]").forEach((link) => link.addEventListener("click", close));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && sidebar.classList.contains("is-open")) close();
  });
  window.addEventListener("resize", () => {
    if (window.innerWidth >= 980) close();
  });

  window.closeMobileNav = close;
}

export function closeMobileNav() {
  window.closeMobileNav?.();
}

/* ------------------------------------------------------------------ */
/* Command Center header: search, notifications, account, range       */
/* ------------------------------------------------------------------ */

function readRange() {
  try {
    const value = Number(localStorage.getItem(RANGE_KEY));
    if ([7, 30, 90].includes(value)) return value;
  } catch {
    /* ignore */
  }
  return 30;
}

export function currentRange() {
  return readRange();
}

function setPopover(button, popover, open) {
  if (!button || !popover) return;
  popover.hidden = !open;
  button.setAttribute("aria-expanded", open ? "true" : "false");
  button.classList.toggle("is-active", open);
}

function closeAllPopovers(except) {
  document.querySelectorAll("[data-popover]").forEach((popover) => {
    if (popover !== except) {
      popover.hidden = true;
      const control = document.querySelector(`[aria-controls="${popover.id}"]`);
      control?.setAttribute("aria-expanded", "false");
      control?.classList.remove("is-active");
    }
  });
  document.getElementById("global-search-results")?.setAttribute("hidden", "");
}

function debounce(fn, wait) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

let notificationsCache = { at: 0, payload: null };

async function refreshNotificationBadge(force = false) {
  const badge = document.getElementById("notif-badge");
  if (!badge) return;
  const now = Date.now();
  if (!force && notificationsCache.payload && now - notificationsCache.at < 20000) {
    const count = notificationsCache.payload.notifications?.length || 0;
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.hidden = count === 0;
    return;
  }
  try {
    const payload = await api.notifications();
    notificationsCache = { at: now, payload };
    const count = payload.notifications?.length || 0;
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.hidden = count === 0;
  } catch {
    badge.hidden = true;
  }
}

function setupSearch() {
  const form = document.getElementById("global-search");
  const input = document.getElementById("global-search-input");
  const results = document.getElementById("global-search-results");
  const toggle = document.getElementById("search-toggle");
  if (!form || !input || !results) return;

  const run = debounce(async () => {
    const query = input.value.trim();
    if (query.length < 2) {
      results.hidden = true;
      results.innerHTML = "";
      return;
    }
    results.hidden = false;
    results.innerHTML = `<div class="popover-loading">Searching workspace…</div>`;
    try {
      const payload = await api.search(query);
      results.innerHTML = searchResultsHtml(payload);
    } catch (error) {
      results.innerHTML = `<div class="popover-empty">${icon("alert")}<span>${escapeHtml(
        error?.message || "Search failed.",
      )}</span></div>`;
    }
  }, 240);

  input.addEventListener("input", run);
  input.addEventListener("focus", () => {
    if (input.value.trim().length >= 2) results.hidden = false;
  });
  form.addEventListener("click", (event) => event.stopPropagation());
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run();
  });
  results.addEventListener("click", (event) => {
    if (event.target.closest("a")) {
      results.hidden = true;
      input.value = "";
    }
  });

  toggle?.addEventListener("click", () => {
    const open = !document.body.classList.contains("search-open");
    document.body.classList.toggle("search-open", open);
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) setTimeout(() => input.focus(), 60);
  });

  document.addEventListener("keydown", (event) => {
    const tag = String(event.target?.tagName || "").toLowerCase();
    const typing = ["input", "textarea", "select"].includes(tag) || event.target?.isContentEditable;
    if ((event.key === "k" || event.key === "K") && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      input.focus();
      input.select();
    } else if (event.key === "/" && !typing) {
      event.preventDefault();
      input.focus();
    } else if (event.key === "Escape") {
      results.hidden = true;
      input.blur();
      document.body.classList.remove("search-open");
    }
  });
}

function setupNotifications() {
  const button = document.getElementById("notif-btn");
  const popover = document.getElementById("notif-popover");
  if (!button || !popover) return;
  button.addEventListener("click", async (event) => {
    event.stopPropagation();
    const willOpen = popover.hidden;
    closeAllPopovers(popover);
    setPopover(button, popover, willOpen);
    if (!willOpen) return;
    popover.innerHTML = `<div class="popover-loading">Loading notifications…</div>`;
    try {
      const payload = await api.notifications();
      notificationsCache = { at: Date.now(), payload };
      popover.innerHTML = `<div class="popover-head"><span>Notifications</span><span class="muted">${payload.notifications?.length || 0}</span></div>${notificationsHtml(
        payload,
      )}`;
      const count = payload.notifications?.length || 0;
      const badge = document.getElementById("notif-badge");
      if (badge) {
        badge.textContent = count > 99 ? "99+" : String(count);
        badge.hidden = count === 0;
      }
    } catch (error) {
      popover.innerHTML = `<div class="popover-empty">${icon("alert")}<span>${escapeHtml(
        error?.message || "Notifications unavailable.",
      )}</span></div>`;
    }
  });
  popover.addEventListener("click", (event) => {
    event.stopPropagation();
    if (event.target.closest("a")) setPopover(button, popover, false);
  });
}

function setupAccountMenu() {
  const button = document.getElementById("account-btn");
  const popover = document.getElementById("account-popover");
  if (!button || !popover) return;
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    const willOpen = popover.hidden;
    closeAllPopovers(popover);
    setPopover(button, popover, willOpen);
  });
  popover.addEventListener("click", (event) => event.stopPropagation());
  popover.querySelectorAll("a").forEach((link) =>
    link.addEventListener("click", () => setPopover(button, popover, false)),
  );
  document.getElementById("account-signout")?.addEventListener("click", async () => {
    await logout();
    window.location.reload();
  });
}

function setupRange() {
  const select = document.getElementById("range-select");
  if (!select) return;
  select.value = String(readRange());
  select.addEventListener("change", () => {
    const days = Number(select.value);
    const value = [7, 30, 90].includes(days) ? days : 30;
    try {
      localStorage.setItem(RANGE_KEY, String(value));
    } catch {
      /* ignore */
    }
    window.dispatchEvent(new CustomEvent("agentics:range-changed", { detail: { days: value } }));
  });
}

function setupSidebarCollapse() {
  document.getElementById("sidebar-collapse")?.addEventListener("click", () => {
    const next = !document.body.classList.contains("sidebar-collapsed");
    applySidebarCollapsed(next);
    writeSidebarCollapsed(next);
  });
}

export function refreshNotifications() {
  return refreshNotificationBadge(true);
}

export function setupHeader() {
  setupSearch();
  setupNotifications();
  setupAccountMenu();
  setupRange();
  setupSidebarCollapse();
  refreshNotificationBadge(true);
  document.addEventListener("click", () => closeAllPopovers());
}

/* ------------------------------------------------------------------ */
/* Shared chrome updates                                              */
/* ------------------------------------------------------------------ */

export function updateNav(path) {
  document.querySelectorAll(".nav-link[data-route]").forEach((link) => {
    const route = link.dataset.route;
    const active = route === path || (route && path.startsWith(`${route}/`));
    link.classList.toggle("is-active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}

export function updateTopbarTitle(title) {
  const element = document.getElementById("topbar-title");
  if (element) element.textContent = title;
}

export function updateCompanyName(name) {
  if (!name) return;
  const kicker = document.getElementById("topbar-kicker");
  if (kicker) kicker.textContent = name;
}

export function setPendingApprovals(count) {
  const badge = document.getElementById("nav-approval-count");
  const value = Math.max(0, Number(count) || 0);
  if (badge) {
    badge.textContent = value > 99 ? "99+" : String(value);
    badge.dataset.count = String(value);
    badge.setAttribute("aria-label", `${value} pending approvals`);
  }
}

export function updateSystemUI(status) {
  if (!status) return;
  const dot = document.getElementById("system-dot");
  const label = document.getElementById("system-label");
  const pill = document.getElementById("system-pill");
  const sideDot = document.getElementById("side-dot");
  const sideModel = document.getElementById("side-model");
  const sideNote = document.getElementById("side-note");

  let tone = "dot-idle";
  let text = "Model unavailable";
  if (status.available) {
    tone = "dot-ok";
    text = "Model ready";
  } else if (status.reachable) {
    tone = "dot-warn";
    text = "Model missing";
  } else {
    tone = "dot-bad";
    text = "Model offline";
  }

  dot?.classList.remove("dot-idle", "dot-ok", "dot-warn", "dot-bad");
  dot?.classList.add(tone);
  sideDot?.classList.remove("dot-idle", "dot-ok", "dot-warn", "dot-bad");
  sideDot?.classList.add(tone);

  if (label) label.textContent = text;
  if (pill) pill.title = status.message || text;
  if (sideModel) sideModel.textContent = status.configured_model || "unknown";
  if (sideNote) sideNote.textContent = status.message ? truncateText(status.message, 72) : "No status message";
}

function truncateText(value, max) {
  const text = String(value || "");
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function sidebarStatusHtml(status) {
  if (!status) return "";
  return `<span class="dot ${status.available ? "dot-ok" : "dot-bad"}"></span>${escapeHtml(status.provider || "model")}`;
}

export { emblemMarkup };

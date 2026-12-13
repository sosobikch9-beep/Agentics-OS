import { api, clearToken, setToken } from "./api.js";

export const state = {
  settings: null,
  agents: [],
  llmStatus: null,
  pendingApprovals: 0,

  /* Multi-tenant session state */
  session: null,
  workspace: null,
  workspaces: [],
  permissions: [],
  billing: null,
};

let settingsPromise = null;
let agentsPromise = null;
let sessionPromise = null;
const listeners = new EventTarget();

export function onStoreEvent(name, handler) {
  listeners.addEventListener(name, handler);
}

function emit(name, detail) {
  listeners.dispatchEvent(new CustomEvent(name, { detail }));
}

/* ------------------------------------------------------------------ */
/* Session and workspace state                                        */
/* ------------------------------------------------------------------ */

export function isAuthenticated() {
  return Boolean(state.session?.authenticated);
}

export function isLegacy() {
  return Boolean(state.session && !state.session.authenticated && state.session.anonymous);
}

export function activeWorkspaceId() {
  return state.session?.workspace_id || null;
}

export function currentRole() {
  return state.session?.role || state.workspace?.role || (isLegacy() ? "legacy" : null);
}

export function currentUserName() {
  return state.session?.user?.name || "Local operator";
}

export function currentUserEmail() {
  return state.session?.user?.email || "";
}

/**
 * UI-side permission check. The server re-checks every request; this only
 * decides which controls are shown. Legacy anonymous access is intentionally
 * unrestricted because the backend maps it to the default workspace.
 */
export function can(permission) {
  if (!permission) return true;
  if (!state.session) return false;
  if (isLegacy()) return true;
  if (!state.session.authenticated) return false;
  if (state.permissions.includes("*")) return true;
  return state.permissions.includes(permission);
}

export function clearSession() {
  state.session = null;
  state.workspace = null;
  state.workspaces = [];
  state.permissions = [];
  state.billing = null;
}

export async function loadSession({ force = false } = {}) {
  if (state.session && !force) return state.session;
  if (sessionPromise && !force) return sessionPromise;
  sessionPromise = api
    .me()
    .then(async (session) => {
      state.session = session;
      state.billing = { mode: session.billing_mode || "simulated" };
      if (session.authenticated) {
        try {
          const detail = await api.workspace(session.workspace_id);
          state.workspace = detail;
          state.permissions = detail.permissions || [];
        } catch {
          state.workspace = null;
          state.permissions = [];
        }
        state.workspaces = session.workspaces || [];
      } else {
        state.workspace = null;
        state.permissions = session.anonymous ? ["*"] : [];
        state.workspaces = [];
      }
      emit("session:changed", state.session);
      return state.session;
    })
    .finally(() => {
      sessionPromise = null;
    });
  return sessionPromise;
}

export async function refreshSession() {
  return loadSession({ force: true });
}

export async function logout() {
  try {
    await api.logout();
  } catch {
    /* A revoked or expired token still ends the local session. */
  }
  clearToken();
  clearSession();
  emit("session:changed", null);
}

export async function switchWorkspace(workspaceId) {
  const result = await api.switchWorkspace(workspaceId);
  setToken(result.token);
  clearSession();
  return result;
}

export function applySessionResult(result) {
  if (result?.token) setToken(result.token);
  clearSession();
}

/* ------------------------------------------------------------------ */
/* Shared read-only caches                                            */
/* ------------------------------------------------------------------ */

export async function loadSettings({ force = false } = {}) {
  if (state.settings && !force) return state.settings;
  if (settingsPromise && !force) return settingsPromise;
  settingsPromise = api
    .settings()
    .then((data) => {
      state.settings = data.settings;
      emit("settings:changed", state.settings);
      return state.settings;
    })
    .finally(() => {
      settingsPromise = null;
    });
  return settingsPromise;
}

export async function loadAgents({ force = false } = {}) {
  if (state.agents.length && !force) return state.agents;
  if (agentsPromise && !force) return agentsPromise;
  agentsPromise = api
    .agents()
    .then((data) => {
      state.agents = data.agents || [];
      emit("agents:changed", state.agents);
      return state.agents;
    })
    .finally(() => {
      agentsPromise = null;
    });
  return agentsPromise;
}

export function agentById(id) {
  return state.agents.find((agent) => agent.id === id) || null;
}

export function agentName(id) {
  return agentById(id)?.name || id || "Unassigned";
}

export function agentColor(id) {
  return agentById(id)?.color || "#5b8cff";
}

export async function refreshSystemStatus() {
  try {
    state.llmStatus = await api.llmStatus();
  } catch (error) {
    state.llmStatus = {
      provider: "unknown",
      configured_model: state.settings?.model || "unknown",
      available: false,
      reachable: false,
      model_available: false,
      models: [],
      message: error.message,
    };
  }
  emit("system:status", state.llmStatus);
  return state.llmStatus;
}

export async function refreshBadges() {
  try {
    const data = await api.approvals({ status: "pending" });
    state.pendingApprovals = data.total || 0;
  } catch {
    state.pendingApprovals = 0;
  }
  emit("badges:changed", state.pendingApprovals);
  return state.pendingApprovals;
}

export async function refreshAll() {
  await Promise.allSettled([
    loadSettings({ force: true }),
    loadAgents({ force: true }),
    refreshSystemStatus(),
    refreshBadges(),
  ]);
}

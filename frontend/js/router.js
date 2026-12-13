import { errorPanel } from "./components/ui.js";
import { closeMobileNav, updateNav, updateTopbarTitle } from "./components/layout.js";
import { matchPath } from "./routes.js";

const routes = new Map();
let currentToken = 0;
let refreshHandler = null;

export function registerRoute(path, { title, render }) {
  routes.set(path, { title, render });
}

export function refreshCurrent() {
  if (!refreshHandler) return Promise.resolve();
  return Promise.resolve(refreshHandler()).catch(() => {});
}

function parseHash() {
  const raw = location.hash.replace(/^#/, "") || "/overview";
  const [rawPath, rawQuery = ""] = raw.split("?");
  let path = rawPath || "/overview";
  if (!path.startsWith("/")) path = `/${path}`;
  if (path.length > 1 && path.endsWith("/")) path = path.slice(0, -1);
  return { path, params: new URLSearchParams(rawQuery) };
}

function resolve(path) {
  let best = null;
  let bestScore = -1;
  for (const [pattern, route] of routes) {
    const params = matchPath(pattern, path);
    if (!params) continue;
    /* Prefer the most specific pattern (fewest dynamic segments). */
    const dynamic = (pattern.match(/:/g) || []).length;
    const score = dynamic === 0 ? 1000 : 1000 - dynamic;
    if (score > bestScore) {
      best = { pattern, route, params };
      bestScore = score;
    }
  }
  return best;
}

function renderLoading(view) {
  view.innerHTML = `<div class="boot-skeleton">
    <div class="skeleton skeleton-title"></div>
    <div class="skeleton-grid">
      <div class="skeleton skeleton-card"></div>
      <div class="skeleton skeleton-card"></div>
      <div class="skeleton skeleton-card"></div>
    </div>
    <div class="skeleton skeleton-block"></div>
  </div>`;
}

async function renderCurrentRoute() {
  const { path, params } = parseHash();
  let match = resolve(path);
  if (!match) {
    const fallback = resolve("/overview");
    match = fallback;
  }
  if (!match) return;

  const { pattern, route, params: pathParams } = match;
  Object.entries(pathParams || {}).forEach(([key, value]) => {
    if (!params.has(key)) params.set(key, value);
  });

  const token = ++currentToken;
  refreshHandler = null;
  const view = document.getElementById("view");
  if (!view) return;

  closeMobileNav();
  updateNav(path);
  updateTopbarTitle(route.title);
  document.title = `${route.title} · Agentics OS`;
  window.scrollTo({ top: 0, behavior: "instant" });
  renderLoading(view);

  const ctx = {
    params,
    path,
    pattern,
    pathParams,
    isActive: () => token === currentToken,
    onRefresh: (fn) => {
      if (token === currentToken) refreshHandler = fn;
    },
  };

  try {
    await route.render(view, params, ctx);
  } catch (error) {
    if (ctx.isActive()) view.innerHTML = errorPanel(error);
  }
}

export function startRouter() {
  window.addEventListener("hashchange", renderCurrentRoute);
  if (!location.hash) {
    history.replaceState(null, "", "#/overview");
  }
  renderCurrentRoute();
}

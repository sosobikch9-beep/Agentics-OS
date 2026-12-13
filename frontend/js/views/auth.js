import { api, setToken } from "../api.js";
import { escapeHtml } from "../utils.js";
import { icon, logoMark, setButtonLoading, toast } from "../components/ui.js";

let gateElement = null;

function authMarkup({ dismissible }) {
  return `<div class="auth-gate-backdrop"></div>
    <div class="auth-card" role="dialog" aria-modal="true" aria-label="Sign in to Agentics OS">
      <div class="auth-aside">
        <a class="auth-brand" href="#/overview">
          <span class="brand-mark">${logoMark()}</span>
          <span class="brand-copy">
            <span class="brand-name">Agentics OS</span>
            <span class="brand-sub">AI company operating system <span class="version-chip">v0.5</span></span>
          </span>
        </a>
        <div class="auth-aside-copy">
          <h1>One workspace.<br>An entire executive team.</h1>
          <p>Run worldwide lead generation, an AI executive team, and a multi-tenant sales operation from a single local-first dashboard.</p>
          <ul class="auth-points">
            <li>${icon("target")}<span><strong>Lead CRM</strong> with discovery, enrichment, qualification and draft-only outreach.</span></li>
            <li>${icon("agents")}<span><strong>Executive team</strong> for CEO, CTO, COO, CFO, CMO, CRO and Research.</span></li>
            <li>${icon("shield")}<span><strong>Workspace isolation</strong> with roles and strict tenant boundaries.</span></li>
            <li>${icon("lock")}<span><strong>Simulated billing only</strong> — no payment is ever charged.</span></li>
          </ul>
        </div>
        <div class="auth-aside-foot">Local-first · SQLite · Android Termux &amp; Windows compatible</div>
      </div>

      <div class="auth-main">
        ${dismissible ? `<button class="icon-btn icon-btn-sm auth-close" type="button" data-auth-close aria-label="Close sign in">${icon("close")}</button>` : ""}
        <div class="auth-tabs" role="tablist">
          <button class="auth-tab is-active" type="button" role="tab" data-auth-tab="login">Sign in</button>
          <button class="auth-tab" type="button" role="tab" data-auth-tab="register">Create account</button>
        </div>

        <form class="auth-form" data-auth-form="login" autocomplete="on">
          <div class="field">
            <label for="auth-login-email">Email</label>
            <input id="auth-login-email" name="email" type="email" required maxlength="254" placeholder="you@company.com" autocomplete="email" />
          </div>
          <div class="field">
            <label for="auth-login-password">Password</label>
            <input id="auth-login-password" name="password" type="password" required maxlength="512" placeholder="Your password" autocomplete="current-password" />
          </div>
          <div class="auth-error" data-auth-error="login" hidden></div>
          <button class="btn btn-primary btn-block" type="submit" data-auth-submit="login">${icon("lock")}Sign in</button>
          <p class="auth-foot">Sessions are stored as random tokens; only a hash of the token is saved on the server.</p>
        </form>

        <form class="auth-form" data-auth-form="register" autocomplete="on" hidden>
          <div class="field-row cols-2">
            <div class="field">
              <label for="auth-reg-name">Your name</label>
              <input id="auth-reg-name" name="name" type="text" required maxlength="120" placeholder="Alex Founder" autocomplete="name" />
            </div>
            <div class="field">
              <label for="auth-reg-company">Workspace name</label>
              <input id="auth-reg-company" name="workspace_name" type="text" required minlength="2" maxlength="120" placeholder="Acme Corp" autocomplete="organization" />
            </div>
          </div>
          <div class="field">
            <label for="auth-reg-email">Email</label>
            <input id="auth-reg-email" name="email" type="email" required maxlength="254" placeholder="you@company.com" autocomplete="email" />
          </div>
          <div class="field">
            <label for="auth-reg-password">Password</label>
            <input id="auth-reg-password" name="password" type="password" required minlength="8" maxlength="512" placeholder="At least 8 characters" autocomplete="new-password" />
            <span class="help">Use at least 8 characters with a letter and a number. Passwords are hashed with PBKDF2-HMAC-SHA256.</span>
          </div>
          <div class="auth-error" data-auth-error="register" hidden></div>
          <button class="btn btn-primary btn-block" type="submit" data-auth-submit="register">${icon("sparkles")}Create workspace</button>
          <p class="auth-foot">New workspaces start on the Free plan. Billing is simulated and can be changed later in Billing.</p>
        </form>

        <div class="auth-legal">By continuing you confirm you will only contact people and organisations through lawful, permission-based channels. Agentics OS never sends unsolicited messages automatically.</div>
      </div>
    </div>`;
}

function setTab(mode) {
  if (!gateElement) return;
  gateElement.querySelectorAll("[data-auth-tab]").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.authTab === mode);
  });
  gateElement.querySelectorAll("[data-auth-form]").forEach((form) => {
    form.hidden = form.dataset.authForm !== mode;
  });
}

function showError(mode, message) {
  const node = gateElement?.querySelector(`[data-auth-error="${mode}"]`);
  if (!node) return;
  node.textContent = message || "";
  node.hidden = !message;
}

function finishAuth(result, message) {
  if (result?.token) setToken(result.token);
  toast(message, "success", 2200);
  window.location.reload();
}

function bind() {
  gateElement.querySelectorAll("[data-auth-tab]").forEach((button) => {
    button.addEventListener("click", () => setTab(button.dataset.authTab));
  });

  gateElement.querySelector("[data-auth-close]")?.addEventListener("click", () => closeAuthGate());

  gateElement.querySelector('[data-auth-form="login"]')?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('[data-auth-submit="login"]');
    const data = new FormData(form);
    const email = String(data.get("email") || "").trim();
    const password = String(data.get("password") || "");
    if (!email || !password) {
      showError("login", "Enter your email and password.");
      return;
    }
    showError("login", "");
    setButtonLoading(button, true);
    try {
      const result = await api.login({ email, password });
      finishAuth(result, "Signed in.");
    } catch (error) {
      showError("login", error.message);
      setButtonLoading(button, false);
    }
  });

  gateElement.querySelector('[data-auth-form="register"]')?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('[data-auth-submit="register"]');
    const data = new FormData(form);
    const body = {
      name: String(data.get("name") || "").trim(),
      workspace_name: String(data.get("workspace_name") || "").trim(),
      email: String(data.get("email") || "").trim(),
      password: String(data.get("password") || ""),
    };
    if (!body.name || !body.workspace_name || !body.email || !body.password) {
      showError("register", "Complete every field to create your workspace.");
      return;
    }
    if (body.password.length < 8) {
      showError("register", "Passwords must be at least 8 characters.");
      return;
    }
    showError("register", "");
    setButtonLoading(button, true);
    try {
      const result = await api.register(body);
      finishAuth(result, "Workspace created.");
    } catch (error) {
      showError("register", error.message);
      setButtonLoading(button, false);
    }
  });
}

export function openAuthGate({ dismissible = false, mode = "login" } = {}) {
  if (gateElement) return gateElement;
  gateElement = document.createElement("div");
  gateElement.id = "auth-gate";
  gateElement.className = "auth-gate";
  gateElement.innerHTML = authMarkup({ dismissible });
  document.body.append(gateElement);
  document.body.classList.add("auth-open");
  bind();
  setTab(mode);
  setTimeout(() => {
    const input = gateElement?.querySelector(
      mode === "register" ? "#auth-reg-name" : "#auth-login-email",
    );
    input?.focus();
  }, 40);
  return gateElement;
}

export function closeAuthGate() {
  if (!gateElement) return;
  gateElement.remove();
  gateElement = null;
  document.body.classList.remove("auth-open");
}

export function isAuthGateOpen() {
  return Boolean(gateElement);
}

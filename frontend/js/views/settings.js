import { api } from "../api.js";
import {
  loadSettings,
  refreshBadges,
  refreshSystemStatus,
  state,
} from "../store.js";
import { escapeHtml, safeHttpUrl } from "../utils.js";
import {
  icon,
  mountError,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

function connectionPanel(status) {
  const disabled = status?.provider === "disabled";
  const available = Boolean(status?.available);
  const reachable = Boolean(status?.reachable);
  const tone = disabled ? "" : available ? "callout-success" : reachable ? "callout-warn" : "callout-danger";
  const iconName = disabled ? "shield" : available ? "check" : reachable ? "alert" : "alert";
  const title = disabled
    ? "Model provider disabled"
    : available
      ? "Ollama is ready"
      : reachable
        ? "Ollama is running, but the model is missing"
        : "Ollama is unreachable";

  const baseUrl = safeHttpUrl(status?.base_url || "");
  const models = (status?.models || [])
    .slice(0, 18)
    .map((model) => `<code>${escapeHtml(model)}</code>`)
    .join("");

  return `<div class="connection-state">
    <span class="timeline-mark ${
      disabled ? "" : available ? "is-green" : reachable ? "is-amber" : "is-rose"
    }">${icon(iconName)}</span>
    <div class="connection-state-main">
      <div class="connection-state-title">${escapeHtml(title)}</div>
      <div class="connection-state-text">${escapeHtml(status?.message || "No provider status was returned.")}</div>
      <div class="connection-state-text" style="margin-top:5px">
        Provider: <span class="mono">${escapeHtml(status?.provider || "unknown")}</span>
        · Model: <span class="mono">${escapeHtml(status?.configured_model || "unknown")}</span>
        ${
          baseUrl
            ? `· Endpoint: <span class="mono">${escapeHtml(baseUrl)}</span>`
            : ""
        }
      </div>
      ${models ? `<div class="model-list">${models}</div>` : ""}
    </div>
  </div>
  <div class="callout ${tone || "callout-info"} mt-12">${icon(iconName)}<div>${
    disabled
      ? "<strong>Execution is disabled.</strong> Planning falls back to a deterministic plan and tasks fail honestly until a provider is enabled."
      : available
        ? "<strong>The configured model is installed.</strong> You can plan and execute tasks locally. Nothing is sent to a cloud provider."
        : "<strong>Planning will use the deterministic fallback and task execution will fail honestly.</strong> Start Ollama and pull the configured model before executing real work."
  }</div></div>`;
}

function environmentPanel(model) {
  const commands = [
    ["Create and activate a virtual environment", "python -m venv .venv && source .venv/bin/activate"],
    ["Install dependencies", "pip install -r requirements.txt"],
    ["Start the Agentics OS server", "python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000"],
    ["Start Ollama (separate terminal)", "ollama serve"],
    ["Pull the configured local model", `ollama pull ${model || "qwen3.5:4b"}`],
  ];
  return `<div class="settings-note">
    ${commands
      .map(
        ([label, command]) => `<div>
          <strong>${escapeHtml(label)}</strong>
          <div class="code-line mt-8" style="margin-top:6px;display:flex;align-items:center;gap:8px">
            <span style="flex:1;overflow-x:auto">${escapeHtml(command)}</span>
            <button class="icon-btn icon-btn-sm" type="button" data-copy="${escapeHtml(
              command,
            )}" title="Copy command" aria-label="Copy command">${icon("file")}</button>
          </div>
        </div>`,
      )
      .join("")}
    <div class="callout callout-info">${icon("cpu")}<div><strong>Termux note:</strong> install Rust first (<span class="mono">pkg install rust</span>), because <span class="mono">pydantic-core</span> has no prebuilt Android wheel and must compile from source. See <span class="mono">README.md</span> for full setup.</div></div>
    <div class="callout">${icon("shield")}<div>Keep the server bound to <span class="mono">127.0.0.1</span> for local use. There is no authentication layer in v0.1; do not expose it to an untrusted network.</div></div>
  </div>`;
}

export async function renderSettings(view, _params, ctx) {
  async function load() {
    try {
      ctx.onRefresh(load);
      const [settingsData, status] = await Promise.all([
        api.settings(),
        refreshSystemStatus(),
      ]);
      if (!ctx.isActive()) return;

      const settings = settingsData.settings || {};
      state.settings = settings;
      const disabled = settings.llm_provider === "disabled";

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Workspace configuration",
          title: "Settings",
          sub: "Configure the company, the local model provider, and the CEO's planning limits. No secrets are stored in source code.",
        })}

        <div class="callout callout-info mb-16">${icon("lock")}<div><strong>Local-first by design.</strong> v0.1 supports Ollama on your machine and a disabled mode. No paid service or cloud API key is required, and no external integration is enabled.</div></div>

        <div class="settings-layout">
          <div class="grid" style="gap:16px">
            <section class="panel">
              <div class="panel-head">
                <div>
                  <div class="panel-title">Company & model</div>
                  <div class="panel-sub">Settings are stored in the local SQLite database and applied to new planning and execution requests.</div>
                </div>
                ${icon("settings", "muted")}
              </div>
              <div class="panel-body">
                <form id="settings-form" class="settings-form" autocomplete="off">
                  <div class="field">
                    <label for="settings-company">Company name</label>
                    <input id="settings-company" name="company_name" type="text" required minlength="1" maxlength="80" value="${escapeHtml(
                      settings.company_name || "Agentics OS",
                    )}" />
                  </div>

                  <div class="divider"></div>

                  <div class="field-row cols-2">
                    <div class="field">
                      <label for="settings-provider">Model provider</label>
                      <select id="settings-provider" name="llm_provider">
                        <option value="ollama" ${settings.llm_provider === "ollama" ? "selected" : ""}>Ollama (local)</option>
                        <option value="disabled" ${disabled ? "selected" : ""}>Disabled</option>
                      </select>
                      <span class="help">Use Disabled to run the dashboard without any model. Plans fall back and execution fails honestly.</span>
                    </div>
                    <div class="field">
                      <label for="settings-model">Model</label>
                      <input id="settings-model" name="model" type="text" required minlength="1" maxlength="120" value="${escapeHtml(
                        settings.model || "qwen3.5:4b",
                      )}" list="model-presets" />
                      <datalist id="model-presets">
                        <option value="qwen3.5:4b"></option>
                        <option value="qwen3:4b"></option>
                        <option value="llama3.2:3b"></option>
                        <option value="mistral:7b"></option>
                      </datalist>
                      <span class="help">Must match a model already pulled in Ollama.</span>
                    </div>
                  </div>

                  <div class="field">
                    <label for="settings-url">Ollama base URL</label>
                    <input id="settings-url" name="ollama_url" type="url" required minlength="8" maxlength="300" value="${escapeHtml(
                      settings.ollama_url || "http://127.0.0.1:11434",
                    )}" placeholder="http://127.0.0.1:11434" />
                    <span class="help">Used only for local requests to Ollama. Loopback is strongly recommended.</span>
                  </div>

                  <div class="field-row cols-2">
                    <div class="field">
                      <label for="settings-temperature">Temperature</label>
                      <input id="settings-temperature" name="temperature" type="number" min="0" max="2" step="0.05" value="${escapeHtml(
                        settings.temperature ?? 0.2,
                      )}" />
                      <span class="help">Lower is more deterministic. Default 0.2.</span>
                    </div>
                    <div class="field">
                      <label for="settings-max-tokens">Max output tokens</label>
                      <input id="settings-max-tokens" name="max_tokens" type="number" min="64" max="8192" step="1" value="${escapeHtml(
                        settings.max_tokens ?? 1400,
                      )}" />
                      <span class="help">Per response. Longer outputs take more time locally.</span>
                    </div>
                  </div>

                  <div class="field-row cols-2">
                    <div class="field">
                      <label for="settings-timeout">Request timeout (seconds)</label>
                      <input id="settings-timeout" name="request_timeout" type="number" min="5" max="600" step="1" value="${escapeHtml(
                        settings.request_timeout ?? 120,
                      )}" />
                      <span class="help">Local models can take a while on first load.</span>
                    </div>
                    <div class="field">
                      <label for="settings-planner-max">CEO plan task limit</label>
                      <input id="settings-planner-max" name="planner_max_tasks" type="number" min="1" max="8" step="1" value="${escapeHtml(
                        settings.planner_max_tasks ?? 6,
                      )}" />
                      <span class="help">Maximum tasks the CEO may create per objective (1–8).</span>
                    </div>
                  </div>

                  <div class="callout">${icon("shield")}<div>External actions are always gated by human approval in v0.1. There is no setting that disables the approval gate.</div></div>

                  <div class="form-actions spread">
                    <button class="btn btn-ghost" type="button" id="settings-reset">${icon("refresh")}Reset changes</button>
                    <button class="btn btn-primary" type="submit" id="settings-save">${icon("check")}Save settings</button>
                  </div>
                </form>
              </div>
            </section>

            <section class="panel">
              <div class="panel-head">
                <div>
                  <div class="panel-title">Local model connection</div>
                  <div class="panel-sub">The test uses saved settings. Save changes first, then test.</div>
                </div>
                <button class="btn btn-secondary btn-sm" type="button" id="test-connection">${icon("cpu")}Test connection</button>
              </div>
              <div class="panel-body" id="connection-slot">
                ${connectionPanel(status)}
              </div>
            </section>
          </div>

          <aside class="settings-side">
            <section class="panel">
              <div class="panel-head">
                <div>
                  <div class="panel-title">Runtime & setup</div>
                  <div class="panel-sub">Commands for Termux, Linux, macOS, and Windows shells.</div>
                </div>
              </div>
              <div class="panel-body">
                ${environmentPanel(settings.model)}
              </div>
            </section>

            <section class="panel">
              <div class="panel-head">
                <div>
                  <div class="panel-title">Guardrails in v0.1</div>
                  <div class="panel-sub">What the system deliberately does not do.</div>
                </div>
              </div>
              <div class="panel-body">
                <div class="settings-note">
                  <div><strong>No fabricated completion.</strong> A task is completed only after a non-empty model response is stored.</div>
                  <div><strong>No external integrations.</strong> There is no email, social, payment, or deployment connector. Approval only unlocks local draft generation.</div>
                  <div><strong>No secret storage.</strong> No API keys are required for local Ollama. Do not place secrets in memory or task briefs.</div>
                  <div><strong>No authentication.</strong> Keep the dashboard on loopback until an auth layer is added.</div>
                  <div><strong>No paid services.</strong> The system runs entirely with local software.</div>
                </div>
              </div>
            </section>
          </aside>
        </div>`;

      const form = view.querySelector("#settings-form");
      const providerSelect = view.querySelector("#settings-provider");
      const connectionSlot = view.querySelector("#connection-slot");
      const saveButton = view.querySelector("#settings-save");
      const testButton = view.querySelector("#test-connection");

      const updateProviderFields = () => {
        const isDisabled = providerSelect.value === "disabled";
        ["#settings-url", "#settings-model", "#settings-temperature", "#settings-max-tokens", "#settings-timeout"]
          .map((selector) => view.querySelector(selector))
          .forEach((field) => {
            if (field) field.disabled = isDisabled;
          });
      };
      updateProviderFields();
      providerSelect.addEventListener("change", updateProviderFields);

      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const data = new FormData(form);
        const body = {
          company_name: String(data.get("company_name") || "").trim(),
          llm_provider: String(data.get("llm_provider") || "ollama"),
          ollama_url: String(data.get("ollama_url") || "").trim(),
          model: String(data.get("model") || "").trim(),
          temperature: Number(data.get("temperature")),
          max_tokens: Number(data.get("max_tokens")),
          request_timeout: Number(data.get("request_timeout")),
          planner_max_tasks: Number(data.get("planner_max_tasks")),
        };
        if (
          !body.company_name ||
          !body.model ||
          !body.ollama_url ||
          !Number.isFinite(body.temperature) ||
          !Number.isFinite(body.max_tokens) ||
          !Number.isFinite(body.request_timeout) ||
          !Number.isFinite(body.planner_max_tasks)
        ) {
          toast("Check the form: all settings are required and numbers must be valid.", "error");
          return;
        }
        setButtonLoading(saveButton, true);
        try {
          const result = await api.saveSettings(body);
          state.settings = result.settings;
          await loadSettings({ force: true });
          const status = await refreshSystemStatus();
          if (ctx.isActive()) {
            connectionSlot.innerHTML = connectionPanel(status);
          }
          toast("Settings saved and applied.", "success");
        } catch (error) {
          toast(error.message, "error", 6500);
        } finally {
          setButtonLoading(saveButton, false);
        }
      });

      view.querySelector("#settings-reset")?.addEventListener("click", () => {
        load();
      });

      testButton?.addEventListener("click", async () => {
        setButtonLoading(testButton, true);
        try {
          const status = await refreshSystemStatus();
          if (!ctx.isActive()) return;
          connectionSlot.innerHTML = connectionPanel(status);
          toast(
            status.available
              ? "Ollama is reachable and the configured model is installed."
              : status.message || "The model provider is not available.",
            status.available ? "success" : "info",
            6000,
          );
          refreshBadges();
        } catch (error) {
          toast(error.message, "error");
        } finally {
          setButtonLoading(testButton, false);
        }
      });

      view.querySelectorAll("[data-copy]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            await navigator.clipboard.writeText(button.dataset.copy);
            toast("Command copied.", "success", 2200);
          } catch {
            toast("Could not access the clipboard. Select the command and copy it manually.", "error");
          }
        });
      });
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

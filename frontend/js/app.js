import { startRouter, registerRoute, refreshCurrent } from "./router.js";
import {
  renderLayout,
  setupMobileNav,
  setupHeader,
  refreshNotifications,
  updateAccountUI,
  updateCompanyName,
  updateSystemUI,
  setPendingApprovals,
} from "./components/layout.js";
import {
  loadSession,
  onStoreEvent,
  refreshBadges,
  refreshSystemStatus,
  loadSettings,
} from "./store.js";
import { renderOverview } from "./views/overview.js";
import { renderCeo } from "./views/ceo.js";
import { renderAgents } from "./views/agents.js";
import { renderTasks } from "./views/tasks.js";
import { renderApprovals } from "./views/approvals.js";
import { renderActivity } from "./views/activity.js";
import { renderMemory } from "./views/memory.js";
import { renderSettings } from "./views/settings.js";
import { renderLeads } from "./views/leads.js";
import { renderLeadflow } from "./views/leadflow.js";
import { renderExecutive } from "./views/executive.js";
import { renderTeam } from "./views/team.js";
import { renderBilling } from "./views/billing.js";
import { renderExecution } from "./views/execution.js";
import { renderDelivery } from "./views/delivery.js";
import { renderAutomation } from "./views/automation.js";
import { renderInquiries } from "./views/inquiries.js";
import { renderClients } from "./views/clients.js";
import { renderMonitoring } from "./views/monitoring.js";
import { renderPlatform } from "./views/platform.js";
import { renderBusiness } from "./views/business.js";
import { renderIntegrations } from "./views/integrations.js";
import { renderOutcomes } from "./views/outcomes.js";
import { renderSecurity } from "./views/security.js";
import { openAuthGate } from "./views/auth.js";

function bindChrome() {
  document.getElementById("refresh-btn")?.addEventListener("click", () => {
    refreshCurrent();
    refreshSystemStatus();
    refreshBadges();
  });
  document.getElementById("system-pill")?.addEventListener("click", () => {
    location.hash = "#/settings";
  });
}

function registerRoutes() {
  registerRoute("/overview", { title: "Overview", render: renderOverview });
  registerRoute("/ceo", { title: "CEO Command Center", render: renderCeo });
  registerRoute("/executive", { title: "Executive Team", render: renderExecutive });
  registerRoute("/agents", { title: "Agent Directory", render: renderAgents });
  registerRoute("/leads", { title: "Lead Generation", render: renderLeads });
  registerRoute("/clients", { title: "CRM", render: renderClients });
  registerRoute("/clients/:key", { title: "Client Workspace", render: renderClients });
  registerRoute("/leadflow", { title: "Client Onboarding", render: renderLeadflow });
  registerRoute("/tasks", { title: "Task Manager", render: renderTasks });
  registerRoute("/approvals", { title: "Approval Center", render: renderApprovals });
  registerRoute("/activity", { title: "Activity Feed", render: renderActivity });
  registerRoute("/memory", { title: "Company Memory", render: renderMemory });
  registerRoute("/execution", { title: "Autonomous Execution", render: renderExecution });
  registerRoute("/delivery", { title: "Service Delivery", render: renderDelivery });
  registerRoute("/automation", { title: "Automation Engine", render: renderAutomation });
  registerRoute("/inquiries", { title: "Customer Inbox", render: renderInquiries });
  registerRoute("/monitoring", { title: "Monitoring & QA", render: renderMonitoring });
  registerRoute("/platform", { title: "AI Platform", render: renderPlatform });
  registerRoute("/business", { title: "Business Solutions", render: renderBusiness });
  registerRoute("/integrations", { title: "Integrations & Trust", render: renderIntegrations });
  registerRoute("/outcomes", { title: "Outcome Assurance", render: renderOutcomes });
  registerRoute("/security", { title: "Security, Privacy & Trust", render: renderSecurity });
  registerRoute("/team", { title: "Team & Access", render: renderTeam });
  registerRoute("/billing", { title: "Billing & Usage", render: renderBilling });
  registerRoute("/settings", { title: "Settings", render: renderSettings });
}

function bindSessionEvents() {
  onStoreEvent("session:changed", () => {
    updateAccountUI();
    refreshNotifications();
  });
  window.addEventListener("agentics:auth-expired", () => {
    updateAccountUI();
    openAuthGate({ dismissible: false, mode: "login" });
  });
}

async function boot() {
  renderLayout();
  setupMobileNav();
  bindChrome();
  registerRoutes();
  bindSessionEvents();

  onStoreEvent("system:status", (event) => updateSystemUI(event.detail));
  onStoreEvent("badges:changed", (event) => setPendingApprovals(event.detail));
  onStoreEvent("settings:changed", (event) => updateCompanyName(event.detail?.company_name));

  let session = null;
  try {
    session = await loadSession();
  } catch {
    // A transient server error should not lock the dashboard; the router
    // surfaces the connection error in the view instead.
    session = null;
  }
  updateAccountUI();
  setupHeader();

  const requiresAuth = session && !session.authenticated && !session.anonymous;
  if (requiresAuth) {
    openAuthGate({ dismissible: false, mode: "login" });
  }

  startRouter();

  // Non-blocking background state for the chrome.
  loadSettings()
    .then((settings) => updateCompanyName(settings?.company_name))
    .catch(() => {});
  refreshSystemStatus();
  refreshBadges();
  window.addEventListener("hashchange", () => refreshBadges());
}

boot();

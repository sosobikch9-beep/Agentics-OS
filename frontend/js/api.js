const BASE = "/api";
const TOKEN_KEY = "agentics.session.token";

export class ApiError extends Error {
  constructor(message, status = 0, data = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

/* ------------------------------------------------------------------ */
/* Session token storage                                              */
/* ------------------------------------------------------------------ */

export function getToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || null;
  } catch {
    return null;
  }
}

export function setToken(token) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* Storage can be unavailable in privacy mode; the session still works in-memory. */
  }
}

export function clearToken() {
  setToken(null);
}

function query(params = {}) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== "") search.set(key, value);
  });
  const str = search.toString();
  return str ? `?${str}` : "";
}

async function request(path, { method = "GET", body } = {}) {
  const options = {
    method,
    headers: { Accept: "application/json" },
  };
  const token = getToken();
  if (token) options.headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(`${BASE}${path}`, options);
  } catch {
    throw new ApiError("Cannot reach the Agentics OS server. Is it still running?", 0);
  }
  const text = await response.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!response.ok) {
    if (response.status === 401 && token) {
      clearToken();
      try {
        window.dispatchEvent(new CustomEvent("agentics:auth-expired"));
      } catch {
        /* ignore */
      }
    }
    let message = data?.detail;
    if (Array.isArray(message)) {
      message = message.map((item) => item.msg || JSON.stringify(item)).join("; ");
    } else if (message && typeof message === "object") {
      message = message.message || JSON.stringify(message);
    }
    throw new ApiError(message || `Request failed (HTTP ${response.status}).`, response.status, data);
  }
  return data;
}

export const api = {
  /* Health and dashboard */
  health: () => request("/health"),
  overview: (window) => request(`/overview${query({ window })}`),

  /* Command Center: derived clients, search, notifications, activity */
  clients: (params) => request(`/clients${query(params)}`),
  client: (key) => request(`/clients/${encodeURIComponent(key)}`),
  search: (q) => request(`/search${query({ q })}`),
  notifications: (params) => request(`/notifications${query(params)}`),
  commandCenterActivity: (params) =>
    request(`/command-center/activity${query(params)}`),

  /* Authentication */
  register: (body) => request("/auth/register", { method: "POST", body }),
  login: (body) => request("/auth/login", { method: "POST", body }),
  logout: () => request("/auth/logout", { method: "POST" }),
  me: () => request("/auth/me"),
  updateProfile: (body) => request("/auth/me", { method: "PATCH", body }),
  changePassword: (body) => request("/auth/password", { method: "POST", body }),
  authSessions: () => request("/auth/sessions"),
  revokeOtherSessions: () =>
    request("/auth/sessions/revoke-others", { method: "POST" }),
  revokeSession: (id) =>
    request(`/auth/sessions/${encodeURIComponent(id)}/revoke`, { method: "POST" }),

  /* Workspaces, team and onboarding */
  workspaces: () => request("/workspaces"),
  workspace: (id) => request(`/workspaces/${encodeURIComponent(id)}`),
  createWorkspace: (body) => request("/workspaces", { method: "POST", body }),
  updateWorkspace: (id, body) =>
    request(`/workspaces/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  permissions: () => request("/workspaces/permissions"),
  members: (id) => request(`/workspaces/${encodeURIComponent(id)}/members`),
  inviteMember: (id, body) =>
    request(`/workspaces/${encodeURIComponent(id)}/members`, { method: "POST", body }),
  updateMember: (id, memberId, body) =>
    request(`/workspaces/${encodeURIComponent(id)}/members/${encodeURIComponent(memberId)}`, {
      method: "PATCH",
      body,
    }),
  removeMember: (id, memberId) =>
    request(`/workspaces/${encodeURIComponent(id)}/members/${encodeURIComponent(memberId)}`, {
      method: "DELETE",
    }),
  onboarding: (id) => request(`/workspaces/${encodeURIComponent(id)}/onboarding`),
  updateOnboarding: (id, body) =>
    request(`/workspaces/${encodeURIComponent(id)}/onboarding`, { method: "POST", body }),
  switchWorkspace: (id) =>
    request(`/workspaces/${encodeURIComponent(id)}/switch`, { method: "POST" }),

  /* Billing (simulated only) */
  billingStatus: () => request("/billing/status"),
  plans: () => request("/billing/plans"),
  subscription: () => request("/billing/subscription"),
  usage: () => request("/billing/usage"),
  billingEvents: (params) => request(`/billing/events${query(params)}`),
  usageEvents: (params) => request(`/billing/usage-events${query(params)}`),
  subscribe: (body) => request("/billing/subscribe", { method: "POST", body }),

  /* Agents */
  agents: () => request("/agents"),
  agent: (id) => request(`/agents/${encodeURIComponent(id)}`),

  /* Objectives, tasks, approvals */
  objectives: (params) => request(`/objectives${query(params)}`),
  objective: (id) => request(`/objectives/${encodeURIComponent(id)}`),
  createObjective: (body) => request("/objectives", { method: "POST", body }),
  planObjective: (id, body = { use_ai: true }) =>
    request(`/objectives/${encodeURIComponent(id)}/plan`, { method: "POST", body }),
  reportObjective: (id, body = { use_ai: true }) =>
    request(`/objectives/${encodeURIComponent(id)}/report`, { method: "POST", body }),
  orchestrateObjective: (id, body = { use_ai: true }) =>
    request(`/objectives/${encodeURIComponent(id)}/orchestrate`, { method: "POST", body }),

  tasks: (params) => request(`/tasks${query(params)}`),
  task: (id) => request(`/tasks/${encodeURIComponent(id)}`),
  createTask: (body) => request("/tasks", { method: "POST", body }),
  updateTask: (id, body) => request(`/tasks/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteTask: (id) => request(`/tasks/${encodeURIComponent(id)}`, { method: "DELETE" }),
  executeTask: (id) => request(`/tasks/${encodeURIComponent(id)}/execute`, { method: "POST" }),
  cancelTask: (id) => request(`/tasks/${encodeURIComponent(id)}/cancel`, { method: "POST" }),

  approvals: (params) => request(`/approvals${query(params)}`),
  decideApproval: (id, body) =>
    request(`/approvals/${encodeURIComponent(id)}/decision`, { method: "POST", body }),

  activity: (params) => request(`/activity${query(params)}`),
  memory: (params) => request(`/memory${query(params)}`),
  createMemory: (body) => request("/memory", { method: "POST", body }),
  deleteMemory: (id) => request(`/memory/${encodeURIComponent(id)}`, { method: "DELETE" }),

  /* AI LeadFlow onboarding */
  leadflowOnboarding: () => request("/leadflow/onboarding"),
  saveLeadflowOnboarding: (body) =>
    request("/leadflow/onboarding", { method: "PUT", body }),
  completeLeadflowOnboarding: () =>
    request("/leadflow/onboarding/complete", { method: "POST" }),
  leadflowKnowledge: (params) => request(`/leadflow/knowledge${query(params)}`),
  createLeadflowKnowledge: (body) =>
    request("/leadflow/knowledge", { method: "POST", body }),
  updateLeadflowKnowledge: (id, body) =>
    request(`/leadflow/knowledge/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteLeadflowKnowledge: (id) =>
    request(`/leadflow/knowledge/${encodeURIComponent(id)}`, { method: "DELETE" }),

  /* Settings */
  settings: () => request("/settings"),
  saveSettings: (body) => request("/settings", { method: "PUT", body }),
  llmStatus: () => request("/llm/status"),

  /* Lead generation and CRM */
  leads: (params) => request(`/leads${query(params)}`),
  lead: (id) => request(`/leads/${encodeURIComponent(id)}`),
  createLead: (body) => request("/leads", { method: "POST", body }),
  updateLead: (id, body) =>
    request(`/leads/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteLead: (id) => request(`/leads/${encodeURIComponent(id)}`, { method: "DELETE" }),
  leadAnalytics: () => request("/leads/analytics"),
  leadProviders: () => request("/leads/providers"),
  importLeads: (body) => request("/leads/import", { method: "POST", body }),
  discoverLeads: (body) => request("/leads/discover", { method: "POST", body }),
  enrichLead: (id, body) =>
    request(`/leads/${encodeURIComponent(id)}/enrich`, { method: "POST", body }),
  qualifyLead: (id, body) =>
    request(`/leads/${encodeURIComponent(id)}/qualify`, { method: "POST", body }),

  campaigns: (params) => request(`/campaigns${query(params)}`),
  campaign: (id) => request(`/campaigns/${encodeURIComponent(id)}`),
  createCampaign: (body) => request("/campaigns", { method: "POST", body }),
  updateCampaign: (id, body) =>
    request(`/campaigns/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  addLeadToCampaign: (id, body) =>
    request(`/campaigns/${encodeURIComponent(id)}/leads`, { method: "POST", body }),
  campaignLeads: (id) => request(`/campaigns/${encodeURIComponent(id)}/leads`),

  outreach: (params) => request(`/outreach${query(params)}`),
  createOutreach: (body) => request("/outreach", { method: "POST", body }),
  decideOutreach: (id, body) =>
    request(`/outreach/${encodeURIComponent(id)}/decision`, { method: "POST", body }),

  /* Executive team */
  departments: () => request("/departments"),
  department: (id) => request(`/departments/${encodeURIComponent(id)}`),
  departmentTasks: (id, params) =>
    request(`/departments/${encodeURIComponent(id)}/tasks${query(params)}`),
  departmentReports: (id) => request(`/departments/${encodeURIComponent(id)}/reports`),
  departmentPerformance: (id) =>
    request(`/departments/${encodeURIComponent(id)}/performance`),
  projects: (params) => request(`/projects${query(params)}`),
  project: (id) => request(`/projects/${encodeURIComponent(id)}`),
  createProject: (body) => request("/projects", { method: "POST", body }),
  updateProject: (id, body) =>
    request(`/projects/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  runProject: (id) => request(`/projects/${encodeURIComponent(id)}/run`, { method: "POST" }),
  reviewProject: (id, body = { use_ai: true }) =>
    request(`/projects/${encodeURIComponent(id)}/review`, { method: "POST", body }),
  projectTasks: (id) => request(`/projects/${encodeURIComponent(id)}/tasks`),
  projectMessages: (id) => request(`/projects/${encodeURIComponent(id)}/messages`),
  projectReports: (id) => request(`/projects/${encodeURIComponent(id)}/reports`),
  messages: (params) => request(`/messages${query(params)}`),
  sendMessage: (body) => request("/messages", { method: "POST", body }),
  markMessageRead: (id) => request(`/messages/${encodeURIComponent(id)}/read`, { method: "POST" }),

  /* Execution layer */
  autonomyPolicy: () => request("/execution/autonomy"),
  updateAutonomyPolicy: (body) => request("/execution/autonomy", { method: "PUT", body }),
  executionTools: () => request("/execution/tools"),
  executeTool: (body) => request("/execution/tools/execute", { method: "POST", body }),
  toolExecutions: (params) => request(`/execution/tool-executions${query(params)}`),
  integrations: () => request("/execution/integrations"),
  upsertIntegration: (body) => request("/execution/integrations", { method: "POST", body }),
  workflowRuns: (params) => request(`/execution/runs${query(params)}`),
  workflowRun: (id) => request(`/execution/runs/${encodeURIComponent(id)}`),
  createWorkflowRun: (body) => request("/execution/runs", { method: "POST", body }),
  executionEvents: (params) => request(`/execution/events${query(params)}`),
  executionAlerts: (params) => request(`/execution/alerts${query(params)}`),
  resolveAlert: (id) => request(`/execution/alerts/${encodeURIComponent(id)}/resolve`, { method: "POST" }),
  serviceOrders: () => request("/execution/service-orders"),
  serviceOrder: (id) => request(`/execution/service-orders/${encodeURIComponent(id)}`),
  createServiceOrder: (body) => request("/execution/service-orders", { method: "POST", body }),
  updateServiceOrder: (id, body) => request(`/execution/service-orders/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  startServiceOrder: (id) => request(`/execution/service-orders/${encodeURIComponent(id)}/start`, { method: "POST" }),
  serviceOrderHistory: (id) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/history`),
  deliveryTasks: (id) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/tasks`),
  createDeliveryTask: (id, body) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/tasks`, {
      method: "POST",
      body,
    }),
  updateDeliveryTask: (id, taskId, body) =>
    request(
      `/execution/service-orders/${encodeURIComponent(id)}/tasks/${encodeURIComponent(taskId)}`,
      { method: "PATCH", body },
    ),
  deliveryEvidence: (id) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/evidence`),
  addDeliveryEvidence: (id, body) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/evidence`, {
      method: "POST",
      body,
    }),
  verifyDeliveryEvidence: (id, evidenceId, body = { status: "verified" }) =>
    request(
      `/execution/service-orders/${encodeURIComponent(id)}/evidence/${encodeURIComponent(evidenceId)}/verify`,
      { method: "POST", body },
    ),
  qaChecks: () => request("/execution/qa/checks"),
  createQaCheck: (body) => request("/execution/qa/checks", { method: "POST", body }),
  runDeliveryQa: (id, body = {}) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/qa/run`, {
      method: "POST",
      body,
    }),
  addDeliveryQaResult: (id, body) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/qa/results`, {
      method: "POST",
      body,
    }),
  deliveryApprovals: (id) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/approvals`),
  decideDeliveryApproval: (id, body) =>
    request(`/execution/service-orders/${encodeURIComponent(id)}/approvals`, {
      method: "POST",
      body,
    }),
  deliveryMonitoring: () => request("/execution/delivery/monitoring"),
  supportTickets: (params) => request(`/execution/support-tickets${query(params)}`),
  createSupportTicket: (body) => request("/execution/support-tickets", { method: "POST", body }),
  updateSupportTicket: (id, body) => request(`/execution/support-tickets/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  draftSupportTicket: (id) => request(`/execution/support-tickets/${encodeURIComponent(id)}/draft`, { method: "POST" }),
  monitoringHealth: () => request("/execution/monitoring/health"),
  runHealthCheck: () => request("/execution/monitoring/health/check", { method: "POST" }),
  monitoringBackups: () => request("/execution/monitoring/backups"),
  createBackup: () => request("/execution/monitoring/backups", { method: "POST" }),

  /* AI LeadFlow automation templates */
  automationTemplates: () => request("/automation/templates"),
  automationTemplate: (id) =>
    request(`/automation/templates/${encodeURIComponent(id)}`),
  validateAutomationTemplate: (id, body) =>
    request(`/automation/templates/${encodeURIComponent(id)}/validate`, {
      method: "POST",
      body,
    }),
  createAutomationRun: (id, body) =>
    request(`/automation/templates/${encodeURIComponent(id)}/runs`, {
      method: "POST",
      body,
    }),
  automationRuns: (params) => request(`/automation/runs${query(params)}`),
  automationRun: (id) => request(`/automation/runs/${encodeURIComponent(id)}`),
  automationRunEvents: (id) =>
    request(`/automation/runs/${encodeURIComponent(id)}/events`),
  automationRunAlerts: (id) =>
    request(`/automation/runs/${encodeURIComponent(id)}/alerts`),
  executeAutomationRun: (id, body = {}) =>
    request(`/automation/runs/${encodeURIComponent(id)}/execute`, {
      method: "POST",
      body,
    }),
  pauseAutomationRun: (id) =>
    request(`/automation/runs/${encodeURIComponent(id)}/pause`, { method: "POST" }),
  cancelAutomationRun: (id) =>
    request(`/automation/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),

  /* AI customer response system */
  inquiries: (params) => request(`/inquiries${query(params)}`),
  inquiry: (id) => request(`/inquiries/${encodeURIComponent(id)}`),
  createInquiry: (body) => request("/inquiries", { method: "POST", body }),
  generateInquiryDraft: (id, body = {}) =>
    request(`/inquiries/${encodeURIComponent(id)}/draft`, { method: "POST", body }),
  inquiryDrafts: (params) => request(`/inquiries/drafts${query(params)}`),
  inquiryDraft: (id) => request(`/inquiries/drafts/${encodeURIComponent(id)}`),
  decideInquiryDraft: (id, body) =>
    request(`/inquiries/drafts/${encodeURIComponent(id)}/decision`, { method: "POST", body }),
  inquiryEscalations: (params) => request(`/inquiries/escalations${query(params)}`),

  /* ------------------------------------------------------------------ */
  /* Platform transformation: AI infrastructure, jobs, business, trust */
  /* ------------------------------------------------------------------ */

  /* AI Distributed Intelligence (ADI) */
  platformOverview: () => request("/platform/overview"),
  adiOverview: () => request("/adi/overview"),
  providers: () => request("/adi/providers"),
  createProvider: (body) => request("/adi/providers", { method: "POST", body }),
  updateProvider: (id, body) =>
    request(`/adi/providers/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteProvider: (id) =>
    request(`/adi/providers/${encodeURIComponent(id)}`, { method: "DELETE" }),
  checkProvider: (id) =>
    request(`/adi/providers/${encodeURIComponent(id)}/check`, { method: "POST" }),
  aiServers: () => request("/adi/servers"),
  createAiServer: (body) => request("/adi/servers", { method: "POST", body }),
  updateAiServer: (id, body) =>
    request(`/adi/servers/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteAiServer: (id) =>
    request(`/adi/servers/${encodeURIComponent(id)}`, { method: "DELETE" }),
  checkAiServer: (id) =>
    request(`/adi/servers/${encodeURIComponent(id)}/check`, { method: "POST" }),
  aiCapacity: () => request("/adi/capacity"),
  aiRoute: (body) => request("/adi/route", { method: "POST", body }),
  aiChat: (body) => request("/adi/chat", { method: "POST", body }),
  aiUsage: () => request("/adi/usage"),
  aiRecommendations: () => request("/adi/recommendations"),
  aiUsageEvents: (params) => request(`/adi/usage-events${query(params)}`),

  /* Durable jobs, workers and capacity */
  jobs: (params) => request(`/jobs${query(params)}`),
  job: (id) => request(`/jobs/${encodeURIComponent(id)}`),
  jobStats: () => request("/jobs/stats"),
  jobDeadLetter: () => request("/jobs/dead-letter"),
  createJob: (body) => request("/jobs", { method: "POST", body }),
  jobAttempts: (id) => request(`/jobs/${encodeURIComponent(id)}/attempts`),
  jobEvents: (id) => request(`/jobs/${encodeURIComponent(id)}/events`),
  cancelJob: (id) => request(`/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  retryJob: (id) => request(`/jobs/${encodeURIComponent(id)}/retry`, { method: "POST" }),
  workers: () => request("/workers"),
  registerWorker: (body) => request("/workers", { method: "POST", body }),
  removeWorker: (id) =>
    request(`/workers/${encodeURIComponent(id)}`, { method: "DELETE" }),
  capacityPolicies: () => request("/capacity/policies"),
  saveCapacityPolicy: (body) => request("/capacity/policies", { method: "POST", body }),
  evaluateCapacity: () => request("/capacity/evaluate", { method: "POST" }),
  capacityEvents: () => request("/capacity/events"),
  capacitySummary: () => request("/capacity/summary"),

  /* Business solution engine */
  businessCategories: () => request("/business/categories"),
  businessSummary: () => request("/business/summary"),
  businessAssessments: (params) => request(`/business/assessments${query(params)}`),
  businessAssessment: (id) => request(`/business/assessments/${encodeURIComponent(id)}`),
  createAssessment: (body) => request("/business/assessments", { method: "POST", body }),
  updateAssessment: (id, body) =>
    request(`/business/assessments/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  diagnoseAssessment: (id) =>
    request(`/business/assessments/${encodeURIComponent(id)}/diagnose`, { method: "POST" }),
  architectAssessment: (id) =>
    request(`/business/assessments/${encodeURIComponent(id)}/architect`, { method: "POST" }),
  businessIntelligence: () => request("/business/intelligence"),
  businessSnapshots: (params) => request(`/business/snapshots${query(params)}`),

  /* Integrations and data trust */
  businessIntegrations: () => request("/integrations"),
  businessIntegration: (id) => request(`/integrations/${encodeURIComponent(id)}`),
  createBusinessIntegration: (body) => request("/integrations", { method: "POST", body }),
  updateBusinessIntegration: (id, body) =>
    request(`/integrations/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteBusinessIntegration: (id) =>
    request(`/integrations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  checkBusinessIntegration: (id) =>
    request(`/integrations/${encodeURIComponent(id)}/check`, { method: "POST" }),
  businessIntegrationEvents: (id) =>
    request(`/integrations/${encodeURIComponent(id)}/events`),
  dataSources: () => request("/data-sources"),
  dataSource: (id) => request(`/data-sources/${encodeURIComponent(id)}`),
  createDataSource: (body) => request("/data-sources", { method: "POST", body }),
  updateDataSource: (id, body) =>
    request(`/data-sources/${encodeURIComponent(id)}`, { method: "PATCH", body }),
  deleteDataSource: (id) =>
    request(`/data-sources/${encodeURIComponent(id)}`, { method: "DELETE" }),
  dataQuality: (params) => request(`/data-quality${query(params)}`),
  recordDataIssue: (body) => request("/data-quality", { method: "POST", body }),
  resolveDataIssue: (id) =>
    request(`/data-quality/${encodeURIComponent(id)}/resolve`, { method: "POST" }),

  /* Outcome assurance and reliability */
  outcomes: (params) => request(`/outcomes${query(params)}`),
  outcome: (id) => request(`/outcomes/${encodeURIComponent(id)}`),
  createOutcome: (body) => request("/outcomes", { method: "POST", body }),
  addOutcomeCheck: (id, body) =>
    request(`/outcomes/${encodeURIComponent(id)}/checks`, { method: "POST", body }),
  recordOutcomeCheck: (id, checkId, body) =>
    request(`/outcomes/${encodeURIComponent(id)}/checks/${encodeURIComponent(checkId)}`, {
      method: "POST",
      body,
    }),
  verifyOutcome: (id, body = {}) =>
    request(`/outcomes/${encodeURIComponent(id)}/verify`, { method: "POST", body }),
  failOutcome: (id, body = {}) =>
    request(`/outcomes/${encodeURIComponent(id)}/fail`, { method: "POST", body }),
  reliabilitySummary: () => request("/reliability/summary"),

  /* Billing extensions */
  entitlements: () => request("/billing/entitlements"),
  setEntitlement: (body) => request("/billing/entitlements", { method: "POST", body }),
  invoices: (params) => request(`/billing/invoices${query(params)}`),
  createInvoice: (body) => request("/billing/invoices", { method: "POST", body }),
  payInvoice: (id, body = {}) =>
    request(`/billing/invoices/${encodeURIComponent(id)}/pay`, { method: "POST", body }),
  voidInvoice: (id) =>
    request(`/billing/invoices/${encodeURIComponent(id)}/void`, { method: "POST" }),

  /* ------------------------------------------------------------------ */
  /* Security, privacy and trust center                                  */
  /* ------------------------------------------------------------------ */

  securityOverview: () => request("/security/overview"),
  securitySettings: () => request("/security/settings"),
  updateSecuritySettings: (body) =>
    request("/security/settings", { method: "PATCH", body }),
  dataAssets: () => request("/security/data-assets"),
  createDataAsset: (body) =>
    request("/security/data-assets", { method: "POST", body }),
  updateDataAsset: (id, body) =>
    request(`/security/data-assets/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body,
    }),
  retentionPolicies: () => request("/security/retention/policies"),
  createRetentionPolicy: (body) =>
    request("/security/retention/policies", { method: "POST", body }),
  updateRetentionPolicy: (id, body) =>
    request(`/security/retention/policies/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body,
    }),
  runRetentionPolicy: (id, body = { dry_run: true }) =>
    request(`/security/retention/policies/${encodeURIComponent(id)}/run`, {
      method: "POST",
      body,
    }),
  backupExpiry: (params) =>
    request(`/security/retention/backups/expiry${query(params)}`),
  privacyRequests: () => request("/security/privacy/requests"),
  privacyRequest: (id) =>
    request(`/security/privacy/requests/${encodeURIComponent(id)}`),
  createPrivacyRequest: (body) =>
    request("/security/privacy/requests", { method: "POST", body }),
  decidePrivacyRequest: (id, body) =>
    request(`/security/privacy/requests/${encodeURIComponent(id)}/decision`, {
      method: "POST",
      body,
    }),
  executePrivacyRequest: (id) =>
    request(`/security/privacy/requests/${encodeURIComponent(id)}/execute`, {
      method: "POST",
    }),
  secrets: () => request("/security/secrets"),
  createSecret: (body) => request("/security/secrets", { method: "POST", body }),
  rotateSecret: (id, body) =>
    request(`/security/secrets/${encodeURIComponent(id)}/rotate`, {
      method: "POST",
      body,
    }),
  checkSecretExposure: (id) =>
    request(`/security/secrets/${encodeURIComponent(id)}/exposure-check`, {
      method: "POST",
    }),
  credentialAccess: (params) =>
    request(`/security/secrets/credential-access${query(params)}`),
  validateSecurityEnv: () => request("/security/secrets/validate-env"),
  securityThreats: () => request("/security/threats"),
  updateSecurityThreat: (id, body) =>
    request(`/security/threats/${encodeURIComponent(id)}`, {
      method: "PATCH",
      body,
    }),
  securityEvents: (params) => request(`/security/events${query(params)}`),
  verifyAuditChain: () => request("/security/audit/verify"),
  securityReports: () => request("/security/reports"),
  generateSecurityReport: (body) =>
    request("/security/reports", { method: "POST", body }),
};

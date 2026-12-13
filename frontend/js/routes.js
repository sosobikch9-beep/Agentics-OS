/* Phase 8 navigation and Command Center metadata.
 *
 * This module is intentionally DOM-free so the Node test runner can import it
 * directly. The layout, router and Command Center view all read from here so
 * the navigation only has one definition.
 */

export const PRIMARY_NAV = [
  {
    path: "/overview",
    label: "Overview",
    short: "Overview",
    icon: "overview",
    description: "Unified command center for the whole workspace.",
  },
  {
    path: "/leads",
    label: "Lead Generation",
    short: "Leads",
    icon: "target",
    description: "Discover, enrich, qualify and review outreach.",
  },
  {
    path: "/clients",
    label: "CRM",
    short: "CRM",
    icon: "users",
    description: "Client profiles and unified workspace history.",
  },
  {
    path: "/inquiries",
    label: "Customer Inbox",
    short: "Inbox",
    icon: "inbox",
    description: "Customer messages, drafts and escalations.",
  },
  {
    path: "/automation",
    label: "Automation Engine",
    short: "Automation",
    icon: "workflow",
    description: "Workflow templates and execution runs.",
  },
  {
    path: "/leadflow",
    label: "Client Onboarding",
    short: "Onboarding",
    icon: "userPlus",
    description: "Customer profile and approved knowledge base.",
  },
  {
    path: "/delivery",
    label: "Service Delivery",
    short: "Delivery",
    icon: "package",
    description: "Service requests, QA, evidence and approvals.",
  },
  {
    path: "/monitoring",
    label: "Monitoring & QA",
    short: "Monitoring",
    icon: "monitor",
    description: "Alerts, health checks and QA configuration.",
  },
  {
    path: "/settings",
    label: "Settings",
    short: "Settings",
    icon: "settings",
    description: "Workspace, provider and account configuration.",
  },
];

export const ADVANCED_NAV = [
  { path: "/ceo", label: "CEO Command", icon: "ceo", description: "Objectives and CEO planning." },
  { path: "/executive", label: "Executive Team", icon: "agents", description: "Departments and projects." },
  { path: "/agents", label: "Agent Directory", icon: "bot", description: "Specialist agents and roles." },
  { path: "/tasks", label: "Task Manager", icon: "tasks", description: "Every task and its state." },
  { path: "/approvals", label: "Approval Center", icon: "approvals", badge: true, description: "Human decisions for external actions." },
  { path: "/execution", label: "Execution Layer", icon: "cpu", description: "Workflow runs, tools and events." },
  { path: "/activity", label: "Activity Feed", icon: "activity", description: "Full company activity log." },
  { path: "/memory", label: "Company Memory", icon: "memory", description: "Long-lived workspace knowledge." },
  { path: "/team", label: "Team & Access", icon: "shield", description: "Members, roles and permissions." },
  { path: "/billing", label: "Billing & Usage", icon: "chart", description: "Plan and usage records." },
];

export const PLATFORM_NAV = [
  {
    path: "/platform",
    label: "AI Platform",
    short: "Platform",
    icon: "cpu",
    description: "Providers, servers, routing, jobs and worker capacity.",
  },
  {
    path: "/business",
    label: "Business Solutions",
    short: "Solutions",
    icon: "layers",
    description: "Assess operations, diagnose problems and architect solutions.",
  },
  {
    path: "/integrations",
    label: "Integrations & Trust",
    short: "Integrations",
    icon: "workflow",
    description: "Authorised connections, health probes and data quality.",
  },
  {
    path: "/outcomes",
    label: "Outcome Assurance",
    short: "Outcomes",
    icon: "shield",
    description: "Acceptance criteria, evidence and strict verification.",
  },
];

export const SECURITY_NAV = [
  {
    path: "/security",
    label: "Security & Trust",
    short: "Security",
    icon: "shield",
    description:
      "Access, sessions, secrets, privacy requests, retention, threat map and audit evidence.",
  },
];

export const NAV_GROUPS = [
  { label: "Command", items: PRIMARY_NAV.slice(0, 5) },
  { label: "Delivery", items: PRIMARY_NAV.slice(5, 8) },
  { label: "System", items: PRIMARY_NAV.slice(8) },
  { label: "Platform", items: PLATFORM_NAV },
  { label: "Trust", items: SECURITY_NAV },
  { label: "Advanced", items: ADVANCED_NAV, collapsible: true },
];

/* Departments shown as shortcuts on the Command Center. Overview and Settings
 * are excluded because they are not operating departments. */
export const DEPARTMENT_SHORTCUTS = PRIMARY_NAV.filter(
  (item) => !["/overview", "/settings"].includes(item.path),
);

export const QUICK_ACTIONS = [
  {
    id: "create-client",
    label: "Create client",
    icon: "userPlus",
    permission: "lead.write",
    description: "Add a converted lead as a client record.",
  },
  {
    id: "create-project",
    label: "Create project",
    icon: "layers",
    permission: "project.write",
    description: "Start a project owned by a specialist team.",
  },
  {
    id: "create-request",
    label: "Create service request",
    icon: "package",
    permission: "project.write",
    description: "Capture a new customer service request.",
  },
  {
    id: "review-inquiries",
    label: "Review inquiries",
    icon: "inbox",
    permission: "lead.read",
    description: "Open the customer inbox.",
  },
  {
    id: "run-qa",
    label: "Run QA checks",
    icon: "shield",
    permission: "task.execute",
    description: "Run QA against an existing service order.",
  },
];

export const CLIENT_WORKSPACE_SECTIONS = [
  { id: "profile", label: "Profile", icon: "users" },
  { id: "knowledge", label: "Approved knowledge", icon: "memory" },
  { id: "leads", label: "Leads", icon: "target" },
  { id: "inquiries", label: "Inquiries", icon: "inbox" },
  { id: "projects", label: "Projects", icon: "layers" },
  { id: "service_orders", label: "Service requests", icon: "package" },
  { id: "workflows", label: "Workflow history", icon: "workflow" },
  { id: "delivery", label: "Delivery records", icon: "shield" },
  { id: "activity", label: "Activity", icon: "activity" },
];

export const DATE_RANGES = [
  { days: 7, label: "7 days" },
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
];

export function quickActionsFor(can) {
  const check = typeof can === "function" ? can : () => true;
  return QUICK_ACTIONS.filter((action) => !action.permission || check(action.permission));
}

/** Match an exact route or a route with `:param` segments. */
export function matchPath(pattern, path) {
  if (pattern === path) return {};
  const patternParts = String(pattern).split("/");
  const pathParts = String(path).split("/");
  if (patternParts.length !== pathParts.length) return null;
  const params = {};
  for (let index = 0; index < patternParts.length; index += 1) {
    const expected = patternParts[index];
    const actual = pathParts[index];
    if (expected.startsWith(":")) {
      if (!actual) return null;
      try {
        params[expected.slice(1)] = decodeURIComponent(actual);
      } catch {
        params[expected.slice(1)] = actual;
      }
    } else if (expected !== actual) {
      return null;
    }
  }
  return params;
}

/** Resolve the first registered route that matches a path. */
export function resolveRoute(path, patterns) {
  const list = Array.from(patterns || []);
  for (const pattern of list) {
    const params = matchPath(pattern, path);
    if (params !== null) return { pattern, params };
  }
  return null;
}

export function isPrimaryPath(path) {
  return PRIMARY_NAV.some((item) => item.path === path);
}

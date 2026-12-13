import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, timeAgo } from "../utils.js";
import {
  badge,
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  toast,
} from "../components/ui.js";

const FLOW = {
  requested: ["planned", "blocked", "cancelled", "failed"],
  planned: ["in_progress", "blocked", "cancelled", "failed"],
  in_progress: ["qa", "blocked", "cancelled", "failed"],
  qa: ["awaiting_approval", "delivered", "revision_required", "blocked", "failed"],
  awaiting_approval: ["delivered", "revision_required", "blocked", "cancelled", "failed"],
  revision_required: ["planned", "in_progress", "blocked", "cancelled", "failed"],
  blocked: ["planned", "in_progress", "qa", "cancelled", "failed"],
  failed: ["planned", "cancelled"],
  delivered: [],
  cancelled: [],
};

const TASK_FLOW = {
  pending: ["running", "blocked", "cancelled"],
  running: ["completed", "failed", "blocked", "cancelled"],
  waiting_approval: ["completed", "blocked", "cancelled"],
  blocked: ["pending", "running", "cancelled"],
  failed: ["pending"],
  completed: [],
  cancelled: [],
};

function labelize(value) {
  return String(value || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function stat(label, value) {
  return `<div class="stat-card"><div class="stat-label">${escapeHtml(label)}</div><div class="stat-value">${escapeHtml(String(value ?? 0))}</div></div>`;
}

function statusBadge(status) {
  const tone = {
    delivered: "success",
    in_progress: "info",
    planned: "info",
    qa: "warning",
    awaiting_approval: "warning",
    blocked: "danger",
    failed: "danger",
    cancelled: "muted",
    revision_required: "warning",
  }[status];
  return badge(status, `${labelize(status)}${tone ? "" : ""}`);
}

function orderRow(order) {
  const deadline = order.deadline_at
    ? `<span class="badge no-dot">Due ${escapeHtml(new Date(order.deadline_at).toLocaleDateString())}</span>`
    : "";
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(order.title)}</span>
      <span class="list-sub">${escapeHtml(order.customer_name)}${order.customer_contact ? ` · ${escapeHtml(order.customer_contact)}` : ""} · ${escapeHtml(labelize(order.service_type))} · ${escapeHtml(timeAgo(order.created_at))}</span>
      <span class="flex gap-8 items-center mt-8" style="flex-wrap:wrap">
        ${statusBadge(order.status)}
        <span class="badge no-dot">${escapeHtml(labelize(order.priority))}</span>
        ${deadline}
        ${order.approval_status && order.approval_status !== "not_requested" ? `<span class="badge no-dot">Approval: ${escapeHtml(labelize(order.approval_status))}</span>` : ""}
      </span>
    </span>
    <button class="btn btn-secondary btn-sm" type="button" data-open-order="${escapeHtml(order.id)}">Open</button>
  </div>`;
}

function monitoringPanel(summary) {
  const overdue = summary.overdue_orders || [];
  const blocked = summary.blocked_orders || [];
  const failedTasks = summary.failed_tasks || [];
  const blockedTasks = summary.blocked_tasks || [];
  const rows = [
    ...overdue.map(
      (o) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(o.title)}</span><span class="list-sub">Deadline ${escapeHtml(o.deadline_at)} · ${escapeHtml(labelize(o.status))}</span></span><span class="badge badge-priority-high">Overdue</span></div>`,
    ),
    ...blocked.map(
      (o) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(o.title)}</span><span class="list-sub">${escapeHtml(o.reason || "Blocked service order")}</span></span><span class="badge badge-blocked">Blocked</span></div>`,
    ),
    ...failedTasks.map(
      (t) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(t.title)}</span><span class="list-sub">${escapeHtml(t.error || "Task failed")}</span></span><span class="badge badge-blocked">Failed task</span></div>`,
    ),
    ...blockedTasks.map(
      (t) => `<div class="list-row"><span class="list-main"><span class="list-title">${escapeHtml(t.title)}</span><span class="list-sub">${escapeHtml(t.reason || "Blocked task")}</span></span><span class="badge badge-blocked">Blocked task</span></div>`,
    ),
  ];
  return `<section class="panel mb-16">
    <div class="panel-head"><div><div class="panel-title">Monitoring &amp; alerts</div><div class="panel-sub">Active projects, failed tasks, overdue deadlines and blocked work.</div></div>${badge(`${summary.open_alert_count || 0} open alerts`)}</div>
    <div class="panel-body">${rows.length ? `<div class="list">${rows.slice(0, 30).join("")}</div>` : emptyState({ iconName: "check", title: "No delivery alerts", text: "No overdue, blocked or failed work is currently recorded." })}</div>
  </section>`;
}

function openCreateOrderModal(onCreated) {
  const panel = openModal({
    title: "New service request",
    subtitle: "Capture the request locally. Delivery is never claimed without evidence and approval.",
    size: "modal-lg",
    body: `
      <div class="grid grid-2">
        <label>Customer name<input id="so-customer" type="text" maxlength="200" placeholder="Acme Retail" /></label>
        <label>Customer contact<input id="so-contact" type="text" maxlength="300" placeholder="ops@acme.example" /></label>
        <label>Service type<input id="so-type" type="text" maxlength="120" placeholder="website" /></label>
        <label>Priority
          <select id="so-priority"><option value="low">Low</option><option value="medium" selected>Medium</option><option value="high">High</option><option value="urgent">Urgent</option></select>
        </label>
        <label>Deadline<input id="so-deadline" type="datetime-local" /></label>
        <label>Requested by<input id="so-requested" type="text" maxlength="200" placeholder="customer" /></label>
      </div>
      <label class="mt-12">Title<input id="so-title" type="text" maxlength="200" placeholder="Build a five page website" /></label>
      <label class="mt-12">Requirements<textarea id="so-requirements" rows="6" maxlength="10000" placeholder="Deliverables, constraints and acceptance criteria…"></textarea></label>
      <div class="muted mt-8" style="font-size:0.74rem">Requests start as <strong>requested</strong>. Every lifecycle transition, QA result, evidence record and approval decision is written to the audit trail.</div>
    `,
    footer: `
      <button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="so-save">${icon("plus")}Create request</button>
    `,
  });
  panel.footerEl.querySelectorAll("[data-close]").forEach((btn) => btn.addEventListener("click", panel.close));
  panel.footerEl.querySelector("#so-save")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const body = {
      customer_name: panel.modal.querySelector("#so-customer").value.trim(),
      customer_contact: panel.modal.querySelector("#so-contact").value.trim(),
      title: panel.modal.querySelector("#so-title").value.trim(),
      service_type: panel.modal.querySelector("#so-type").value.trim() || "general",
      priority: panel.modal.querySelector("#so-priority").value,
      requested_by: panel.modal.querySelector("#so-requested").value.trim(),
      requirements: panel.modal.querySelector("#so-requirements").value.trim(),
    };
    const deadline = panel.modal.querySelector("#so-deadline").value;
    if (deadline) body.deadline_at = new Date(deadline).toISOString();
    if (!body.customer_name || !body.title) {
      toast("Enter a customer name and request title.", "error");
      return;
    }
    button.disabled = true;
    try {
      const order = await api.createServiceOrder(body);
      toast("Service request created.", "success");
      panel.close();
      onCreated?.(order);
    } catch (error) {
      toast(error?.data?.detail || error.message, "error", 7000);
      button.disabled = false;
    }
  });
}

function taskRow(task, canWrite) {
  const next = TASK_FLOW[task.status] || [];
  const actions = canWrite
    ? next
        .map(
          (status) =>
            `<button class="btn btn-ghost btn-sm" type="button" data-task-status="${escapeHtml(status)}" data-task-id="${escapeHtml(task.id)}">${escapeHtml(labelize(status))}</button>`,
        )
        .join("")
    : "";
  const deps = (task.depends_on || []).length
    ? `<span class="badge no-dot">Depends on ${task.depends_on.length}</span>`
    : "";
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(task.title)}</span>
      <span class="list-sub">${escapeHtml(task.agent_id || task.assigned_type || "unassigned")} · ${escapeHtml(task.priority)} · ${escapeHtml(timeAgo(task.created_at))}${task.blocked_reason ? ` · ${escapeHtml(task.blocked_reason)}` : ""}</span>
      <span class="flex gap-8 items-center mt-8" style="flex-wrap:wrap">${badge(task.status)}${deps}</span>
    </span>
    <span class="flex gap-8" style="flex-wrap:wrap">${actions}</span>
  </div>`;
}

function evidenceRow(evidence, canWrite) {
  const verified = evidence.verification_status === "verified";
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(evidence.title || evidence.evidence_type)}</span>
      <span class="list-sub">${escapeHtml(evidence.evidence_type)} · ${escapeHtml(evidence.reference || evidence.artifact_path || "no reference")} · ${escapeHtml(timeAgo(evidence.created_at))}</span>
      <span class="flex gap-8 items-center mt-8">${badge(evidence.verification_status)}</span>
    </span>
    ${canWrite && !verified ? `<button class="btn btn-secondary btn-sm" type="button" data-verify-evidence="${escapeHtml(evidence.id)}">${icon("check")}Verify</button>` : ""}
  </div>`;
}

function qaResultRow(result) {
  const tone = result.status === "pass" ? "badge-active" : result.status === "fail" ? "badge-blocked" : "badge-pending";
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(result.check_name)}</span>
      <span class="list-sub">${escapeHtml(result.notes || "No notes")} · ${escapeHtml(timeAgo(result.created_at))}</span>
    </span>
    <span class="badge ${tone}">${escapeHtml(labelize(result.status))}</span>
  </div>`;
}

function historyRow(entry) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(entry.from_status ? `${labelize(entry.from_status)} → ${labelize(entry.to_status)}` : labelize(entry.to_status))}</span>
      <span class="list-sub">${escapeHtml(entry.note || "No note")} · ${escapeHtml(entry.actor || "system")} · ${escapeHtml(timeAgo(entry.created_at))}</span>
    </span>
  </div>`;
}

function approvalRow(approval) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(labelize(approval.decision))}</span>
      <span class="list-sub">${escapeHtml(approval.note || "No note")} · by ${escapeHtml(approval.decided_by)} · ${escapeHtml(timeAgo(approval.created_at))}</span>
    </span>
  </div>`;
}

async function openOrderModal(orderId, onChanged) {
  const panel = openModal({
    title: "Service delivery",
    subtitle: "Loading delivery record…",
    size: "modal-lg",
    body: `<div class="loading-state">Loading service order…</div>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Close</button>`,
  });
  panel.footerEl.querySelectorAll("[data-close]").forEach((btn) => btn.addEventListener("click", panel.close));

  const canProjectWrite = can("project.write");
  const canTaskWrite = can("task.write");
  const canTaskExecute = can("task.execute");
  const canApprove = can("approval.decide");

  async function load() {
    const order = await api.serviceOrder(orderId);
    panel.modal.querySelector(".modal-sub").textContent =
      `${order.customer_name} · ${labelize(order.status)} · ${order.id}`;
    const nextStatuses = FLOW[order.status] || [];
    const transitionButtons = canProjectWrite
      ? nextStatuses
          .map(
            (status) =>
              `<button class="btn btn-ghost btn-sm" type="button" data-transition="${escapeHtml(status)}">→ ${escapeHtml(labelize(status))}</button>`,
          )
          .join("")
      : "";
    const tasks = order.tasks || [];
    const evidence = order.evidence || [];
    const qaResults = order.qa_results || [];
    const approvals = order.approvals || [];
    const history = order.history || [];
    const verifiedCount = evidence.filter((e) => e.verification_status === "verified").length;

    panel.bodyEl.innerHTML = `
      <div class="grid grid-4 mb-12">
        ${stat("Status", labelize(order.status))}
        ${stat("Tasks", tasks.length)}
        ${stat("Evidence", `${verifiedCount}/${evidence.length}`)}
        ${stat("Approval", labelize(order.approval_status))}
      </div>
      <div class="callout callout-info mb-12">${icon("shield")}<div><strong>No delivery is claimed automatically.</strong> QA must pass, evidence must be verified and, when required, a recorded human customer decision must exist before this order can move to delivered.</div></div>
      <section class="panel mb-12">
        <div class="panel-head"><div class="panel-title">Lifecycle</div>${statusBadge(order.status)}</div>
        <div class="panel-body">
          <dl class="mb-12">
            <div class="kv"><dt>Service</dt><dd>${escapeHtml(labelize(order.service_type))}</dd></div>
            <div class="kv"><dt>Customer</dt><dd>${escapeHtml(order.customer_name)}${order.customer_contact ? ` · ${escapeHtml(order.customer_contact)}` : ""}</dd></div>
            <div class="kv"><dt>Priority</dt><dd>${escapeHtml(labelize(order.priority))}</dd></div>
            <div class="kv"><dt>Deadline</dt><dd>${order.deadline_at ? escapeHtml(order.deadline_at) : "—"}</dd></div>
            <div class="kv"><dt>Requirements</dt><dd>${escapeHtml(order.requirements || "—")}</dd></div>
          </dl>
          ${transitionButtons ? `<div class="flex gap-8" style="flex-wrap:wrap">${transitionButtons}</div>` : `<div class="muted" style="font-size:0.78rem">No further lifecycle transitions are available from ${escapeHtml(labelize(order.status))}.</div>`}
        </div>
      </section>

      <section class="panel mb-12">
        <div class="panel-head"><div class="panel-title">Delivery tasks</div>${badge(`${tasks.length} tasks`)}</div>
        <div class="panel-body">
          ${tasks.length ? `<div class="list">${tasks.map((task) => taskRow(task, canTaskWrite)).join("")}</div>` : emptyState({ iconName: "tasks", title: "No tasks yet", text: "Break the request into concrete tasks before executing delivery." })}
          ${canTaskWrite ? `<div class="mt-12 grid grid-2">
            <input id="task-title" type="text" maxlength="200" placeholder="New task title" />
            <input id="task-agent" type="text" maxlength="60" placeholder="Agent id (optional)" />
          </div>
          <div class="flex gap-8 mt-8" style="flex-wrap:wrap">
            <input id="task-deps" type="text" maxlength="400" placeholder="Dependency task ids, comma separated" style="flex:1;min-width:200px" />
            <input id="task-key" type="text" maxlength="200" placeholder="Duplicate key (optional)" style="flex:1;min-width:180px" />
            <button class="btn btn-secondary btn-sm" type="button" id="task-add">${icon("plus")}Add task</button>
          </div>` : ""}
        </div>
      </section>

      <section class="panel mb-12">
        <div class="panel-head"><div class="panel-title">Delivery evidence</div>${badge(`${verifiedCount} verified`)}</div>
        <div class="panel-body">
          ${evidence.length ? `<div class="list">${evidence.map((item) => evidenceRow(item, canProjectWrite)).join("")}</div>` : emptyState({ iconName: "file", title: "No evidence", text: "Record real artifacts or references. Evidence is never fabricated." })}
          ${canProjectWrite ? `<div class="mt-12 grid grid-2">
            <input id="ev-type" type="text" maxlength="80" placeholder="Evidence type (artifact, note…)" />
            <input id="ev-title" type="text" maxlength="200" placeholder="Title" />
          </div>
          <div class="flex gap-8 mt-8" style="flex-wrap:wrap">
            <input id="ev-ref" type="text" maxlength="2000" placeholder="Source or artifact reference" style="flex:1;min-width:220px" />
            <button class="btn btn-secondary btn-sm" type="button" id="ev-add">${icon("plus")}Record evidence</button>
          </div>` : ""}
        </div>
      </section>

      <section class="panel mb-12">
        <div class="panel-head"><div class="panel-title">Quality assurance</div>${badge(`${qaResults.length} results`)}</div>
        <div class="panel-body">
          ${qaResults.length ? `<div class="list">${qaResults.slice(0, 20).map(qaResultRow).join("")}</div>` : emptyState({ iconName: "check", title: "QA not run", text: "Run QA to verify evidence, workflow completion and unresolved critical errors." })}
          <div class="flex gap-8 mt-12" style="flex-wrap:wrap">
            ${canTaskExecute ? `<button class="btn btn-secondary btn-sm" type="button" id="qa-run">${icon("play")}Run QA checks</button>` : ""}
          </div>
          ${canTaskExecute ? `<div class="mt-12 grid grid-2">
            <input id="qa-name" type="text" maxlength="200" placeholder="Manual check name" />
            <select id="qa-status"><option value="pass">Pass</option><option value="fail">Fail</option><option value="waived">Waived</option></select>
          </div>
          <div class="flex gap-8 mt-8" style="flex-wrap:wrap">
            <input id="qa-notes" type="text" maxlength="2000" placeholder="QA notes" style="flex:1;min-width:220px" />
            <button class="btn btn-ghost btn-sm" type="button" id="qa-record">Record manual result</button>
          </div>` : ""}
        </div>
      </section>

      <section class="panel mb-12">
        <div class="panel-head"><div class="panel-title">Customer delivery approval</div>${badge(labelize(order.approval_status))}</div>
        <div class="panel-body">
          <div class="callout callout-warn mb-12">${icon("lock")}<div><strong>Human decision required.</strong> Approval records a local customer decision. Agentics OS never simulates customer approval.</div></div>
          ${approvals.length ? `<div class="list mb-12">${approvals.map(approvalRow).join("")}</div>` : `<div class="muted mb-12" style="font-size:0.78rem">No approval decision recorded yet.</div>`}
          ${canApprove ? `<input id="approval-note" type="text" maxlength="2000" placeholder="Decision note (optional)" />
          <div class="flex gap-8 mt-8" style="flex-wrap:wrap">
            <button class="btn btn-primary btn-sm" type="button" data-approval="approved">${icon("check")}Approve delivery</button>
            <button class="btn btn-secondary btn-sm" type="button" data-approval="revision_requested">Request revision</button>
            <button class="btn btn-ghost btn-sm" type="button" data-approval="rejected">Reject delivery</button>
          </div>` : `<div class="muted" style="font-size:0.78rem">Your role cannot record delivery approvals.</div>`}
        </div>
      </section>

      <section class="panel">
        <div class="panel-head"><div class="panel-title">Project history</div>${badge(`${history.length} events`)}</div>
        <div class="panel-body">${history.length ? `<div class="list">${history.map(historyRow).join("")}</div>` : emptyState({ iconName: "activity", title: "No history", text: "Lifecycle events will appear here." })}</div>
      </section>
    `;

    panel.bodyEl.querySelectorAll("[data-transition]").forEach((button) => {
      button.addEventListener("click", async () => {
        const target = button.dataset.transition;
        button.disabled = true;
        try {
          const result = await api.updateServiceOrder(order.id, {
            status: target,
            note: `Transitioned to ${target} from the delivery dashboard.`,
            actor: "owner",
          });
          toast(`Service order moved to ${labelize(result.status)}.`, "success");
          await load();
          onChanged?.();
        } catch (error) {
          toast(error?.data?.detail || error.message, "error", 8000);
          button.disabled = false;
        }
      });
    });

    panel.bodyEl.querySelectorAll("[data-task-status]").forEach((button) => {
      button.addEventListener("click", async () => {
        const target = button.dataset.taskStatus;
        const taskId = button.dataset.taskId;
        const body = { status: target };
        if (target === "blocked") {
          const reason = window.prompt("Blocked reason");
          if (!reason) return;
          body.blocked_reason = reason;
        }
        if (target === "completed") {
          const reference = window.prompt(
            "Execution evidence reference (artifact, workflow run or tool execution)",
          );
          if (!reference) {
            toast("Completion requires an execution evidence reference.", "error");
            return;
          }
          body.output = window.prompt("Execution output summary") || "";
          body.execution_evidence = { reference };
        }
        if (target === "failed") {
          body.error = window.prompt("Failure reason") || "Task failed";
        }
        button.disabled = true;
        try {
          await api.updateDeliveryTask(order.id, taskId, body);
          toast(`Task marked ${labelize(target)}.`, "success");
          await load();
          onChanged?.();
        } catch (error) {
          toast(error?.data?.detail || error.message, "error", 8000);
          button.disabled = false;
        }
      });
    });

    panel.bodyEl.querySelector("#task-add")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      const title = panel.bodyEl.querySelector("#task-title").value.trim();
      const agentId = panel.bodyEl.querySelector("#task-agent").value.trim();
      const deps = panel.bodyEl.querySelector("#task-deps").value.trim();
      const key = panel.bodyEl.querySelector("#task-key").value.trim();
      if (title.length < 3) {
        toast("Enter a task title with at least 3 characters.", "error");
        return;
      }
      const body = { title };
      if (agentId) body.agent_id = agentId;
      if (deps) body.depends_on = deps.split(",").map((value) => value.trim()).filter(Boolean);
      if (key) body.duplicate_key = key;
      button.disabled = true;
      try {
        await api.createDeliveryTask(order.id, body);
        toast("Task added.", "success");
        await load();
        onChanged?.();
      } catch (error) {
        toast(error?.data?.detail || error.message, "error", 8000);
        button.disabled = false;
      }
    });

    panel.bodyEl.querySelector("#ev-add")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      const type = panel.bodyEl.querySelector("#ev-type").value.trim();
      const title = panel.bodyEl.querySelector("#ev-title").value.trim();
      const reference = panel.bodyEl.querySelector("#ev-ref").value.trim();
      if (type.length < 2) {
        toast("Enter an evidence type.", "error");
        return;
      }
      button.disabled = true;
      try {
        await api.addDeliveryEvidence(order.id, {
          evidence_type: type,
          title,
          reference,
        });
        toast("Evidence recorded. Verify it when checked.", "success");
        await load();
        onChanged?.();
      } catch (error) {
        toast(error?.data?.detail || error.message, "error", 8000);
        button.disabled = false;
      }
    });

    panel.bodyEl.querySelectorAll("[data-verify-evidence]").forEach((button) => {
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await api.verifyDeliveryEvidence(order.id, button.dataset.verifyEvidence, {
            status: "verified",
          });
          toast("Evidence verified.", "success");
          await load();
          onChanged?.();
        } catch (error) {
          toast(error?.data?.detail || error.message, "error", 8000);
          button.disabled = false;
        }
      });
    });

    panel.bodyEl.querySelector("#qa-run")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const result = await api.runDeliveryQa(order.id, { checked_by: "owner" });
        const gate = result.gate || {};
        toast(
          gate.ready
            ? "QA passed. Delivery gate is ready."
            : `QA recorded. ${gate.missing?.length || 0} missing, ${gate.failed?.length || 0} failed.`,
          gate.ready ? "success" : "info",
          7000,
        );
        await load();
        onChanged?.();
      } catch (error) {
        toast(error?.data?.detail || error.message, "error", 8000);
        button.disabled = false;
      }
    });

    panel.bodyEl.querySelector("#qa-record")?.addEventListener("click", async (event) => {
      const button = event.currentTarget;
      const name = panel.bodyEl.querySelector("#qa-name").value.trim();
      if (name.length < 2) {
        toast("Enter a manual QA check name.", "error");
        return;
      }
      button.disabled = true;
      try {
        await api.addDeliveryQaResult(order.id, {
          check_name: name,
          status: panel.bodyEl.querySelector("#qa-status").value,
          notes: panel.bodyEl.querySelector("#qa-notes").value.trim(),
          checked_by: "owner",
        });
        toast("QA result recorded.", "success");
        await load();
        onChanged?.();
      } catch (error) {
        toast(error?.data?.detail || error.message, "error", 8000);
        button.disabled = false;
      }
    });

    panel.bodyEl.querySelectorAll("[data-approval]").forEach((button) => {
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await api.decideDeliveryApproval(order.id, {
            decision: button.dataset.approval,
            note: panel.bodyEl.querySelector("#approval-note")?.value.trim() || "",
            decided_by: "customer",
          });
          toast("Delivery approval decision recorded.", "success");
          await load();
          onChanged?.();
        } catch (error) {
          toast(error?.data?.detail || error.message, "error", 8000);
          button.disabled = false;
        }
      });
    });
  }

  try {
    await load();
  } catch (error) {
    panel.bodyEl.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div>${escapeHtml(error.message)}</div></div>`;
  }
}

export async function renderDelivery(root) {
  root.innerHTML = `<div class="loading-state">Loading service delivery…</div>`;
  try {
    const [ordersRes, summary] = await Promise.all([
      api.serviceOrders(),
      api.deliveryMonitoring(),
    ]);
    const orders = ordersRes.service_orders || [];
    const byStatus = summary.orders_by_status || {};
    const inFlight =
      (byStatus.planned || 0) +
      (byStatus.in_progress || 0) +
      (byStatus.qa || 0) +
      (byStatus.awaiting_approval || 0) +
      (byStatus.revision_required || 0);
    const canProjectWrite = can("project.write");

    root.innerHTML = `${pageHead({
      eyebrow: "Service Delivery & Monitoring",
      title: "Delivery Department",
      sub: "Manage customer projects from request to verified completion with QA, evidence, approvals and operational monitoring.",
      actions: `<div class="flex gap-8">
        <button class="btn btn-secondary btn-sm" type="button" id="refresh-delivery">${icon("refresh")}Refresh</button>
        ${canProjectWrite ? `<button class="btn btn-primary btn-sm" type="button" id="new-order">${icon("plus")}New request</button>` : ""}
      </div>`,
    })}
    <div class="grid grid-4 mb-16">
      ${stat("Service orders", summary.total_orders ?? orders.length)}
      ${stat("In flight", inFlight)}
      ${stat("Blocked", (summary.blocked_orders || []).length)}
      ${stat("Open alerts", summary.open_alert_count || 0)}
    </div>
    ${monitoringPanel(summary)}
    <section class="panel">
      <div class="panel-head"><div><div class="panel-title">Service requests</div><div class="panel-sub">Customer projects and their current delivery state.</div></div>${badge(`${orders.length} orders`)}</div>
      <div class="panel-body">${orders.length ? `<div class="list">${orders.map(orderRow).join("")}</div>` : emptyState({ iconName: "inbox", title: "No service requests", text: "Create a service request to start the delivery lifecycle." })}</div>
    </section>`;

    const refresh = () => renderDelivery(root);
    root.querySelector("#refresh-delivery")?.addEventListener("click", refresh);
    root.querySelector("#new-order")?.addEventListener("click", () => openCreateOrderModal(refresh));
    root.querySelectorAll("[data-open-order]").forEach((button) => {
      button.addEventListener("click", () => openOrderModal(button.dataset.openOrder, refresh));
    });
  } catch (error) {
    mountError(root, error, () => renderDelivery(root));
  }
}

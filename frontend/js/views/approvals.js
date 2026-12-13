import { api } from "../api.js";
import { loadAgents, refreshBadges, state } from "../store.js";
import { escapeHtml, formatDate, timeAgo, truncate } from "../utils.js";
import {
  avatar,
  badge,
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

function agentFor(approval) {
  return (
    state.agents.find((agent) => agent.id === approval.agent_id) || {
      id: approval.agent_id,
      name: approval.agent_id || "Unassigned",
      color: "#5b8cff",
    }
  );
}

function pendingCard(approval) {
  const agent = agentFor(approval);
  return `<article class="approval-card" data-approval-id="${escapeHtml(approval.id)}">
    <div class="approval-card-head">
      ${avatar(agent)}
      <div style="flex:1;min-width:0">
        <div class="approval-card-title">${escapeHtml(approval.task_title || approval.summary)}</div>
        <div class="approval-card-sub">
          ${escapeHtml(agent.name)} ${approval.objective_id ? `· <a href="#/ceo?objective=${encodeURIComponent(approval.objective_id)}">parent objective</a>` : "· standalone task"}
        </div>
      </div>
      ${badge("waiting_approval", "awaiting human")}
    </div>
    <div class="approval-card-body">
      ${escapeHtml(approval.summary)}
      <div class="muted mt-8" style="font-size:.7rem">
        Requested by ${escapeHtml(approval.requested_by || "ceo")} · ${escapeHtml(timeAgo(approval.created_at))}
        · task status: ${escapeHtml(approval.task_status || "unknown")}
      </div>
    </div>
    <div class="approval-card-actions">
      <button class="btn btn-success btn-sm" type="button" data-approve="${escapeHtml(approval.id)}">${icon("check")}Approve</button>
      <button class="btn btn-danger btn-sm" type="button" data-reject="${escapeHtml(approval.id)}">${icon("x")}Reject</button>
      <a class="btn btn-ghost btn-sm" href="#/tasks?task=${encodeURIComponent(approval.task_id)}">${icon("tasks")}Inspect task</a>
    </div>
  </article>`;
}

function historyRow(approval) {
  const agent = agentFor(approval);
  return `<div class="history-row">
    <span class="timeline-mark ${approval.status === "approved" ? "is-green" : "is-rose"}">${icon(
      approval.status === "approved" ? "check" : "x",
    )}</span>
    <span class="history-main">
      <span class="history-title">${escapeHtml(approval.task_title || approval.summary)}</span>
      <span class="history-sub">
        ${escapeHtml(agent.name)} · ${escapeHtml(approval.status)} by ${escapeHtml(approval.decided_by || "human")}
        ${approval.decided_at ? `· ${escapeHtml(formatDate(approval.decided_at))}` : ""}
        ${approval.decision_note ? `· note: ${escapeHtml(truncate(approval.decision_note, 220))}` : ""}
      </span>
    </span>
    <span class="flex items-center gap-8">
      ${badge(approval.status)}
      <a class="icon-btn icon-btn-sm" href="#/tasks?task=${encodeURIComponent(approval.task_id)}" title="Open task" aria-label="Open task">${icon(
        "arrowRight",
      )}</a>
    </span>
  </div>`;
}

async function openDecision(approval, decision, { onDone } = {}) {
  const approving = decision === "approved";
  let task = null;
  try {
    task = await api.task(approval.task_id);
  } catch {
    /* Context is optional; the approval itself is authoritative. */
  }

  const context = task
    ? `<div class="task-detail-section" style="margin-top:14px">
        <div class="task-detail-label">Task brief</div>
        <div class="task-detail-text">${escapeHtml(task.description || "No task brief was provided.")}</div>
        ${
          task.approval_reason
            ? `<div class="callout callout-info mt-12">${icon("shield")}<div><strong>Why this is gated:</strong> ${escapeHtml(
                task.approval_reason,
              )}</div></div>`
            : ""
        }
      </div>`
    : "";

  const modal = openModal({
    title: approving ? "Approve external action" : "Reject external action",
    subtitle: approving
      ? "Approval unlocks the task; it does not perform the external action."
      : "Rejection cancels the task. It cannot be executed afterwards.",
    body: `<div class="callout ${approving ? "callout-warn" : "callout-danger"}">${icon(
      approving ? "shield" : "alert",
    )}<div><strong>${escapeHtml(approval.task_title || approval.summary)}</strong><br />${escapeHtml(
      approval.summary,
    )}</div></div>
      ${context}
      <div class="callout callout-info mt-16">${icon("lock")}<div><strong>v0.1 has no external integrations.</strong> Approving only clears the local gate so the agent can produce a reviewable draft. Nothing is published, sent, purchased, or deployed by this dashboard.</div></div>
      <div class="field mt-16">
        <label for="decision-note">Decision note ${approving ? "(optional)" : "(recommended)"}</label>
        <textarea id="decision-note" maxlength="1000" placeholder="${
          approving
            ? "Context for the audit trail, e.g. approved for draft only…"
            : "Why is this being rejected? The note is kept in the audit trail."
        }"></textarea>
      </div>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn ${approving ? "btn-success" : "btn-danger"}" type="button" id="decision-submit">${icon(
        approving ? "check" : "x",
      )}${approving ? "Approve task" : "Reject and cancel task"}</button>`,
  });

  const submit = modal.modal.querySelector("#decision-submit");
  const note = modal.modal.querySelector("#decision-note");
  submit?.addEventListener("click", async () => {
    setButtonLoading(submit, true);
    try {
      await api.decideApproval(approval.id, { decision, note: note.value.trim() });
      modal.close();
      toast(
        approving
          ? "Approved. The task is now pending — execute it when you are ready."
          : "Rejected. The task was cancelled and the decision was logged.",
        approving ? "success" : "info",
        6000,
      );
      await refreshBadges();
      await onDone?.();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(submit, false);
      if (error.status === 409) {
        modal.close();
        await onDone?.();
      }
    }
  });
}

export async function renderApprovals(view, params, ctx) {
  let mode = params.get("tab") === "history" ? "history" : "pending";

  async function load() {
    try {
      ctx.onRefresh(load);
      const [, data] = await Promise.all([loadAgents(), api.approvals({ limit: 300 })]);
      if (!ctx.isActive()) return;

      const approvals = data.approvals || [];
      const pending = approvals.filter((item) => item.status === "pending");
      const decided = approvals.filter((item) => item.status !== "pending");
      const shown = mode === "pending" ? pending : decided;

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Human in the loop",
          title: "Approval Center",
          sub: "External actions are blocked until a human decides. Approving a task unlocks execution; it never performs the external action by itself.",
        })}

        <div class="callout callout-warn mb-16">${icon("shield")}<div><strong>The gate is deliberately not configurable in v0.1.</strong> There is no bypass setting. Rejecting an approval cancels the task and records the decision in the audit trail.</div></div>

        <div class="toolbar">
          <div class="tabs" role="tablist" aria-label="Approval views">
            <button class="tab ${mode === "pending" ? "is-active" : ""}" type="button" data-tab="pending" role="tab" aria-selected="${
              mode === "pending"
            }">Pending <span class="count">${pending.length}</span></button>
            <button class="tab ${mode === "history" ? "is-active" : ""}" type="button" data-tab="history" role="tab" aria-selected="${
              mode === "history"
            }">Decision history <span class="count">${decided.length}</span></button>
          </div>
          <span class="toolbar-spacer"></span>
          <button class="btn btn-secondary btn-sm" type="button" id="refresh-approvals">${icon("refresh")}Refresh</button>
        </div>

        <section class="panel">
          <div class="panel-head">
            <div>
              <div class="panel-title">${mode === "pending" ? "Waiting for a human decision" : "Decided approvals"}</div>
              <div class="panel-sub">${
                mode === "pending"
                  ? "Each card is a real approval record tied to a stored task."
                  : "Approved and rejected records, newest first, with the human's note."
              }</div>
            </div>
            ${badge(mode === "pending" ? "waiting_approval" : "approved", `${shown.length} record${shown.length === 1 ? "" : "s"}`)}
          </div>
          <div class="panel-body">
            ${
              shown.length
                ? mode === "pending"
                  ? `<div class="approval-list">${shown.map(pendingCard).join("")}</div>`
                  : `<div class="list">${shown.map(historyRow).join("")}</div>`
                : emptyState({
                    iconName: mode === "pending" ? "shield" : "activity",
                    title: mode === "pending" ? "No pending approvals" : "No decisions yet",
                    text:
                      mode === "pending"
                        ? "The human gate is clear. Tasks that need approval will appear here before they can run."
                        : "Approved and rejected approvals will be recorded here.",
                    action:
                      mode === "pending"
                        ? `<a class="btn btn-secondary btn-sm" href="#/tasks">${icon("tasks")}Browse tasks</a>`
                        : "",
                  })
            }
          </div>
        </section>`;

      view.querySelectorAll("[data-tab]").forEach((tab) => {
        tab.addEventListener("click", () => {
          mode = tab.dataset.tab === "history" ? "history" : "pending";
          // Keep the tab in the hash so a reload restores the same view.
          history.replaceState(null, "", `#/approvals${mode === "history" ? "?tab=history" : ""}`);
          load();
        });
      });

      view.querySelector("#refresh-approvals")?.addEventListener("click", load);

      view.querySelectorAll("[data-approve], [data-reject]").forEach((button) => {
        button.addEventListener("click", () => {
          const approvalId = button.dataset.approve || button.dataset.reject;
          const approval = approvals.find((item) => item.id === approvalId);
          if (!approval) {
            toast("This approval is no longer available. Refresh the list.", "error");
            return;
          }
          const decision = button.dataset.approve ? "approved" : "rejected";
          button.disabled = true;
          openDecision(approval, decision, {
            onDone: async () => {
              await load();
            },
          }).catch((error) => {
            button.disabled = false;
            toast(error.message, "error");
          });
        });
      });
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

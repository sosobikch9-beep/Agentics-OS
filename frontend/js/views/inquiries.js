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

function labelize(value) {
  return String(value || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function stat(label, value) {
  return `<div class="stat-card"><div class="stat-label">${escapeHtml(label)}</div><div class="stat-value">${escapeHtml(String(value ?? 0))}</div></div>`;
}

function urgencyBadge(urgency) {
  const value = String(urgency || "normal");
  if (value === "high") return `<span class="badge badge-priority-high">High urgency</span>`;
  return `<span class="badge no-dot">${escapeHtml(labelize(value))} urgency</span>`;
}

function simulatedBadge(draft) {
  return draft.simulated
    ? `<span class="badge badge-ai">Simulated</span>`
    : `<span class="badge badge-local">Model draft · local</span>`;
}

function confidenceMeter(draft) {
  const value = Math.max(0, Math.min(1, Number(draft.confidence || 0)));
  const tone = value >= 0.75 ? "high" : value >= 0.55 ? "medium" : "low";
  return `<div class="confidence-meter confidence-${tone}" title="Model confidence">
    <span class="confidence-fill" style="width:${Math.round(value * 100)}%"></span>
  </div>
  <div class="muted" style="font-size:0.72rem">Confidence ${(value * 100).toFixed(0)}% · ${escapeHtml(labelize(draft.confidence_label || tone))}</div>`;
}

function inquiryRow(inquiry) {
  const duplicate = inquiry.duplicate_of_id
    ? `<span class="badge badge-blocked">Possible duplicate</span>`
    : "";
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(inquiry.subject || "Customer inquiry")}</span>
      <span class="list-sub">${escapeHtml(inquiry.customer_name || "Unknown customer")}${inquiry.customer_email ? ` · ${escapeHtml(inquiry.customer_email)}` : ""} · ${escapeHtml(labelize(inquiry.channel))} · ${escapeHtml(timeAgo(inquiry.created_at))}</span>
      <span class="flex gap-8 items-center mt-8" style="flex-wrap:wrap">
        ${badge(inquiry.status)}
        <span class="badge no-dot">${escapeHtml(labelize(inquiry.category))}</span>
        <span class="badge no-dot">${escapeHtml(labelize(inquiry.intent))}</span>
        ${urgencyBadge(inquiry.urgency)}
        ${duplicate}
      </span>
    </span>
    <button class="btn btn-secondary btn-sm" type="button" data-open-inquiry="${escapeHtml(inquiry.id)}">Open</button>
  </div>`;
}

function draftSummaryRow(draft, subject) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(subject || "Response draft")}</span>
      <span class="list-sub">${draft.sent ? "Marked sent" : "Not sent"} · ${escapeHtml(timeAgo(draft.created_at))}${draft.escalation_reason ? ` · ${escapeHtml(draft.escalation_reason.slice(0, 90))}` : ""}</span>
      <span class="flex gap-8 items-center mt-8" style="flex-wrap:wrap">
        ${badge(draft.status)}
        ${simulatedBadge(draft)}
        ${draft.auto_reply_enabled ? `<span class="badge badge-blocked">Auto-reply flag on</span>` : ""}
      </span>
    </span>
    <button class="btn btn-ghost btn-sm" type="button" data-open-inquiry="${escapeHtml(draft.inquiry_id)}">View</button>
  </div>`;
}

function escalationRow(draft) {
  return `<div class="list-row">
    <span class="list-main">
      <span class="list-title">${escapeHtml(draft.inquiry_subject || "Escalated inquiry")}</span>
      <span class="list-sub">${escapeHtml(draft.customer_name || "Unknown customer")} · ${escapeHtml(labelize(draft.urgency))} · ${escapeHtml(draft.escalation_reason || "Needs human review")}</span>
    </span>
    <button class="btn btn-secondary btn-sm" type="button" data-open-inquiry="${escapeHtml(draft.inquiry_id)}">Review</button>
  </div>`;
}

function draftCard(draft, canDecide) {
  const refs = draft.supporting_knowledge || [];
  const missing = draft.missing_information || [];
  const refList = refs.length
    ? `<ul class="inquiry-refs">${refs.map((item) => `<li><strong>${escapeHtml(labelize(item.kind))}</strong> · ${escapeHtml(item.title || "")}<div class="muted">${escapeHtml(item.content || "")}</div></li>`).join("")}</ul>`
    : `<div class="muted" style="font-size:0.78rem">No approved knowledge records support this draft.</div>`;
  const missingBlock = missing.length
    ? `<div class="callout callout-warn mt-8">${icon("alert")}<div><strong>Missing information</strong><ul style="margin:6px 0 0 18px">${missing.map((item) => `<li>${escapeHtml(item)}</li>`).join("")}</ul></div></div>`
    : "";
  const escalation = draft.escalation_reason
    ? `<div class="callout callout-danger mt-8">${icon("alert")}<div><strong>Escalated for human review</strong><div>${escapeHtml(draft.escalation_reason)}</div></div></div>`
    : "";
  const decided = ["approved", "rejected"].includes(draft.status);
  return `<section class="panel mb-12">
    <div class="panel-head">
      <div>
        <div class="panel-title">Response draft</div>
        <div class="panel-sub">${escapeHtml(draft.provider || "provider")} · ${escapeHtml(draft.model || "model")} · ${escapeHtml(timeAgo(draft.created_at))}</div>
      </div>
      <div class="flex gap-8 items-center" style="flex-wrap:wrap">
        ${badge(draft.status)}
        ${simulatedBadge(draft)}
      </div>
    </div>
    <div class="panel-body">
      ${confidenceMeter(draft)}
      <div class="inquiry-draft-body mt-12">${escapeHtml(draft.suggested_response || "")}</div>
      <div class="callout callout-info mt-12">${icon("shield")}<div><strong>${draft.sent ? "Send state recorded" : "Not sent."}</strong> Approval records a local decision only. Agentics OS never sends email, SMS or social messages from this screen.</div></div>
      <div class="mt-12">
        <div class="list-title mb-8">Supporting approved knowledge</div>
        ${refList}
      </div>
      ${missingBlock}
      ${escalation}
      ${canDecide && !decided ? `<div class="form-actions mt-12">
        <button class="btn btn-secondary btn-sm" type="button" data-reject-draft="${escapeHtml(draft.id)}">${icon("close")}Reject</button>
        <button class="btn btn-primary btn-sm" type="button" data-approve-draft="${escapeHtml(draft.id)}">${icon("check")}Approve draft</button>
      </div>` : ""}
    </div>
  </section>`;
}

function openCaptureModal(onCreated) {
  const panel = openModal({
    title: "Capture customer inquiry",
    subtitle: "Store the inquiry locally. No reply is sent automatically.",
    size: "modal-lg",
    body: `
      <div class="callout callout-info mb-12">${icon("shield")}<div><strong>Draft-only by default.</strong> Capture stores the message in your workspace. Generating a draft never contacts the customer and never sends a message.</div></div>
      <div class="grid grid-2">
        <label>Customer name<input id="inq-name" type="text" maxlength="160" placeholder="Dana Smith" /></label>
        <label>Customer email<input id="inq-email" type="email" maxlength="320" placeholder="dana@example.com" /></label>
        <label>Channel
          <select id="inq-channel">
            <option value="email">Email</option>
            <option value="phone">Phone</option>
            <option value="sms">SMS</option>
            <option value="website">Website</option>
            <option value="form">Form</option>
            <option value="social">Social</option>
            <option value="other">Other</option>
          </select>
        </label>
        <label>Lead ID (optional)<input id="inq-lead" type="text" maxlength="64" placeholder="Existing workspace lead id" /></label>
      </div>
      <label class="mt-12">Subject<input id="inq-subject" type="text" maxlength="200" placeholder="What is the customer asking about?" /></label>
      <label class="mt-12">Message<textarea id="inq-message" rows="7" maxlength="8000" placeholder="Paste the customer's message here…"></textarea></label>
      <div class="muted mt-8" style="font-size:0.74rem">Inquiries are categorized and scored locally for intent and urgency. Suspected duplicates are flagged, not deleted.</div>
    `,
    footer: `
      <button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="inq-save">${icon("plus")}Capture inquiry</button>
    `,
  });

  panel.footerEl.querySelectorAll("[data-close]").forEach((btn) => btn.addEventListener("click", panel.close));
  panel.footerEl.querySelector("#inq-save")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const leadId = panel.modal.querySelector("#inq-lead").value.trim();
    const body = {
      customer_name: panel.modal.querySelector("#inq-name").value.trim(),
      customer_email: panel.modal.querySelector("#inq-email").value.trim(),
      channel: panel.modal.querySelector("#inq-channel").value,
      subject: panel.modal.querySelector("#inq-subject").value.trim(),
      message: panel.modal.querySelector("#inq-message").value.trim(),
    };
    if (leadId) body.lead_id = leadId;
    if (!body.message) {
      toast("Enter the customer message before capturing.", "error");
      return;
    }
    button.disabled = true;
    try {
      const inquiry = await api.createInquiry(body);
      toast(
        inquiry.duplicate_detected
          ? "Inquiry captured. A possible duplicate was flagged."
          : "Inquiry captured locally.",
        "success",
      );
      panel.close();
      onCreated?.(inquiry);
    } catch (error) {
      toast(error?.data?.detail || error.message, "error", 7000);
      button.disabled = false;
    }
  });
}

async function openInquiryModal(inquiryId, refresh) {
  const panel = openModal({
    title: "Customer inquiry",
    subtitle: "Loading inquiry…",
    size: "modal-lg",
    body: `<div class="loading-state">Loading inquiry…</div>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Close</button>`,
  });

  async function load() {
    try {
      const inquiry = await api.inquiry(inquiryId);
      panel.modal.querySelector(".modal-sub").textContent =
        `${inquiry.customer_name || "Unknown customer"} · ${labelize(inquiry.status)} · ${inquiry.id}`;
      const drafts = inquiry.drafts || [];
      const canWrite = can("lead.write");
      const canDecide = can("approval.decide");

      panel.bodyEl.innerHTML = `
        <div class="grid grid-3 mb-12">
          ${stat("Status", labelize(inquiry.status))}
          ${stat("Category", labelize(inquiry.category))}
          ${stat("Drafts", drafts.length)}
        </div>
        <div class="callout ${inquiry.urgency === "high" ? "callout-warn" : "callout-info"} mb-12">
          ${icon(inquiry.urgency === "high" ? "alert" : "inbox")}
          <div>
            <strong>${escapeHtml(labelize(inquiry.intent))} · ${escapeHtml(labelize(inquiry.urgency))} urgency</strong>
            <div class="muted">${escapeHtml(inquiry.duplicate_of_id ? "Possible duplicate of an earlier inquiry." : "Stored locally in this workspace.")}</div>
          </div>
        </div>
        <dl class="mb-12">
          <div class="kv"><dt>Customer</dt><dd>${escapeHtml(inquiry.customer_name || "—")}</dd></div>
          <div class="kv"><dt>Email</dt><dd>${escapeHtml(inquiry.customer_email || "—")}</dd></div>
          <div class="kv"><dt>Channel</dt><dd>${escapeHtml(labelize(inquiry.channel))}</dd></div>
          <div class="kv"><dt>Lead</dt><dd>${escapeHtml(inquiry.lead_id || "—")}</dd></div>
          <div class="kv"><dt>Received</dt><dd>${escapeHtml(timeAgo(inquiry.created_at))}</dd></div>
        </dl>
        <section class="panel mb-12">
          <div class="panel-head"><div class="panel-title">${escapeHtml(inquiry.subject || "Inquiry message")}</div>${urgencyBadge(inquiry.urgency)}</div>
          <div class="panel-body"><div class="inquiry-message">${escapeHtml(inquiry.message || "")}</div></div>
        </section>
        <div class="list-title mb-8">Response drafts</div>
        ${drafts.length ? drafts.map((draft) => draftCard(draft, canDecide)).join("") : `<div class="panel"><div class="panel-body">${emptyState({ iconName: "bot", title: "No draft yet", text: "Generate a grounded draft from approved business knowledge. Nothing will be sent." })}</div></div>`}
      `;

      panel.footerEl.innerHTML = `
        <button class="btn btn-ghost" type="button" data-close>Close</button>
        ${canWrite ? `<button class="btn btn-secondary" type="button" id="inq-generate">${icon("sparkles")}Generate draft</button>` : ""}
      `;
      panel.footerEl.querySelectorAll("[data-close]").forEach((btn) => btn.addEventListener("click", panel.close));

      panel.footerEl.querySelector("#inq-generate")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          const draft = await api.generateInquiryDraft(inquiry.id, { use_ai: true });
          toast(
            draft.simulated
              ? "Simulated draft generated. Review it before any use."
              : draft.status === "escalated"
                ? "Draft generated and escalated for human review."
                : "Grounded draft generated locally.",
            draft.status === "escalated" ? "info" : "success",
          );
          await load();
          refresh?.();
        } catch (error) {
          toast(error?.data?.detail || error.message, "error", 7000);
          button.disabled = false;
        }
      });

      panel.bodyEl.querySelectorAll("[data-approve-draft],[data-reject-draft]").forEach((button) => {
        button.addEventListener("click", async () => {
          const decision = button.dataset.approveDraft ? "approved" : "rejected";
          const draftId = button.dataset.approveDraft || button.dataset.rejectDraft;
          button.disabled = true;
          try {
            const result = await api.decideInquiryDraft(draftId, {
              decision,
              note: "",
              decided_by: "owner",
            });
            toast(
              result.sent
                ? "Decision recorded."
                : `Draft ${decision} locally. No message was sent.`,
              "success",
            );
            await load();
            refresh?.();
          } catch (error) {
            toast(error?.data?.detail || error.message, "error", 7000);
            button.disabled = false;
          }
        });
      });
    } catch (error) {
      panel.bodyEl.innerHTML = `<div class="callout callout-danger">${icon("alert")}<div>${escapeHtml(error.message)}</div></div>`;
    }
  }

  await load();
}

export async function renderInquiries(root) {
  root.innerHTML = `<div class="loading-state">Loading customer inquiries…</div>`;
  try {
    const [inboxRes, draftsRes, escalationsRes] = await Promise.all([
      api.inquiries({ limit: 200 }),
      api.inquiryDrafts({ limit: 200 }),
      api.inquiryEscalations({ limit: 100 }),
    ]);
    const inquiries = inboxRes.inquiries || [];
    const drafts = draftsRes.drafts || [];
    const escalations = escalationsRes.escalations || [];
    const subjects = new Map(inquiries.map((item) => [item.id, item.subject]));
    const pendingDrafts = drafts.filter((draft) => ["draft", "escalated"].includes(draft.status)).length;
    const simulated = drafts.filter((draft) => draft.simulated).length;
    const canWrite = can("lead.write");

    root.innerHTML = `${pageHead({
      eyebrow: "AI Customer Response",
      title: "Customer Inbox",
      sub: "Triage incoming inquiries, ground drafts in approved business knowledge, and keep every external reply behind human approval.",
      actions: `<div class="flex gap-8">
        <button class="btn btn-secondary btn-sm" type="button" id="refresh-inquiries">${icon("refresh")}Refresh</button>
        ${canWrite ? `<button class="btn btn-primary btn-sm" type="button" id="capture-inquiry">${icon("plus")}Capture inquiry</button>` : ""}
      </div>`,
    })}
    <div class="callout callout-info mb-16">${icon("shield")}<div><strong>Draft-only. No messages are sent.</strong> Responses use approved business information only. Missing prices, unclear policies and sensitive issues are escalated for a human. Simulated drafts are explicitly labelled.</div></div>
    <div class="grid grid-4 mb-16">
      ${stat("Inquiries", inquiries.length)}
      ${stat("Pending drafts", pendingDrafts)}
      ${stat("Escalations", escalations.length)}
      ${stat("Simulated drafts", simulated)}
    </div>

    <section class="panel mb-16">
      <div class="panel-head"><div><div class="panel-title">Inquiry inbox</div><div class="panel-sub">Most recent incoming customer messages, categorized and scored locally.</div></div>${badge(`${inquiries.length} inquiries`)}</div>
      <div class="panel-body">${inquiries.length ? `<div class="list">${inquiries.map(inquiryRow).join("")}</div>` : emptyState({ iconName: "inbox", title: "No inquiries yet", text: "Capture an incoming customer message to start a grounded response draft." })}</div>
    </section>

    <section class="panel mb-16">
      <div class="panel-head"><div><div class="panel-title">Escalation queue</div><div class="panel-sub">Drafts that need a human because of missing knowledge, low confidence, complaints or sensitive requests.</div></div>${badge(`${escalations.length} open`)}</div>
      <div class="panel-body">${escalations.length ? `<div class="list">${escalations.map(escalationRow).join("")}</div>` : emptyState({ iconName: "check", title: "No escalations", text: "Nothing is waiting for human review right now." })}</div>
    </section>

    <section class="panel">
      <div class="panel-head"><div><div class="panel-title">Response history</div><div class="panel-sub">Local drafts and human decisions. Nothing in this list has been sent externally.</div></div>${badge(`${drafts.length} drafts`)}</div>
      <div class="panel-body">${drafts.length ? `<div class="list">${drafts.map((draft) => draftSummaryRow(draft, subjects.get(draft.inquiry_id))).join("")}</div>` : emptyState({ iconName: "activity", title: "No response drafts", text: "Open an inquiry and generate a grounded draft when you are ready." })}</div>
    </section>`;

    const refresh = () => renderInquiries(root);
    root.querySelector("#refresh-inquiries")?.addEventListener("click", refresh);
    root.querySelector("#capture-inquiry")?.addEventListener("click", () => openCaptureModal(refresh));
    root.querySelectorAll("[data-open-inquiry]").forEach((button) => {
      button.addEventListener("click", () => openInquiryModal(button.dataset.openInquiry, refresh));
    });
  } catch (error) {
    mountError(root, error, () => renderInquiries(root));
  }
}

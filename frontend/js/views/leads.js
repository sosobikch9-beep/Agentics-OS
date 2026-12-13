import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml, formatDate, timeAgo } from "../utils.js";
import {
  badge,
  confirmDialog,
  emptyState,
  icon,
  mountError,
  openDrawer,
  openModal,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

const LEAD_STAGES = [
  "discovered",
  "researching",
  "qualified",
  "unqualified",
  "contact_ready",
  "outreach_drafted",
  "awaiting_approval",
  "contacted",
  "responded",
  "interested",
  "not_interested",
  "converted",
  "archived",
];
const LEAD_STATUSES = [
  "new",
  "contacted",
  "replied",
  "interested",
  "not_interested",
  "converted",
  "archived",
];
const CAMPAIGN_STATUSES = ["draft", "validated", "running", "completed", "failed", "cancelled"];
const CAMPAIGN_STAGES = [
  "targeted",
  "researching",
  "contact_ready",
  "contacted",
  "responded",
  "interested",
  "converted",
  "not_interested",
];

function labelize(value) {
  return String(value || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function optionList(values, selected) {
  return values
    .map(
      (value) =>
        `<option value="${escapeHtml(value)}" ${value === selected ? "selected" : ""}>${escapeHtml(
          labelize(value),
        )}</option>`,
    )
    .join("");
}

function scoreChip(score) {
  if (score === null || score === undefined) {
    return `<span class="chip chip-muted">Unscored</span>`;
  }
  const value = Number(score);
  const tone = value >= 70 ? "chip-green" : value >= 40 ? "chip-amber" : "chip-rose";
  return `<span class="chip ${tone}"><strong>${value}</strong>/100</span>`;
}

function tabs(active) {
  const items = [
    ["leads", "Leads"],
    ["campaigns", "Campaigns"],
    ["outreach", "Outreach drafts"],
    ["analytics", "Pipeline analytics"],
  ];
  return `<div class="tabs" role="tablist" aria-label="Lead generation views">${items
    .map(
      ([key, label]) =>
        `<button class="tab ${active === key ? "is-active" : ""}" type="button" data-lead-tab="${key}" role="tab" aria-selected="${
          active === key
        }">${label}</button>`,
    )
    .join("")}</div>`;
}

/* ------------------------------------------------------------------ */
/* Lead detail drawer                                                 */
/* ------------------------------------------------------------------ */

function qualificationResultBody(qualification) {
  const factors = Array.isArray(qualification?.factors) ? qualification.factors : [];
  const limitations = Array.isArray(qualification?.limitations) ? qualification.limitations : [];
  const confidence = qualification?.confidence || {};
  const dataQuality = qualification?.data_quality || {};
  const present = Array.isArray(dataQuality.fields_present) ? dataQuality.fields_present : [];
  const missing = Array.isArray(dataQuality.fields_missing) ? dataQuality.fields_missing : [];

  const factorRows = factors.length
    ? `<div class="table-wrap mt-12"><table class="table">
        <thead><tr><th>Factor</th><th>Score</th><th>Rationale</th></tr></thead>
        <tbody>${factors
          .map(
            (factor) => `<tr>
              <td><strong>${escapeHtml(factor.label || labelize(factor.key || ""))}</strong></td>
              <td>${escapeHtml(String(factor.score ?? 0))}/${escapeHtml(String(factor.max ?? 0))}</td>
              <td class="muted">${escapeHtml(factor.rationale || "—")}</td>
            </tr>`,
          )
          .join("")}</tbody>
      </table></div>`
    : `<div class="callout mt-12">${icon("alert")}<div>No factor breakdown was stored for this qualification.</div></div>`;

  const limitationItems = limitations.length
    ? `<ul class="muted" style="margin:8px 0 0 18px">${limitations
        .map((item) => `<li>${escapeHtml(item)}</li>`)
        .join("")}</ul>`
    : `<p class="muted mt-8">No limitations were recorded.</p>`;

  return `<div>
    <div class="flex flex-wrap gap-8 mb-12">
      ${scoreChip(qualification?.score)}
      ${badge(qualification?.mode || "heuristic")}
      ${confidence.level ? `<span class="chip chip-muted">Confidence: <strong>${escapeHtml(String(confidence.level))}</strong></span>` : ""}
    </div>
    <div class="callout callout-info">${icon("cpu")}<div><strong>Transparent score.</strong> ${escapeHtml(qualification?.disclaimer || "This is a transparent fit score based on stored public fields and supplied criteria. It is not a claim of purchase intent.")}</div></div>
    ${factorRows}
    <div class="task-detail-label mt-16">Confidence / data quality</div>
    <div class="kv mt-8">
      <div><span>Confidence</span><strong>${escapeHtml(labelize(confidence.level || "unknown"))}${confidence.score !== undefined ? ` (${escapeHtml(String(confidence.score))}%)` : ""}</strong></div>
      <div><span>Fields present</span><strong>${present.length ? escapeHtml(present.join(", ")) : "—"}</strong></div>
      <div><span>Fields missing</span><strong>${missing.length ? escapeHtml(missing.join(", ")) : "—"}</strong></div>
    </div>
    ${Array.isArray(confidence.notes) && confidence.notes.length ? `<ul class="muted" style="margin:8px 0 0 18px">${confidence.notes.map((note) => `<li>${escapeHtml(note)}</li>`).join("")}</ul>` : ""}
    <div class="task-detail-label mt-16">Limitations</div>
    ${limitationItems}
  </div>`;
}

function leadDrawerBody(lead) {
  const editable = can("lead.write");
  const draftable = can("lead.write");
  return `<div class="agent-drawer-section">
    <div class="flex flex-wrap gap-8 mb-12">
      ${badge(lead.stage)}
      ${badge(lead.status)}
      ${badge(lead.verification_status)}
      ${scoreChip(lead.score)}
      ${lead.is_duplicate ? `<span class="badge badge-failed no-dot">${icon("alert")}possible duplicate</span>` : ""}
    </div>
    <div class="kv">
      <div><span>Domain</span><strong>${escapeHtml(lead.domain || "—")}</strong></div>
      <div><span>Industry</span><strong>${escapeHtml(lead.industry || "—")}</strong></div>
      <div><span>Location</span><strong>${escapeHtml([lead.city, lead.region, lead.country].filter(Boolean).join(", ") || "—")}</strong></div>
      <div><span>Source</span><strong>${escapeHtml(labelize(lead.source_type))}</strong></div>
      <div><span>Source URL</span><strong>${lead.source_url ? `<a href="${escapeHtml(lead.source_url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(lead.source_url)}</a>` : "—"}</strong></div>
      <div><span>Verification</span><strong>${escapeHtml(labelize(lead.verification_status || "unverified"))}</strong></div>
      <div><span>Contact</span><strong>${escapeHtml(lead.contact_name || "—")}</strong></div>
      <div><span>Email</span><strong>${escapeHtml(lead.contact_email || "—")}</strong></div>
      <div><span>Phone</span><strong>${escapeHtml(lead.contact_phone || "—")}</strong></div>
      <div><span>Updated</span><strong>${escapeHtml(timeAgo(lead.updated_at) || "—")}</strong></div>
    </div>
    ${lead.website ? `<div class="mt-12"><a class="btn btn-outline btn-sm" href="${escapeHtml(lead.website)}" target="_blank" rel="noopener noreferrer">${icon("external")}Website</a></div>` : ""}
    ${lead.description ? `<div class="task-detail-label mt-16">Description</div><p class="muted">${escapeHtml(lead.description)}</p>` : ""}
    ${lead.notes ? `<div class="task-detail-label mt-16">Notes</div><p class="muted">${escapeHtml(lead.notes)}</p>` : ""}
    ${lead.score_mode ? `<div class="callout callout-info mt-12">${icon("cpu")}<div><strong>Latest qualification:</strong> ${escapeHtml(labelize(lead.score_mode))} score ${escapeHtml(String(lead.score ?? "—"))}/100. Use “Qualify 0–100” to generate a new transparent factor breakdown.</div></div>` : `<div class="callout mt-12">${icon("target")}<div>No qualification stored yet. Qualification uses only stored fields and explicit criteria.</div></div>`}
  </div>

  <div class="agent-drawer-section">
    <div class="agent-drawer-section-title">Update pipeline</div>
    ${
      editable
        ? `<div class="field-row cols-2">
            <div class="field">
              <label for="drawer-stage">Stage</label>
              <select id="drawer-stage" data-drawer-field="stage">${optionList(LEAD_STAGES, lead.stage)}</select>
            </div>
            <div class="field">
              <label for="drawer-status">Status</label>
              <select id="drawer-status" data-drawer-field="status">${optionList(LEAD_STATUSES, lead.status)}</select>
            </div>
          </div>`
        : `<div class="callout">${icon("lock")}<div>Your role has read-only access to leads.</div></div>`
    }
  </div>

  <div class="agent-drawer-section">
    <div class="agent-drawer-section-title">Research &amp; qualification</div>
    <div class="field-row cols-2">
      <div class="field">
        <label for="drawer-enrich-provider">Enrichment provider</label>
        <select id="drawer-enrich-provider" data-enrich-provider>
          <option value="none">None (record only)</option>
          <option value="website">Website meta (opt-in)</option>
          <option value="clearbit">Clearbit (needs key)</option>
        </select>
      </div>
      <div class="field" style="justify-content:flex-end">
        <button class="btn btn-secondary" type="button" data-enrich ${editable ? "" : "disabled"}>${icon("search")}Enrich lead</button>
      </div>
    </div>

    <div class="field-row cols-2 mt-12">
      <div class="field">
        <label for="drawer-industries">Target industries</label>
        <input id="drawer-industries" type="text" placeholder="SaaS, fintech" data-criteria="industries" />
      </div>
      <div class="field">
        <label for="drawer-countries">Target countries</label>
        <input id="drawer-countries" type="text" placeholder="United States, Germany" data-criteria="countries" />
      </div>
    </div>
    <div class="field-row cols-2 mt-12">
      <div class="field">
        <label for="drawer-services">Services offered</label>
        <input id="drawer-services" type="text" placeholder="automation, CRM integration" data-criteria="services" />
      </div>
      <div class="field">
        <label for="drawer-needs">Need signals</label>
        <input id="drawer-needs" type="text" placeholder="manual follow-up, booking" data-criteria="needs" />
      </div>
    </div>
    <div class="field mt-12">
      <label for="drawer-keywords">Keywords / need signals</label>
      <input id="drawer-keywords" type="text" placeholder="b2b, automation, developer tools" data-criteria="keywords" />
    </div>
    <label class="checkbox mt-12">
      <input type="checkbox" data-qualify-ai />
      <span>Use the local model for qualification
        <span class="help" style="display:block">If the model is unavailable, a deterministic heuristic score is stored instead and labelled as such.</span>
      </span>
    </label>
    <button class="btn btn-primary mt-12" type="button" data-qualify ${editable ? "" : "disabled"}>${icon("target")}Qualify 0–100</button>
  </div>

  <div class="agent-drawer-section">
    <div class="agent-drawer-section-title">Outreach (draft only)</div>
    <div class="field-row cols-2">
      <div class="field">
        <label for="drawer-tone">Tone</label>
        <select id="drawer-tone">
          <option value="professional">Professional</option>
          <option value="friendly">Friendly</option>
          <option value="direct">Direct</option>
        </select>
      </div>
      <div class="field" style="justify-content:flex-end">
        <button class="btn btn-secondary" type="button" data-draft-outreach ${draftable ? "" : "disabled"}>${icon("file")}Create draft</button>
      </div>
    </div>
    <div class="callout mt-12">${icon("shield")}<div><strong>Nothing is sent automatically.</strong> A draft can be approved or rejected; approval records a decision and never delivers a message.</div></div>
  </div>

  ${
    can("lead.write")
      ? `<div class="agent-drawer-section">
          <button class="btn btn-danger btn-block" type="button" data-delete-lead>${icon("trash")}Delete lead</button>
        </div>`
      : ""
  }`;
}

function splitList(value) {
  return String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function bindLeadDrawer(view, lead, panel, onChanged) {
  const refresh = async () => {
    panel.close();
    await onChanged();
  };

  panel.bodyEl.querySelectorAll("[data-drawer-field]").forEach((field) => {
    field.addEventListener("change", async () => {
      const body = { [field.dataset.drawerField]: field.value };
      try {
        await api.updateLead(lead.id, body);
        toast(`Lead ${field.dataset.drawerField} updated.`, "success", 2200);
        await onChanged();
      } catch (error) {
        toast(error.message, "error");
      }
    });
  });

  panel.bodyEl.querySelector("[data-enrich]")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const provider = panel.bodyEl.querySelector("[data-enrich-provider]").value;
    setButtonLoading(button, true);
    try {
      const result = await api.enrichLead(lead.id, { provider });
      if (result?.enrichment?.error) {
        toast(result.enrichment.error, "error", 6500);
      } else {
        const fields = Object.keys(result?.enrichment?.fields || {});
        toast(
          fields.length
            ? `Enrichment stored ${fields.length} field(s).`
            : "Enrichment completed and recorded. No new fields were returned.",
          "success",
        );
      }
      await refresh();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  panel.bodyEl.querySelector("[data-qualify]")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const useAi = panel.bodyEl.querySelector("[data-qualify-ai]").checked;
    const criteria = {};
    panel.bodyEl.querySelectorAll("[data-criteria]").forEach((input) => {
      const values = splitList(input.value);
      if (values.length) criteria[input.dataset.criteria] = values;
    });
    setButtonLoading(button, true);
    try {
      const result = await api.qualifyLead(lead.id, { criteria, use_ai: useAi });
      const qualification = result.qualification || result;
      toast(
        `Lead scored ${qualification.score}/100 via ${qualification.mode || "heuristic"} qualification.`,
        "success",
        6000,
      );
      await refresh();
      openModal({
        title: "Transparent qualification",
        subtitle: `Stored result for ${lead.name}. Factors, limitations, and confidence are shown below.`,
        body: `<div>${result.note ? `<div class="callout callout-info mb-12">${icon("alert")}<div>${escapeHtml(result.note)}</div></div>` : ""}${qualificationResultBody(qualification)}</div>`,
        footer: `<button class="btn btn-primary" type="button" data-close>Done</button>`,
      });
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  panel.bodyEl.querySelector("[data-draft-outreach]")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const tone = panel.bodyEl.querySelector("#drawer-tone").value;
    setButtonLoading(button, true);
    try {
      await api.createOutreach({ lead_id: lead.id, tone, use_ai: true });
      toast("Outreach draft created. It is draft-only and was not sent.", "success", 6000);
      await refresh();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  panel.bodyEl.querySelector("[data-delete-lead]")?.addEventListener("click", async () => {
    const confirmed = await confirmDialog({
      title: "Delete this lead?",
      message: `This permanently removes <strong>${escapeHtml(lead.name)}</strong> and its lead-scoped records. This cannot be undone.`,
      confirmLabel: "Delete lead",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await api.deleteLead(lead.id);
      toast("Lead deleted.", "success");
      await refresh();
    } catch (error) {
      toast(error.message, "error");
    }
  });
}

/* ------------------------------------------------------------------ */
/* Tabs                                                               */
/* ------------------------------------------------------------------ */

function leadsTab(data, filters) {
  const editable = can("lead.write");
  const rows = data.leads || [];
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Lead database</div>
        <div class="panel-sub">${rows.length} lead(s) in this workspace. Scores and verification are stored results, never invented.</div>
      </div>
      ${editable ? `<div class="flex gap-8 flex-wrap"><button class="btn btn-secondary btn-sm" type="button" id="open-import">${icon("file")}Import CSV</button><button class="btn btn-secondary btn-sm" type="button" id="open-discover">${icon("search")}Discover</button></div>` : ""}
    </div>
    <div class="panel-body">
      <form class="toolbar" id="lead-filters" autocomplete="off">
        <input type="search" name="q" placeholder="Search name, domain, industry…" value="${escapeHtml(filters.q || "")}" />
        <select name="stage"><option value="">All stages</option>${optionList(LEAD_STAGES, filters.stage)}</select>
        <select name="status"><option value="">All statuses</option>${optionList(LEAD_STATUSES, filters.status)}</select>
        <input type="number" name="min_score" min="0" max="100" placeholder="Min score" value="${escapeHtml(filters.min_score || "")}" style="max-width:120px" />
        <button class="btn btn-secondary btn-sm" type="submit">${icon("search")}Filter</button>
        <button class="btn btn-ghost btn-sm" type="button" id="clear-lead-filters">Clear</button>
      </form>
      ${
        rows.length
          ? `<div class="table-wrap mt-12"><table class="table">
              <thead><tr><th>Company</th><th>Industry</th><th>Stage</th><th>Status</th><th>Score</th><th>Source</th><th>Updated</th></tr></thead>
              <tbody>${rows
                .map(
                  (lead) => `<tr data-lead-row="${escapeHtml(lead.id)}" tabindex="0" role="button">
                    <td><strong>${escapeHtml(lead.name)}</strong><div class="muted" style="font-size:.7rem">${escapeHtml(lead.domain || "—")}</div></td>
                    <td>${escapeHtml(lead.industry || "—")}</td>
                    <td>${badge(lead.stage)}</td>
                    <td>${badge(lead.status)}</td>
                    <td>${scoreChip(lead.score)}</td>
                    <td>${escapeHtml(labelize(lead.source_type))}</td>
                    <td class="muted">${escapeHtml(timeAgo(lead.updated_at) || "—")}</td>
                  </tr>`,
                )
                .join("")}</tbody>
            </table></div>`
          : emptyState({
              iconName: "target",
              title: "No leads yet",
              text: "Add a lead manually, import a CSV, or run an opt-in public discovery query.",
            })
      }
    </div>
  </section>`;
}

function campaignsTab(data, selectedCampaignId) {
  const editable = can("campaign.write");
  const campaigns = data.campaigns || [];
  const detail = data.campaignDetail;
  const campaignRows = campaigns.length
    ? `<div class="list">${campaigns
        .map(
          (campaign) => `<button class="list-row ${campaign.id === selectedCampaignId ? "is-active" : ""}" type="button" data-campaign="${escapeHtml(
            campaign.id,
          )}">
            <span class="list-main">
              <span class="list-title">${escapeHtml(campaign.name)}</span>
              <span class="list-sub">${escapeHtml(labelize(campaign.status))} · ${campaign.lead_count || 0} leads · ${escapeHtml(timeAgo(campaign.created_at))}</span>
            </span>
            ${badge(campaign.status)}
          </button>`,
        )
        .join("")}</div>`
    : emptyState({
        iconName: "chart",
        title: "No campaigns",
        text: "Create a campaign to group leads into a pipeline stage flow.",
      });

  let detailHtml = "";
  if (detail) {
    const campaignLeads = detail.leads || [];
    detailHtml = `<section class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-title">${escapeHtml(detail.name)}</div>
          <div class="panel-sub">${escapeHtml(detail.goal || "No goal described.")}</div>
        </div>
        ${badge(detail.status)}
      </div>
      <div class="panel-body">
        <div class="kv mb-12">
          <div><span>Leads linked</span><strong>${campaignLeads.length}</strong></div>
          <div><span>Created</span><strong>${escapeHtml(formatDate(detail.created_at))}</strong></div>
          <div><span>ICP</span><strong>${escapeHtml(Object.keys(detail.icp || {}).length ? JSON.stringify(detail.icp) : "—")}</strong></div>
        </div>
        ${
          editable
            ? `<form class="toolbar" id="campaign-add-lead">
                <select name="lead_id" required>${(data.allLeads || [])
                  .map((lead) => `<option value="${escapeHtml(lead.id)}">${escapeHtml(lead.name)}</option>`)
                  .join("")}</select>
                <select name="stage">${optionList(CAMPAIGN_STAGES, "targeted")}</select>
                <button class="btn btn-secondary btn-sm" type="submit">${icon("plus")}Add lead</button>
              </form>`
            : ""
        }
        ${
          campaignLeads.length
            ? `<div class="table-wrap mt-12"><table class="table">
                <thead><tr><th>Lead</th><th>Stage</th><th>Added</th></tr></thead>
                <tbody>${campaignLeads
                  .map(
                    (row) => `<tr><td><strong>${escapeHtml(row.name || row.lead_name || row.lead_id)}</strong></td><td>${badge(row.stage)}</td><td class="muted">${escapeHtml(timeAgo(row.created_at || row.added_at))}</td></tr>`,
                  )
                  .join("")}</tbody>
              </table></div>`
            : `<div class="muted mt-12">No leads linked to this campaign yet.</div>`
        }
        ${
          editable
            ? `<div class="form-actions mt-16">
                <select id="campaign-status">${optionList(CAMPAIGN_STATUSES, detail.status)}</select>
                <button class="btn btn-secondary btn-sm" type="button" id="save-campaign-status">Update status</button>
              </div>`
            : ""
        }
      </div>
    </section>`;
  }

  return `<div class="grid-2">
    <section class="panel">
      <div class="panel-head">
        <div>
          <div class="panel-title">Campaigns</div>
          <div class="panel-sub">${campaigns.length} total</div>
        </div>
        ${editable ? `<button class="btn btn-secondary btn-sm" type="button" id="open-campaign">${icon("plus")}New</button>` : ""}
      </div>
      <div class="panel-body">${campaignRows}</div>
    </section>
    <div>${detailHtml || `<section class="panel"><div class="panel-body">${emptyState({ iconName: "chart", title: "Select a campaign", text: "Choose a campaign to see its linked leads and stage flow." })}</div></section>`}</div>
  </div>`;
}

function outreachTab(data) {
  const editable = can("lead.write");
  const decidable = can("approval.decide");
  const drafts = data.drafts || [];
  if (!drafts.length) {
    return `<section class="panel"><div class="panel-body">${emptyState({
      iconName: "file",
      title: "No outreach drafts",
      text: "Open a lead and create a draft. Drafts are never sent automatically and require a human decision.",
    })}</div></section>`;
  }
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Outreach drafts</div>
        <div class="panel-sub">${drafts.length} draft(s). Approval records a human decision; nothing is delivered.</div>
      </div>
      <span class="badge badge-local no-dot">${icon("shield")}draft-only</span>
    </div>
    <div class="panel-body">
      <div class="list">${drafts
        .map(
          (draft) => `<div class="approval-card">
            <div class="approval-card-head">
              <div>
                <div class="approval-card-title">${escapeHtml(draft.subject || "Untitled draft")}</div>
                <div class="approval-card-sub">Lead ${escapeHtml(draft.lead_id)} · ${escapeHtml(labelize(draft.status))} · ${escapeHtml(timeAgo(draft.created_at))}</div>
              </div>
              ${badge(draft.status === "approved" ? "approved" : draft.status === "rejected" ? "rejected" : "pending", labelize(draft.status))}
            </div>
            <div class="approval-card-body"><div class="markdown" style="white-space:pre-wrap">${escapeHtml(draft.body || "")}</div></div>
            <div class="approval-card-actions">
              ${draft.status === "draft" && editable && decidable ? `<button class="btn btn-sm btn-success" type="button" data-outreach-decision="approved" data-draft-id="${escapeHtml(draft.id)}">${icon("check")}Approve draft</button><button class="btn btn-sm btn-danger" type="button" data-outreach-decision="rejected" data-draft-id="${escapeHtml(draft.id)}">${icon("x")}Reject</button>` : ""}
              <span class="muted" style="font-size:.68rem;align-self:center">${draft.sent ? "Sent" : "Not sent — approval never delivers a message."}</span>
            </div>
          </div>`,
        )
        .join("")}</div>
    </div>
  </section>`;
}

function analyticsTab(data) {
  const analytics = data.analytics || {};
  const stageRows = Object.entries(analytics.by_stage || {}).sort((a, b) => b[1] - a[1]);
  const maxStage = Math.max(1, ...stageRows.map(([, count]) => count));
  const totals = [
    ["Total leads", analytics.total_leads || 0, "target"],
    ["Average score", analytics.average_score ?? "—", "chart"],
    ["Qualifications", analytics.qualifications || 0, "check"],
    ["Duplicates", analytics.duplicates || 0, "alert"],
  ];
  return `<div class="grid" style="gap:16px">
    <div class="stat-grid">
      ${totals
        .map(
          ([label, value, iconName]) => `<div class="stat-card">
            <div class="stat-top"><span class="stat-label">${escapeHtml(label)}</span><span class="stat-icon">${icon(iconName)}</span></div>
            <div class="stat-value">${escapeHtml(String(value))}</div>
          </div>`,
        )
        .join("")}
    </div>
    <div class="grid-2">
      <section class="panel">
        <div class="panel-head"><div><div class="panel-title">Pipeline by stage</div><div class="panel-sub">Stored lead stages</div></div></div>
        <div class="panel-body">
          ${
            stageRows.length
              ? stageRows
                  .map(
                    ([stage, count]) => `<div class="bar-row"><span class="bar-label">${escapeHtml(labelize(stage))}</span><span class="bar-track"><span class="bar-fill" style="width:${(count / maxStage) * 100}%"></span></span><span class="bar-value">${count}</span></div>`,
                  )
                  .join("")
              : `<div class="muted">No staged leads yet.</div>`
          }
        </div>
      </section>
      <section class="panel">
        <div class="panel-head"><div><div class="panel-title">Campaigns &amp; outreach</div><div class="panel-sub">Pipeline source tracking</div></div></div>
        <div class="panel-body">
          <div class="kv">
            <div><span>Campaigns</span><strong>${analytics.campaigns?.total || 0}</strong></div>
            <div><span>Campaign leads</span><strong>${analytics.campaigns?.leads_linked || 0}</strong></div>
            <div><span>Drafts</span><strong>${Object.values(analytics.outreach?.by_status || {}).reduce((sum, value) => sum + value, 0)}</strong></div>
            <div><span>Qualifications</span><strong>${analytics.qualifications || 0}</strong></div>
          </div>
          <div class="task-detail-label mt-16">Top industries</div>
          <div class="flex flex-wrap gap-8">${(analytics.top_industries || []).map((item) => `<span class="chip">${escapeHtml(item.value)} · ${item.count}</span>`).join("") || `<span class="muted">—</span>`}</div>
          <div class="task-detail-label mt-16">Top countries</div>
          <div class="flex flex-wrap gap-8">${(analytics.top_countries || []).map((item) => `<span class="chip">${escapeHtml(item.value)} · ${item.count}</span>`).join("") || `<span class="muted">—</span>`}</div>
        </div>
      </section>
    </div>
  </div>`;
}

/* ------------------------------------------------------------------ */
/* Modals                                                             */
/* ------------------------------------------------------------------ */

function openNewLeadModal(reload) {
  const modal = openModal({
    title: "Add a lead",
    subtitle: "Only add information you can verify. Contact details are optional.",
    body: `<form id="new-lead-form" class="settings-form" autocomplete="off">
      <div class="field">
        <label for="lead-name">Company name</label>
        <input id="lead-name" name="name" type="text" required maxlength="200" placeholder="Acme Robotics" />
      </div>
      <div class="field-row cols-2">
        <div class="field"><label for="lead-domain">Domain</label><input id="lead-domain" name="domain" type="text" maxlength="253" placeholder="acme.example" /></div>
        <div class="field"><label for="lead-industry">Industry</label><input id="lead-industry" name="industry" type="text" maxlength="120" placeholder="Robotics" /></div>
      </div>
      <div class="field-row cols-2">
        <div class="field"><label for="lead-country">Country</label><input id="lead-country" name="country" type="text" maxlength="120" placeholder="United States" /></div>
        <div class="field"><label for="lead-city">City</label><input id="lead-city" name="city" type="text" maxlength="120" placeholder="Boston" /></div>
      </div>
      <div class="field-row cols-2">
        <div class="field"><label for="lead-website">Website</label><input id="lead-website" name="website" type="url" maxlength="500" placeholder="https://acme.example" /></div>
        <div class="field"><label for="lead-contact-name">Contact name</label><input id="lead-contact-name" name="contact_name" type="text" maxlength="160" placeholder="Jamie Rivera" /></div>
      </div>
      <div class="field-row cols-2">
        <div class="field"><label for="lead-contact-email">Contact email</label><input id="lead-contact-email" name="contact_email" type="email" maxlength="320" placeholder="jamie@acme.example" /></div>
        <div class="field"><label for="lead-contact-phone">Contact phone</label><input id="lead-contact-phone" name="contact_phone" type="text" maxlength="80" placeholder="+1 …" /></div>
      </div>
      <div class="field"><label for="lead-description">Description</label><textarea id="lead-description" name="description" maxlength="5000" placeholder="What they do, why they fit…"></textarea></div>
      <div class="field"><label for="lead-notes">Notes</label><textarea id="lead-notes" name="notes" maxlength="5000" placeholder="Internal notes"></textarea></div>
      <div class="callout">${icon("shield")}<div>Do not paste secrets or personal data you are not permitted to store.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="save-lead">${icon("plus")}Add lead</button>`,
  });

  modal.modal.querySelector("#save-lead").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const form = modal.modal.querySelector("#new-lead-form");
    const data = new FormData(form);
    const body = {};
    [
      "name",
      "domain",
      "industry",
      "country",
      "city",
      "website",
      "contact_name",
      "contact_email",
      "contact_phone",
      "description",
      "notes",
    ].forEach((key) => {
      const value = String(data.get(key) || "").trim();
      if (value) body[key] = value;
    });
    if (!body.name) {
      toast("A company name is required.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      await api.createLead(body);
      toast("Lead added.", "success");
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

function openImportModal(reload) {
  const modal = openModal({
    title: "Import leads from CSV",
    subtitle: "The first row must contain headers such as name, domain, industry, country, contact_email.",
    body: `<form id="import-form" class="settings-form">
      <div class="field"><label for="import-source">Source name</label><input id="import-source" name="source_name" type="text" required maxlength="120" value="csv-import" /></div>
      <div class="field"><label for="import-csv">CSV content</label><textarea id="import-csv" name="csv_text" required style="min-height:220px;font-family:var(--font-mono);font-size:.75rem" placeholder="name,domain,industry,country&#10;Acme Robotics,acme.example,Robotics,United States"></textarea></div>
      <div class="callout callout-info">${icon("file")}<div>Rows are validated individually. Duplicate detection runs against existing leads in this workspace.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="run-import">${icon("file")}Import</button>`,
  });

  modal.modal.querySelector("#run-import").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const form = modal.modal.querySelector("#import-form");
    const data = new FormData(form);
    const csv_text = String(data.get("csv_text") || "");
    if (!csv_text.trim()) {
      toast("Paste CSV content first.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      const result = await api.importLeads({
        csv_text,
        source_name: String(data.get("source_name") || "csv-import"),
      });
      toast(
        `Imported ${result.created || result.imported || 0} lead(s), skipped ${result.skipped || 0}.`,
        "success",
        6000,
      );
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

function openDiscoverModal(reload, providerStatus) {
  const providers = Array.isArray(providerStatus)
    ? providerStatus
    : providerStatus?.providers || [];
  const discovery = providers.filter((provider) => provider.kind === "discovery");
  const liveAvailable =
    typeof providerStatus?.live_discovery_available === "boolean"
      ? providerStatus.live_discovery_available
      : discovery.some((provider) => provider.live && provider.configured);
  const availabilityMessage =
    providerStatus?.message ||
    (liveAvailable
      ? "At least one live discovery provider is configured."
      : "Live lead discovery is unavailable. Use manual entry or CSV import, or configure a provider.");

  const options = discovery
    .map((provider) => {
      const configuredLabel = provider.configured ? "configured" : "not configured";
      const disabled = provider.name !== "manual" && !provider.configured ? " disabled" : "";
      return `<option value="${escapeHtml(provider.name)}"${disabled}>${escapeHtml(labelize(provider.name))} — ${configuredLabel}</option>`;
    })
    .join("");
  const notes = discovery
    .map((provider) => {
      const status = provider.configured ? "configured" : "needs setup";
      const verification = provider.name === "manual" ? "manual source" : "discovered leads start unverified";
      return `<div class="kv" style="margin-top:8px"><div><span>${escapeHtml(labelize(provider.name))}</span><strong>${escapeHtml(status)}</strong></div><div class="muted" style="font-size:.72rem">${escapeHtml(provider.note || "")}</div><div class="muted" style="font-size:.68rem">Provenance: source/provider/query recorded. Verification: ${escapeHtml(verification)}.</div></div>`;
    })
    .join("");

  const modal = openModal({
    title: "Discover public businesses",
    subtitle: "Discovery is opt-in. This never bypasses access restrictions or scrapes private data.",
    body: `<form id="discover-form" class="settings-form">
      <div class="callout ${liveAvailable ? "callout-info" : "callout-warn"} mb-12">${icon(liveAvailable ? "search" : "alert")}<div><strong>${liveAvailable ? "Live discovery available" : "Live discovery unavailable"}</strong><div class="muted" style="margin-top:4px">${escapeHtml(availabilityMessage)}</div></div></div>
      <div class="field"><label for="discover-provider">Provider</label><select id="discover-provider" name="provider">${options}</select></div>
      <div class="field"><label for="discover-query">Query</label><input id="discover-query" name="query" type="text" required minlength="2" maxlength="300" placeholder="e.g. robotics startups in Boston" ${liveAvailable ? "" : "disabled"} /></div>
      <div class="field"><label for="discover-limit">Maximum results</label><input id="discover-limit" name="limit" type="number" min="1" max="50" value="10" ${liveAvailable ? "" : "disabled"} /></div>
      <div class="callout callout-info">${icon("shield")}<div><strong>Provider availability and provenance</strong><div class="muted" style="margin-top:4px">Only configured providers can run. Every discovered lead stores source provider, query, retrieved time, and verification status (<code>unverified</code> unless a provider returns real verification evidence).</div>${notes}</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="run-discover" ${liveAvailable ? "" : "disabled"}>${icon("search")}Discover</button>`,
  });

  const providerSelect = modal.modal.querySelector("#discover-provider");
  const runButton = modal.modal.querySelector("#run-discover");
  const syncProviderState = () => {
    const selected = discovery.find((provider) => provider.name === providerSelect.value);
    const canRun = Boolean(selected && selected.configured && selected.name !== "manual");
    runButton.disabled = !canRun;
    runButton.title = canRun ? "" : "Select a configured live discovery provider.";
  };
  providerSelect?.addEventListener("change", syncProviderState);
  syncProviderState();

  runButton.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const form = modal.modal.querySelector("#discover-form");
    const data = new FormData(form);
    const provider = String(data.get("provider") || "manual");
    const selected = discovery.find((item) => item.name === provider);
    if (!selected || !selected.configured || provider === "manual") {
      toast("Select a configured live discovery provider, or use manual/CSV import.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      const result = await api.discoverLeads({
        provider,
        query: String(data.get("query") || "").trim(),
        limit: Number(data.get("limit") || 10),
      });
      const warnings = Array.isArray(result.warnings) ? result.warnings.filter(Boolean) : [];
      toast(
        `Discovery stored ${result.created || (result.leads || []).length} new lead(s) from real provider results.${warnings.length ? ` ${warnings[0]}` : ""}`,
        warnings.length ? "info" : "success",
        7000,
      );
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 7000);
      setButtonLoading(button, false);
    }
  });
}

function openCampaignModal(reload) {
  const modal = openModal({
    title: "Create a campaign",
    subtitle: "Campaigns group leads into a tracked pipeline.",
    body: `<form id="campaign-form" class="settings-form">
      <div class="field"><label for="campaign-name">Name</label><input id="campaign-name" name="name" type="text" required minlength="2" maxlength="200" placeholder="Q1 robotics outreach" /></div>
      <div class="field"><label for="campaign-goal">Goal</label><textarea id="campaign-goal" name="goal" maxlength="5000" placeholder="What should this campaign achieve?"></textarea></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="save-campaign">${icon("plus")}Create campaign</button>`,
  });

  modal.modal.querySelector("#save-campaign").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const form = modal.modal.querySelector("#campaign-form");
    const data = new FormData(form);
    const name = String(data.get("name") || "").trim();
    if (name.length < 2) {
      toast("Give the campaign a name.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      await api.createCampaign({ name, goal: String(data.get("goal") || "").trim() });
      toast("Campaign created.", "success");
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

function openOutreachDecision(draftId, decision, reload) {
  const modal = openModal({
    title: decision === "approved" ? "Approve outreach draft" : "Reject outreach draft",
    subtitle: "Approval records a decision only. No message is sent by Agentics OS.",
    body: `<form id="decision-form" class="settings-form">
      <div class="field"><label for="decision-note">Note (optional)</label><textarea id="decision-note" name="note" maxlength="1000" placeholder="Why this decision?"></textarea></div>
      <div class="callout ${decision === "approved" ? "callout-success" : "callout-danger"}">${icon(decision === "approved" ? "check" : "x")}<div><strong>Draft-only workflow.</strong> This does not deliver an email, message, or call. You must send any approved copy yourself through a lawful channel.</div></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn ${decision === "approved" ? "btn-success" : "btn-danger"}" type="button" id="confirm-decision">${decision === "approved" ? "Record approval" : "Record rejection"}</button>`,
  });

  modal.modal.querySelector("#confirm-decision").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const note = modal.modal.querySelector("#decision-note").value;
    setButtonLoading(button, true);
    try {
      await api.decideOutreach(draftId, { decision, note, decided_by: "human" });
      toast(`Draft ${decision}. Nothing was sent.`, "success", 6000);
      modal.close();
      await reload();
    } catch (error) {
      toast(error.message, "error");
      setButtonLoading(button, false);
    }
  });
}

/* ------------------------------------------------------------------ */
/* Main render                                                        */
/* ------------------------------------------------------------------ */

export async function renderLeads(view, params, ctx) {
  const tab = ["leads", "campaigns", "outreach", "analytics"].includes(params.get("tab"))
    ? params.get("tab")
    : "leads";
  const selectedCampaignId = params.get("campaign") || null;
  const filters = {
    q: params.get("q") || "",
    stage: params.get("stage") || "",
    status: params.get("status") || "",
    min_score: params.get("min_score") || "",
  };

  async function load() {
    try {
      ctx.onRefresh(load);
      const data = {};
      if (tab === "leads" || tab === "campaigns") {
        data.leads = (await api.leads({ limit: 300, ...filters })).leads || [];
      }
      if (tab === "campaigns") {
        data.allLeads = (await api.leads({ limit: 300 })).leads || [];
        data.campaigns = (await api.campaigns()).campaigns || [];
        if (selectedCampaignId) {
          const [detail, campaignLeads] = await Promise.all([
            api.campaign(selectedCampaignId),
            api.campaignLeads(selectedCampaignId),
          ]);
          data.campaignDetail = { ...detail, leads: campaignLeads.leads || [] };
        }
      }
      if (tab === "outreach") {
        data.drafts = (await api.outreach({ limit: 200 })).drafts || [];
      }
      if (tab === "analytics") {
        data.analytics = await api.leadAnalytics();
      }
      // Providers are only needed for the discovery modal, but the call is cheap
      // and reveals which integrations still need keys.
      data.providerStatus = await api.leadProviders();
      data.providers = data.providerStatus.providers || [];
      if (!ctx.isActive()) return;

      const editable = can("lead.write");
      view.innerHTML = `
        ${pageHead({
          eyebrow: "Worldwide growth engine",
          title: "Leads & Campaigns",
          sub: "Discover public businesses, enrich and qualify them honestly, track a pipeline, and draft outreach for human approval. Nothing is auto-sent.",
          actions: editable ? `<button class="btn btn-primary" type="button" id="new-lead">${icon("plus")}New lead</button>` : "",
        })}
        <div class="flex flex-wrap gap-12 mb-16">${tabs(tab)}</div>
        <div id="lead-tab-slot">
          ${tab === "leads" ? leadsTab(data, filters) : ""}
          ${tab === "campaigns" ? campaignsTab(data, selectedCampaignId) : ""}
          ${tab === "outreach" ? outreachTab(data) : ""}
          ${tab === "analytics" ? analyticsTab(data) : ""}
        </div>`;

      /* Tab navigation */
      view.querySelectorAll("[data-lead-tab]").forEach((button) => {
        button.addEventListener("click", () => {
          location.hash = `#/leads?tab=${button.dataset.leadTab}`;
        });
      });

      /* Header action */
      view.querySelector("#new-lead")?.addEventListener("click", () => openNewLeadModal(load));

      /* Filter form */
      view.querySelector("#lead-filters")?.addEventListener("submit", (event) => {
        event.preventDefault();
        const formData = new FormData(event.currentTarget);
        const search = new URLSearchParams({ tab: "leads" });
        ["q", "stage", "status", "min_score"].forEach((key) => {
          const value = String(formData.get(key) || "").trim();
          if (value) search.set(key, value);
        });
        location.hash = `#/leads?${search.toString()}`;
      });
      view.querySelector("#clear-lead-filters")?.addEventListener("click", () => {
        location.hash = "#/leads";
      });
      view.querySelector("#open-import")?.addEventListener("click", () => openImportModal(load));
      view.querySelector("#open-discover")?.addEventListener("click", () =>
        openDiscoverModal(load, data.providerStatus),
      );

      /* Lead rows */
      view.querySelectorAll("[data-lead-row]").forEach((row) => {
        const open = async () => {
          try {
            const lead = await api.lead(row.dataset.leadRow);
            const panel = openDrawer({
              title: lead.name,
              subtitle: lead.domain || lead.industry || "Lead record",
              body: leadDrawerBody(lead),
            });
            bindLeadDrawer(view, lead, panel, load);
          } catch (error) {
            toast(error.message, "error");
          }
        };
        row.addEventListener("click", open);
        row.addEventListener("keydown", (event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            open();
          }
        });
      });

      /* Campaigns */
      view.querySelector("#open-campaign")?.addEventListener("click", () => openCampaignModal(load));
      view.querySelectorAll("[data-campaign]").forEach((button) => {
        button.addEventListener("click", () => {
          location.hash = `#/leads?tab=campaigns&campaign=${encodeURIComponent(button.dataset.campaign)}`;
        });
      });
      view.querySelector("#campaign-add-lead")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const formData = new FormData(event.currentTarget);
        const leadId = String(formData.get("lead_id") || "");
        if (!leadId) {
          toast("There are no leads available to add.", "info");
          return;
        }
        try {
          await api.addLeadToCampaign(selectedCampaignId, {
            lead_id: leadId,
            stage: String(formData.get("stage") || "targeted"),
          });
          toast("Lead added to campaign.", "success");
          await load();
        } catch (error) {
          toast(error.message, "error");
        }
      });
      view.querySelector("#save-campaign-status")?.addEventListener("click", async (event) => {
        const button = event.currentTarget;
        const status = view.querySelector("#campaign-status").value;
        setButtonLoading(button, true);
        try {
          await api.updateCampaign(selectedCampaignId, { status });
          toast("Campaign status updated.", "success");
          await load();
        } catch (error) {
          toast(error.message, "error");
          setButtonLoading(button, false);
        }
      });

      /* Outreach decisions */
      view.querySelectorAll("[data-outreach-decision]").forEach((button) => {
        button.addEventListener("click", () =>
          openOutreachDecision(button.dataset.draftId, button.dataset.outreachDecision, load),
        );
      });
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

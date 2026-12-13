import { api } from "../api.js";
import { can } from "../store.js";
import { escapeHtml } from "../utils.js";
import {
  badge,
  confirmDialog,
  emptyState,
  icon,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";

const CHANNELS = [
  "email",
  "phone",
  "sms",
  "website",
  "form",
  "linkedin",
  "facebook",
  "instagram",
  "x",
  "other",
];
const KNOWLEDGE_KINDS = [
  "service_description",
  "approved_price",
  "business_policy",
  "faq",
  "availability",
  "response_guideline",
];
const AUTOMATION_LEVELS = ["none", "draft_only", "assisted", "authorized_auto_reply"];
const DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];

function labelize(value) {
  return String(value || "")
    .replaceAll("_", " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

function splitList(value) {
  return String(value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function asListText(list) {
  return (Array.isArray(list) ? list : []).join(", ");
}

function checkboxList(name, values, selected) {
  const chosen = new Set(Array.isArray(selected) ? selected : []);
  return `<div class="flex flex-wrap gap-12">${values
    .map(
      (value) => `<label class="checkbox">
        <input type="checkbox" name="${escapeHtml(name)}" value="${escapeHtml(value)}" ${chosen.has(value) ? "checked" : ""} />
        <span>${escapeHtml(labelize(value))}</span>
      </label>`,
    )
    .join("")}</div>`;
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

function kvTextareaToDict(value) {
  const result = {};
  String(value || "")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .forEach((line) => {
      const index = line.indexOf(":");
      if (index === -1) return;
      const key = line.slice(0, index).trim();
      const val = line.slice(index + 1).trim();
      if (key) result[key] = val;
    });
  return result;
}

function dictToKvText(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return "";
  return Object.entries(value)
    .map(([key, val]) => `${key}: ${typeof val === "object" ? JSON.stringify(val) : val}`)
    .join("\n");
}

function channelsFromText(value) {
  return String(value || "")
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .slice(0, 30)
    .map((line) => {
      const [kindRaw, valueRaw, labelRaw] = line.split("|").map((part) => part.trim());
      const kind = CHANNELS.includes(kindRaw) ? kindRaw : "other";
      return {
        kind,
        value: (valueRaw || kindRaw || "contact").slice(0, 320),
        label: (labelRaw || "").slice(0, 120),
        note: "",
      };
    });
}

function channelsToText(channels) {
  return (Array.isArray(channels) ? channels : [])
    .map((channel) => [channel.kind, channel.value, channel.label].filter(Boolean).join(" | "))
    .join("\n");
}

function completionCard(profile) {
  const completion = profile.completion || {};
  const sections = completion.sections || {};
  const entries = Object.entries(sections);
  const done = entries.filter(([, value]) => value).length;
  const pct = entries.length ? Math.round((done / entries.length) * 100) : 0;
  const missing = completion.missing || [];
  const complete = Boolean(completion.complete);
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Onboarding progress</div>
        <div class="panel-sub">${done} of ${entries.length} sections have data. Completion is explicit and never inferred.</div>
      </div>
      ${complete ? badge("approved", "Complete") : badge("pending", "In progress")}
    </div>
    <div class="panel-body">
      <div class="progress-track" aria-label="Onboarding progress"><div class="progress-fill" style="width:${pct}%"></div></div>
      <div class="flex flex-wrap gap-8 mt-12">${entries
        .map(
          ([name, value]) =>
            `<span class="chip ${value ? "chip-green" : "chip-muted"}">${value ? icon("check") : icon("close")}${escapeHtml(labelize(name))}</span>`,
        )
        .join("")}</div>
      ${
        missing.length
          ? `<div class="callout callout-warn mt-12">${icon("alert")}<div><strong>Still needed:</strong> ${escapeHtml(missing.map(labelize).join(", "))}.</div></div>`
          : `<div class="callout callout-success mt-12">${icon("check")}<div><strong>All sections have data.</strong> Review the configuration, then mark onboarding complete.</div></div>`
      }
    </div>
  </section>`;
}

function businessSection(profile, editable) {
  const hours = profile.operating_hours || {};
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Customer business profile</div>
        <div class="panel-sub">Public business facts used by LeadFlow. No contact details or prices are invented here.</div>
      </div>
      ${icon("file", "muted")}
    </div>
    <div class="panel-body">
      <form id="lf-business" class="settings-form" autocomplete="off">
        <div class="field-row cols-2">
          <div class="field"><label for="lf-business-name">Business name</label><input id="lf-business-name" name="business_name" type="text" minlength="2" maxlength="200" value="${escapeHtml(profile.business_name || "")}" ${editable ? "" : "disabled"} /></div>
          <div class="field"><label for="lf-website">Website</label><input id="lf-website" name="website" type="url" maxlength="500" placeholder="https://example.com" value="${escapeHtml(profile.website || "")}" ${editable ? "" : "disabled"} /></div>
        </div>
        <div class="field-row cols-2 mt-12">
          <div class="field"><label for="lf-industry">Industry</label><input id="lf-industry" name="industry" type="text" maxlength="120" value="${escapeHtml(profile.industry || "")}" ${editable ? "" : "disabled"} /></div>
          <div class="field"><label for="lf-country">Country</label><input id="lf-country" name="country" type="text" maxlength="120" value="${escapeHtml(profile.country || "")}" ${editable ? "" : "disabled"} /></div>
        </div>
        <div class="field mt-12"><label for="lf-regions">Service regions</label><input id="lf-regions" name="service_regions" type="text" placeholder="Austin, Texas" value="${escapeHtml(asListText(profile.service_regions))}" ${editable ? "" : "disabled"} /><span class="help">Comma-separated regions where the business serves customers.</span></div>
        <div class="field mt-12"><label for="lf-description">Business description</label><textarea id="lf-description" name="business_description" maxlength="5000" ${editable ? "" : "disabled"}>${escapeHtml(profile.business_description || "")}</textarea></div>
        <div class="field mt-12"><label for="lf-services">Services offered</label><input id="lf-services" name="services_offered" type="text" placeholder="cleanings, whitening" value="${escapeHtml(asListText(profile.services_offered))}" ${editable ? "" : "disabled"} /><span class="help">Comma-separated. Used for transparent service-compatibility scoring.</span></div>

        <div class="divider"></div>
        <div class="task-detail-label">Operating hours</div>
        <div class="field-row cols-2 mt-8">
          <div class="field"><label for="lf-timezone">Timezone</label><input id="lf-timezone" name="timezone" type="text" maxlength="64" value="${escapeHtml(hours.timezone || "UTC")}" ${editable ? "" : "disabled"} /></div>
          <div class="field"><label for="lf-hours-notes">Hours notes</label><input id="lf-hours-notes" name="hours_notes" type="text" maxlength="500" value="${escapeHtml(hours.notes || "")}" ${editable ? "" : "disabled"} /></div>
        </div>
        <div class="field-row cols-2 mt-12">${DAYS.slice(0, 4)
          .map(
            (day) => `<div class="field"><label for="lf-${day}">${escapeHtml(labelize(day))}</label><input id="lf-${day}" name="hours_${day}" type="text" maxlength="120" placeholder="09:00-17:00" value="${escapeHtml(hours[day] || "")}" ${editable ? "" : "disabled"} /></div>`,
          )
          .join("")}</div>
        <div class="field-row cols-2 mt-12">${DAYS.slice(4)
          .map(
            (day) => `<div class="field"><label for="lf-${day}">${escapeHtml(labelize(day))}</label><input id="lf-${day}" name="hours_${day}" type="text" maxlength="120" placeholder="Closed" value="${escapeHtml(hours[day] || "")}" ${editable ? "" : "disabled"} /></div>`,
          )
          .join("")}</div>

        <div class="divider"></div>
        <div class="task-detail-label">Public contact channels</div>
        <div class="field mt-8"><label for="lf-contact-channels">One channel per line: kind | value | label</label><textarea id="lf-contact-channels" name="public_contact_channels" rows="3" placeholder="email | hello@example.com | Front desk&#10;phone | +1-512-555-0100" ${editable ? "" : "disabled"}>${escapeHtml(channelsToText(profile.public_contact_channels))}</textarea><span class="help">Public channels only. Never enter passwords, tokens or API keys.</span></div>
        ${editable ? `<div class="flex justify-end mt-12"><button class="btn btn-primary" type="submit">${icon("check")}Save business profile</button></div>` : ""}
      </form>
    </div>
  </section>`;
}

function communicationSection(profile, editable) {
  const communication = profile.communication || {};
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Communication configuration</div>
        <div class="panel-sub">Enabled channels, language and existing CRM metadata. Secrets are never stored here.</div>
      </div>
      ${icon("send", "muted")}
    </div>
    <div class="panel-body">
      <form id="lf-communication" class="settings-form" autocomplete="off">
        <div class="field"><label>Enabled channels</label>${checkboxList("enabled_channels", CHANNELS, communication.enabled_channels)}</div>
        <div class="field-row cols-2 mt-12">
          <div class="field"><label for="lf-preferred-channel">Preferred channel</label><select id="lf-preferred-channel" name="preferred_channel" ${editable ? "" : "disabled"}>${optionList(CHANNELS, communication.preferred_channel || "email")}</select></div>
          <div class="field"><label for="lf-language">Preferred response language</label><input id="lf-language" name="preferred_language" type="text" minlength="2" maxlength="20" value="${escapeHtml(communication.preferred_language || "en")}" ${editable ? "" : "disabled"} /></div>
        </div>
        <div class="field mt-12"><label for="lf-response-style">Response style</label><input id="lf-response-style" name="response_style" type="text" maxlength="100" value="${escapeHtml(communication.response_style || "professional")}" ${editable ? "" : "disabled"} /></div>
        <div class="field mt-12"><label for="lf-preferences">Communication preferences (one key: value per line)</label><textarea id="lf-preferences" name="communication_preferences" rows="3" ${editable ? "" : "disabled"}>${escapeHtml(dictToKvText(communication.communication_preferences))}</textarea><span class="help">Do not enter passwords, tokens or API keys.</span></div>
        <div class="field-row cols-2 mt-12">
          <div class="field"><label for="lf-crm-name">Existing CRM name</label><input id="lf-crm-name" name="crm_name" type="text" maxlength="120" value="${escapeHtml(communication.crm_information?.name || "")}" ${editable ? "" : "disabled"} /></div>
          <div class="field"><label for="lf-crm-type">CRM type / notes</label><input id="lf-crm-type" name="crm_type" type="text" maxlength="120" value="${escapeHtml(communication.crm_information?.type || "")}" ${editable ? "" : "disabled"} /></div>
        </div>
        <div class="field mt-12"><label for="lf-follow-up-rules">Customer communication preferences / follow-up rules</label><input id="lf-follow-up-rules" name="follow_up_rules" type="text" placeholder="Ask permission before channel changes" value="${escapeHtml(asListText(communication.follow_up_rules))}" ${editable ? "" : "disabled"} /></div>
        ${editable ? `<div class="flex justify-end mt-12"><button class="btn btn-primary" type="submit">${icon("check")}Save communication</button></div>` : ""}
      </form>
    </div>
  </section>`;
}

function qualificationSection(profile, editable) {
  const qualification = profile.qualification || {};
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Lead qualification rules</div>
        <div class="panel-sub">These rules feed the existing transparent qualification engine. No second scorer is created.</div>
      </div>
      ${icon("target", "muted")}
    </div>
    <div class="panel-body">
      <form id="lf-qualification" class="settings-form" autocomplete="off">
        <div class="field-row cols-2">
          <div class="field"><label for="lf-target-industries">Target industries</label><input id="lf-target-industries" name="target_industries" type="text" placeholder="Dental, Healthcare" value="${escapeHtml(asListText(qualification.target_industries))}" ${editable ? "" : "disabled"} /></div>
          <div class="field"><label for="lf-service-areas">Service areas</label><input id="lf-service-areas" name="service_areas" type="text" placeholder="Austin, Texas" value="${escapeHtml(asListText(qualification.service_areas))}" ${editable ? "" : "disabled"} /></div>
        </div>
        <div class="field mt-12"><label for="lf-customer-types">Desired customer types</label><input id="lf-customer-types" name="desired_customer_types" type="text" placeholder="family clinics, multi-location practices" value="${escapeHtml(asListText(qualification.desired_customer_types))}" ${editable ? "" : "disabled"} /></div>
        <div class="field mt-12"><label for="lf-qual-criteria">Qualification criteria</label><input id="lf-qual-criteria" name="qualification_criteria" type="text" placeholder="has a public website, accepts appointments" value="${escapeHtml(asListText(qualification.qualification_criteria))}" ${editable ? "" : "disabled"} /></div>
        <div class="field mt-12"><label for="lf-disqual-criteria">Disqualification criteria</label><input id="lf-disqual-criteria" name="disqualification_criteria" type="text" placeholder="outside service area" value="${escapeHtml(asListText(qualification.disqualification_criteria))}" ${editable ? "" : "disabled"} /></div>
        <div class="field mt-12"><label for="lf-min-score">Minimum score</label><input id="lf-min-score" name="min_score" type="number" min="0" max="100" value="${escapeHtml(qualification.min_score ?? "")}" ${editable ? "" : "disabled"} /><span class="help">Optional. A stored score is never fabricated to meet this threshold.</span></div>
        ${editable ? `<div class="flex justify-end mt-12"><button class="btn btn-primary" type="submit">${icon("check")}Save qualification rules</button></div>` : ""}
      </form>
    </div>
  </section>`;
}

function followUpSection(profile, editable) {
  const followUp = profile.follow_up || {};
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Follow-up policy</div>
        <div class="panel-sub">External sending is disabled by default. No delivery runs in this version.</div>
      </div>
      ${icon("clock", "muted")}
    </div>
    <div class="panel-body">
      <form id="lf-follow-up" class="settings-form" autocomplete="off">
        <div class="flex flex-wrap gap-16">
          <label class="checkbox"><input type="checkbox" name="follow_ups_enabled" ${followUp.follow_ups_enabled ? "checked" : ""} ${editable ? "" : "disabled"} /><span>Enable follow-ups</span></label>
          <label class="checkbox"><input type="checkbox" name="external_sending_enabled" ${followUp.external_sending_enabled ? "checked" : ""} ${editable ? "" : "disabled"} /><span>Allow external sending (off by default; no sender is implemented)</span></label>
        </div>
        <div class="field-row cols-2 mt-12">
          <div class="field"><label for="lf-intervals">Permitted intervals (hours)</label><input id="lf-intervals" name="permitted_intervals_hours" type="text" placeholder="24, 72, 168" value="${escapeHtml(asListText(followUp.permitted_intervals_hours))}" ${editable ? "" : "disabled"} /></div>
          <div class="field"><label for="lf-max-attempts">Maximum attempts</label><input id="lf-max-attempts" name="max_attempts" type="number" min="0" max="20" value="${escapeHtml(followUp.max_attempts ?? 0)}" ${editable ? "" : "disabled"} /></div>
        </div>
        <div class="field-row cols-2 mt-12">
          <div class="field"><label for="lf-consent">Consent requirement</label><input id="lf-consent" name="consent_requirement" type="text" maxlength="200" value="${escapeHtml(followUp.consent_requirement || "explicit")}" ${editable ? "" : "disabled"} /></div>
          <div class="field"><label for="lf-follow-channel">Communication channel</label><select id="lf-follow-channel" name="channel" ${editable ? "" : "disabled"}>${optionList(CHANNELS, followUp.channel || "email")}</select></div>
        </div>
        <div class="field mt-12"><label for="lf-stop-conditions">Stop conditions</label><input id="lf-stop-conditions" name="stop_conditions" type="text" placeholder="reply received, opt-out requested" value="${escapeHtml(asListText(followUp.stop_conditions))}" ${editable ? "" : "disabled"} /></div>
        ${editable ? `<div class="flex justify-end mt-12"><button class="btn btn-primary" type="submit">${icon("check")}Save follow-up policy</button></div>` : ""}
      </form>
    </div>
  </section>`;
}

function autonomySection(profile, editable) {
  const autonomy = profile.autonomy || {};
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Autonomy configuration</div>
        <div class="panel-sub">Auto-replies stay off unless explicitly authorized with low-risk, approved-knowledge-only policies.</div>
      </div>
      ${icon("shield", "muted")}
    </div>
    <div class="panel-body">
      <form id="lf-autonomy" class="settings-form" autocomplete="off">
        <div class="field-row cols-2">
          <div class="field"><label for="lf-automation-level">Automation level</label><select id="lf-automation-level" name="automation_level" ${editable ? "" : "disabled"}>${optionList(AUTOMATION_LEVELS, autonomy.automation_level || "none")}</select></div>
          <div class="field" style="justify-content:flex-end"><label class="checkbox"><input type="checkbox" name="auto_replies_enabled" ${autonomy.auto_replies_enabled ? "checked" : ""} ${editable ? "" : "disabled"} /><span>Enable auto-replies (requires authorization)</span></label></div>
        </div>
        <div class="flex flex-wrap gap-16 mt-12">
          <label class="checkbox"><input type="checkbox" name="explicit_authorization" ${autonomy.explicit_authorization ? "checked" : ""} ${editable ? "" : "disabled"} /><span>Explicit authorization</span></label>
          <label class="checkbox"><input type="checkbox" name="low_risk_only" ${autonomy.low_risk_only ? "checked" : ""} ${editable ? "" : "disabled"} /><span>Low-risk replies only</span></label>
          <label class="checkbox"><input type="checkbox" name="require_approved_knowledge_only" ${autonomy.require_approved_knowledge_only ? "checked" : ""} ${editable ? "" : "disabled"} /><span>Approved knowledge only</span></label>
          <label class="checkbox"><input type="checkbox" name="human_review_required" ${autonomy.human_review_required ? "checked" : ""} ${editable ? "" : "disabled"} /><span>Human review required</span></label>
        </div>
        <div class="field mt-12"><label>Permitted auto-reply channels</label>${checkboxList("permitted_auto_reply_channels", CHANNELS, autonomy.permitted_auto_reply_channels)}</div>
        <div class="field mt-12"><label for="lf-auth-note">Authorization note</label><textarea id="lf-auth-note" name="authorization_note" rows="2" maxlength="1000" ${editable ? "" : "disabled"}>${escapeHtml(autonomy.authorization_note || "")}</textarea></div>
        ${editable ? `<div class="flex justify-end mt-12"><button class="btn btn-primary" type="submit">${icon("check")}Save autonomy</button></div>` : ""}
      </form>
    </div>
  </section>`;
}

function knowledgeSection(profile, knowledge, editable) {
  const items = Array.isArray(knowledge) ? knowledge : [];
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Approved knowledge base</div>
        <div class="panel-sub">AI responses may use approved entries only. ${profile.approved_knowledge_count || 0} approved of ${profile.knowledge_item_count || 0} stored item(s).</div>
      </div>
      ${icon("memory", "muted")}
    </div>
    <div class="panel-body">
      ${
        items.length
          ? `<div class="table-wrap"><table class="table"><thead><tr><th>Kind</th><th>Title</th><th>Content</th><th>Status</th><th></th></tr></thead><tbody>${items
              .map(
                (item) => `<tr>
                  <td>${escapeHtml(labelize(item.kind))}</td>
                  <td><strong>${escapeHtml(item.title)}</strong></td>
                  <td class="muted">${escapeHtml(item.content).slice(0, 160)}</td>
                  <td>${item.approved ? badge("approved", "Approved") : badge("pending", "Unapproved")}</td>
                  <td class="flex gap-8">${
                    editable
                      ? `<button class="btn btn-ghost btn-sm" type="button" data-toggle-knowledge="${escapeHtml(item.id)}" data-approved="${item.approved ? "1" : "0"}">${item.approved ? "Unapprove" : "Approve"}</button>
                         <button class="btn btn-ghost btn-sm" type="button" data-delete-knowledge="${escapeHtml(item.id)}" data-title="${escapeHtml(item.title)}">${icon("trash")}</button>`
                      : ""
                  }</td>
                </tr>`,
              )
              .join("")}</tbody></table></div>`
          : emptyState({
              iconName: "memory",
              title: "No approved knowledge yet",
              text: "Add service descriptions, approved prices, policies, FAQs, availability, or response guidelines.",
            })
      }
      ${
        editable
          ? `<form id="lf-knowledge" class="settings-form mt-16">
              <div class="field-row cols-2">
                <div class="field"><label for="lf-knowledge-kind">Kind</label><select id="lf-knowledge-kind" name="kind">${optionList(KNOWLEDGE_KINDS, "faq")}</select></div>
                <div class="field"><label for="lf-knowledge-title">Title</label><input id="lf-knowledge-title" name="title" type="text" required minlength="2" maxlength="200" /></div>
              </div>
              <div class="field mt-12"><label for="lf-knowledge-content">Approved content</label><textarea id="lf-knowledge-content" name="content" required maxlength="10000" rows="3"></textarea></div>
              <label class="checkbox mt-8"><input type="checkbox" name="approved" checked /><span>Approved for AI responses</span></label>
              <div class="flex justify-end mt-12"><button class="btn btn-secondary" type="submit">${icon("plus")}Add knowledge</button></div>
            </form>`
          : ""
      }
    </div>
  </section>`;
}

function reviewSection(profile, editable) {
  const complete = Boolean(profile.completion?.complete);
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Review and completion</div>
        <div class="panel-sub">Completion is a deliberate action. It requires data in every required section.</div>
      </div>
      ${icon("check", "muted")}
    </div>
    <div class="panel-body">
      ${completionCard(profile).replace('<section class="panel">', "").replace("</section>", "")}
      ${editable ? `<div class="flex justify-end mt-12"><button class="btn btn-primary" type="button" id="lf-complete" ${complete ? "disabled" : ""}>${icon("check")}${complete ? "Onboarding complete" : "Mark onboarding complete"}</button></div>` : ""}
    </div>
  </section>`;
}

export async function renderLeadflow(view, _params, ctx) {
  const editable = can("settings.write");

  async function load() {
    try {
      ctx.onRefresh(load);
      const data = await api.leadflowOnboarding();
      if (!ctx.isActive()) return;
      const profile = data.profile || {};
      const knowledge = data.knowledge || [];

      view.innerHTML = `
        ${pageHead({
          eyebrow: "AI LeadFlow",
          title: "Customer onboarding",
          sub: "Configure the first AI automation service. Only approved knowledge is used, external providers stay off unless configured, and nothing is sent automatically.",
          actions: `<a class="btn btn-secondary" href="#/leads">${icon("target")}Open leads</a>`,
        })}
        <div class="callout callout-info mb-16">${icon("shield")}<div><strong>Safety defaults.</strong> Follow-ups, external sending and auto-replies are disabled by default. This interface never stores passwords, tokens or API credentials.</div></div>
        <div class="grid" style="gap:16px">
          ${completionCard(profile)}
          ${businessSection(profile, editable)}
          ${communicationSection(profile, editable)}
          ${knowledgeSection(profile, knowledge, editable)}
          ${qualificationSection(profile, editable)}
          ${followUpSection(profile, editable)}
          ${autonomySection(profile, editable)}
          ${reviewSection(profile, editable)}
        </div>`;

      bind(view, load, editable);
    } catch (error) {
      view.innerHTML = pageHead({ eyebrow: "AI LeadFlow", title: "Customer onboarding" }) +
        `<div class="callout callout-danger">${icon("alert")}<div>${escapeHtml(error.message)}</div></div>`;
    }
  }

  await load();
}

function bind(view, reload, editable) {
  if (!editable) return;

  view.querySelector("#lf-business")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button[type=submit]");
    const form = new FormData(event.currentTarget);
    const hours = {
      timezone: String(form.get("timezone") || "UTC").trim(),
      notes: String(form.get("hours_notes") || "").trim(),
    };
    DAYS.forEach((day) => {
      hours[day] = String(form.get(`hours_${day}`) || "").trim();
    });
    setButtonLoading(button, true);
    try {
      await api.saveLeadflowOnboarding({
        business: {
          business_name: String(form.get("business_name") || "").trim(),
          website: String(form.get("website") || "").trim(),
          industry: String(form.get("industry") || "").trim(),
          country: String(form.get("country") || "").trim(),
          service_regions: splitList(form.get("service_regions")),
          business_description: String(form.get("business_description") || "").trim(),
          services_offered: splitList(form.get("services_offered")),
          operating_hours: hours,
          public_contact_channels: channelsFromText(form.get("public_contact_channels")),
        },
      });
      toast("Business profile saved.", "success");
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  view.querySelector("#lf-communication")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button[type=submit]");
    const form = new FormData(event.currentTarget);
    const enabled = form.getAll("enabled_channels").map(String);
    const crm = {};
    const crmName = String(form.get("crm_name") || "").trim();
    const crmType = String(form.get("crm_type") || "").trim();
    if (crmName) crm.name = crmName;
    if (crmType) crm.type = crmType;
    setButtonLoading(button, true);
    try {
      await api.saveLeadflowOnboarding({
        communication: {
          enabled_channels: enabled,
          preferred_channel: String(form.get("preferred_channel") || "email"),
          preferred_language: String(form.get("preferred_language") || "en").trim(),
          response_style: String(form.get("response_style") || "professional").trim(),
          communication_preferences: kvTextareaToDict(form.get("communication_preferences")),
          crm_information: crm,
          follow_up_rules: splitList(form.get("follow_up_rules")),
        },
      });
      toast("Communication configuration saved.", "success");
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  view.querySelector("#lf-qualification")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button[type=submit]");
    const form = new FormData(event.currentTarget);
    const minScoreRaw = String(form.get("min_score") || "").trim();
    setButtonLoading(button, true);
    try {
      await api.saveLeadflowOnboarding({
        qualification: {
          target_industries: splitList(form.get("target_industries")),
          service_areas: splitList(form.get("service_areas")),
          desired_customer_types: splitList(form.get("desired_customer_types")),
          qualification_criteria: splitList(form.get("qualification_criteria")),
          disqualification_criteria: splitList(form.get("disqualification_criteria")),
          min_score: minScoreRaw === "" ? null : Number(minScoreRaw),
        },
      });
      toast("Qualification rules saved.", "success");
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  view.querySelector("#lf-follow-up")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button[type=submit]");
    const form = new FormData(event.currentTarget);
    const intervals = splitList(form.get("permitted_intervals_hours"))
      .map((value) => Number(value))
      .filter((value) => Number.isFinite(value) && value > 0);
    setButtonLoading(button, true);
    try {
      await api.saveLeadflowOnboarding({
        follow_up: {
          follow_ups_enabled: form.get("follow_ups_enabled") === "on",
          external_sending_enabled: form.get("external_sending_enabled") === "on",
          permitted_intervals_hours: intervals,
          max_attempts: Number(form.get("max_attempts") || 0),
          consent_requirement: String(form.get("consent_requirement") || "explicit").trim(),
          stop_conditions: splitList(form.get("stop_conditions")),
          channel: String(form.get("channel") || "email"),
        },
      });
      toast("Follow-up policy saved.", "success");
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  view.querySelector("#lf-autonomy")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button[type=submit]");
    const form = new FormData(event.currentTarget);
    setButtonLoading(button, true);
    try {
      await api.saveLeadflowOnboarding({
        autonomy: {
          automation_level: String(form.get("automation_level") || "none"),
          auto_replies_enabled: form.get("auto_replies_enabled") === "on",
          explicit_authorization: form.get("explicit_authorization") === "on",
          authorization_note: String(form.get("authorization_note") || "").trim(),
          permitted_auto_reply_channels: form.getAll("permitted_auto_reply_channels").map(String),
          low_risk_only: form.get("low_risk_only") === "on",
          require_approved_knowledge_only: form.get("require_approved_knowledge_only") === "on",
          human_review_required: form.get("human_review_required") === "on",
        },
      });
      toast("Autonomy configuration saved.", "success");
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  view.querySelector("#lf-knowledge")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.currentTarget.querySelector("button[type=submit]");
    const form = new FormData(event.currentTarget);
    setButtonLoading(button, true);
    try {
      await api.createLeadflowKnowledge({
        kind: String(form.get("kind") || "faq"),
        title: String(form.get("title") || "").trim(),
        content: String(form.get("content") || "").trim(),
        approved: form.get("approved") === "on",
      });
      toast("Approved knowledge added.", "success");
      await reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });

  view.querySelectorAll("[data-toggle-knowledge]").forEach((button) => {
    button.addEventListener("click", async () => {
      const approved = button.dataset.approved !== "1";
      try {
        await api.updateLeadflowKnowledge(button.dataset.toggleKnowledge, { approved });
        toast(approved ? "Knowledge approved." : "Knowledge unapproved.", "success");
        await reload();
      } catch (error) {
        toast(error.message, "error");
      }
    });
  });

  view.querySelectorAll("[data-delete-knowledge]").forEach((button) => {
    button.addEventListener("click", async () => {
      const confirmed = await confirmDialog({
        title: "Delete knowledge entry?",
        message: `This removes <strong>${escapeHtml(button.dataset.title || "this entry")}</strong> from the approved knowledge base.`,
        confirmLabel: "Delete entry",
        danger: true,
      });
      if (!confirmed) return;
      try {
        await api.deleteLeadflowKnowledge(button.dataset.deleteKnowledge);
        toast("Knowledge entry deleted.", "success");
        await reload();
      } catch (error) {
        toast(error.message, "error");
      }
    });
  });

  view.querySelector("#lf-complete")?.addEventListener("click", async (event) => {
    const button = event.currentTarget;
    setButtonLoading(button, true);
    try {
      await api.completeLeadflowOnboarding();
      toast("Onboarding marked complete.", "success", 6000);
      await reload();
    } catch (error) {
      toast(error.message, "error", 7000);
      setButtonLoading(button, false);
    }
  });
}

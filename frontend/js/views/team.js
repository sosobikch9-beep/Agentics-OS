import { api } from "../api.js";
import {
  can,
  currentRole,
  isAuthenticated,
  switchWorkspace,
} from "../store.js";
import { escapeHtml, formatDate, timeAgo } from "../utils.js";
import {
  badge,
  emptyState,
  icon,
  mountError,
  openModal,
  pageHead,
  setButtonLoading,
  toast,
} from "../components/ui.js";
import { openAuthGate } from "./auth.js";

const INVITE_ROLES = ["admin", "member", "viewer"];
const ALL_ROLES = ["owner", "admin", "member", "viewer"];
const ONBOARDING_STEPS = [
  ["profile", "Complete your profile"],
  ["workspace", "Name the workspace"],
  ["plan", "Choose a plan"],
  ["first_objective", "Create a first objective"],
];
const MATRIX_PERMISSIONS = [
  ["workspace.update", "Rename workspace"],
  ["settings.write", "Change settings"],
  ["member.invite", "Invite members"],
  ["member.role", "Change roles"],
  ["billing.manage", "Manage billing"],
  ["lead.write", "Edit leads"],
  ["campaign.write", "Edit campaigns"],
  ["objective.write", "Create objectives"],
  ["task.execute", "Execute tasks"],
  ["approval.decide", "Decide approvals"],
  ["project.write", "Manage projects"],
  ["report.generate", "Generate reports"],
];

function legacyPanel() {
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">You are using legacy access</div>
        <div class="panel-sub">No account is signed in. The dashboard is mapped to the local default workspace.</div>
      </div>
    </div>
    <div class="panel-body">
      <div class="callout callout-info">${icon("lock")}<div><strong>Legacy mode keeps v0.1 working.</strong> Create an account to use multi-tenant workspaces, team roles, onboarding and simulated billing. Your existing default-workspace data is preserved.</div></div>
      <div class="form-actions mt-16">
        <button class="btn btn-primary" type="button" id="legacy-signin">${icon("lock")}Sign in</button>
        <button class="btn btn-secondary" type="button" id="legacy-register">${icon("sparkles")}Create account</button>
      </div>
    </div>
  </section>`;
}

function roleBadge(role) {
  return `<span class="chip chip-role-${escapeHtml(role)}">${escapeHtml(role)}</span>`;
}

function membersPanel(workspaceId, members) {
  const editable = can("member.role");
  const removable = can("member.remove");
  const invite = can("member.invite");
  const memberOptions = INVITE_ROLES.map(
    (role) => `<option value="${role}">${escapeHtml(role)}</option>`,
  ).join("");

  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Team members</div>
        <div class="panel-sub">${members.length} active member(s). Invites only work for already-registered accounts.</div>
      </div>
      ${roleBadge(currentRole())}
    </div>
    <div class="panel-body">
      <div class="table-wrap"><table class="table">
        <thead><tr><th>Member</th><th>Role</th><th>Last login</th><th></th></tr></thead>
        <tbody>${members
          .map(
            (member) => `<tr>
              <td><strong>${escapeHtml(member.name || member.email)}</strong><div class="muted" style="font-size:.7rem">${escapeHtml(member.email)}</div></td>
              <td>${
                editable && member.role !== "owner"
                  ? `<select data-member-role="${escapeHtml(member.id)}" style="max-width:130px">${ALL_ROLES.map((role) => `<option value="${role}" ${role === member.role ? "selected" : ""}>${escapeHtml(role)}</option>`).join("")}</select>`
                  : roleBadge(member.role)
              }</td>
              <td class="muted">${escapeHtml(member.last_login_at ? timeAgo(member.last_login_at) : "never")}</td>
              <td style="text-align:right">${removable && member.role !== "owner" ? `<button class="icon-btn icon-btn-sm" type="button" data-remove-member="${escapeHtml(member.id)}" aria-label="Remove member">${icon("trash")}</button>` : ""}</td>
            </tr>`,
          )
          .join("")}</tbody>
      </table></div>
      ${
        invite
          ? `<form class="toolbar mt-16" id="invite-form" autocomplete="off">
              <input type="email" name="email" required placeholder="teammate@company.com" maxlength="254" style="min-width:220px" />
              <select name="role">${memberOptions}</select>
              <button class="btn btn-secondary btn-sm" type="submit">${icon("plus")}Invite member</button>
            </form>`
          : ""
      }
    </div>
  </section>`;
}

function permissionsPanel(matrix) {
  if (!matrix) return "";
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Role permissions</div>
        <div class="panel-sub">Seeded server-side and enforced on every request. The owner role is a superset.</div>
      </div>
    </div>
    <div class="panel-body">
      <div class="table-wrap"><table class="table">
        <thead><tr><th>Permission</th>${ALL_ROLES.map((role) => `<th>${escapeHtml(role)}</th>`).join("")}</tr></thead>
        <tbody>${MATRIX_PERMISSIONS.map(
          ([permission, label]) => `<tr>
            <td><strong>${escapeHtml(label)}</strong><div class="muted mono" style="font-size:.66rem">${escapeHtml(permission)}</div></td>
            ${ALL_ROLES.map((role) => `<td>${(matrix[role] || []).includes(permission) ? `<span class="perm-yes">${icon("check")}</span>` : `<span class="perm-no">—</span>`}</td>`).join("")}
          </tr>`,
        ).join("")}</tbody>
      </table></div>
    </div>
  </section>`;
}

function onboardingPanel(workspaceId, onboarding) {
  const steps = onboarding?.steps || {};
  return `<section class="panel">
    <div class="panel-head">
      <div>
        <div class="panel-title">Onboarding</div>
        <div class="panel-sub">${onboarding?.completed ? "Completed" : `Next step: ${escapeHtml(onboarding?.next_step || "—")}`}</div>
      </div>
      ${onboarding?.completed ? `<span class="badge badge-completed no-dot">${icon("check")}complete</span>` : ""}
    </div>
    <div class="panel-body">
      <div class="checklist">${ONBOARDING_STEPS.map(
        ([step, label]) => `<label class="checklist-row">
          <input type="checkbox" data-onboarding="${step}" ${steps[step] ? "checked" : ""} />
          <span>${escapeHtml(label)}</span>
        </label>`,
      ).join("")}</div>
    </div>
  </section>`;
}

function profilePanel(user) {
  return `<section class="panel">
    <div class="panel-head">
      <div><div class="panel-title">Your profile</div><div class="panel-sub">Account settings apply across all of your workspaces.</div></div>
      ${icon("agents", "muted")}
    </div>
    <div class="panel-body">
      <form id="profile-form" class="settings-form" autocomplete="off">
        <div class="field-row cols-2">
          <div class="field"><label for="profile-name">Name</label><input id="profile-name" name="name" type="text" required maxlength="120" value="${escapeHtml(user.name || "")}" /></div>
          <div class="field"><label for="profile-email">Email</label><input id="profile-email" name="email" type="email" required maxlength="254" value="${escapeHtml(user.email || "")}" /></div>
        </div>
        <div class="form-actions"><button class="btn btn-primary" type="submit" id="save-profile">${icon("check")}Save profile</button></div>
      </form>
    </div>
  </section>`;
}

function passwordPanel() {
  return `<section class="panel">
    <div class="panel-head">
      <div><div class="panel-title">Password</div><div class="panel-sub">PBKDF2-HMAC-SHA256 with a per-user salt. Changing it does not revoke other sessions.</div></div>
      ${icon("lock", "muted")}
    </div>
    <div class="panel-body">
      <form id="password-form" class="settings-form" autocomplete="off">
        <div class="field-row cols-2">
          <div class="field"><label for="current-password">Current password</label><input id="current-password" name="current_password" type="password" required maxlength="512" autocomplete="current-password" /></div>
          <div class="field"><label for="new-password">New password</label><input id="new-password" name="new_password" type="password" required minlength="8" maxlength="512" autocomplete="new-password" /></div>
        </div>
        <div class="form-actions"><button class="btn btn-secondary" type="submit" id="save-password">${icon("lock")}Change password</button></div>
      </form>
    </div>
  </section>`;
}

function openWorkspaceModal(reload) {
  const modal = openModal({
    title: "Create a workspace",
    subtitle: "Workspaces are fully isolated. You become the owner of the new workspace.",
    body: `<form id="workspace-form" class="settings-form">
      <div class="field"><label for="workspace-name">Workspace name</label><input id="workspace-name" name="name" type="text" required minlength="2" maxlength="120" placeholder="Second studio" /></div>
    </form>`,
    footer: `<button class="btn btn-ghost" type="button" data-close>Cancel</button>
      <button class="btn btn-primary" type="button" id="save-workspace">${icon("plus")}Create &amp; switch</button>`,
  });
  modal.modal.querySelector("#save-workspace").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    const name = modal.modal.querySelector("#workspace-name").value.trim();
    if (name.length < 2) {
      toast("Give the workspace a name.", "error");
      return;
    }
    setButtonLoading(button, true);
    try {
      const workspace = await api.createWorkspace({ name });
      await switchWorkspace(workspace.id);
      toast("Workspace created. Switching…", "success", 1600);
      window.location.reload();
    } catch (error) {
      toast(error.message, "error", 6500);
      setButtonLoading(button, false);
    }
  });
}

export async function renderTeam(view, _params, ctx) {
  async function load() {
    try {
      ctx.onRefresh(load);
      if (!isAuthenticated()) {
        view.innerHTML = `${pageHead({
          eyebrow: "Workspace & access",
          title: "Team & Access",
          sub: "Multi-tenant workspaces, roles, onboarding and account settings require an account.",
        })}${legacyPanel()}`;
        view.querySelector("#legacy-signin")?.addEventListener("click", () =>
          openAuthGate({ dismissible: true, mode: "login" }),
        );
        view.querySelector("#legacy-register")?.addEventListener("click", () =>
          openAuthGate({ dismissible: true, mode: "register" }),
        );
        return;
      }

      const session = (await api.me());
      const workspaceId = session.workspace_id;
      const [workspace, memberData, permissionData, onboarding] = await Promise.all([
        api.workspace(workspaceId),
        api.members(workspaceId),
        api.permissions(),
        api.onboarding(workspaceId),
      ]);
      if (!ctx.isActive()) return;

      const members = memberData.members || [];
      const canRename = can("workspace.update");

      view.innerHTML = `
        ${pageHead({
          eyebrow: "Workspace & access",
          title: workspace.name,
          sub: `Signed in as ${session.user?.email || "member"} · role ${workspace.role}. Data is isolated to this workspace.`,
          actions: `<button class="btn btn-secondary" type="button" id="new-workspace">${icon("plus")}New workspace</button>`,
        })}

        <div class="callout callout-info mb-16">${icon("shield")}<div><strong>Strict workspace isolation.</strong> Leads, tasks, projects, reports, settings and usage counters are filtered by workspace on every request. Switching workspaces issues a new session token.</div></div>

        <div class="grid-2">
          <div class="flex" style="flex-direction:column;gap:16px;min-width:0">
            ${membersPanel(workspaceId, members)}
            ${workspacePanel(workspace, canRename)}
            ${onboardingPanel(workspaceId, onboarding)}
          </div>
          <div class="flex" style="flex-direction:column;gap:16px;min-width:0">
            ${profilePanel(session.user || {})}
            ${passwordPanel()}
            ${permissionsPanel(permissionData.permissions)}
          </div>
        </div>`;

      view.querySelector("#new-workspace")?.addEventListener("click", () => openWorkspaceModal(load));

      /* Members */
      view.querySelector("#invite-form")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const data = new FormData(form);
        const email = String(data.get("email") || "").trim();
        if (!email) {
          toast("Enter an email address.", "error");
          return;
        }
        try {
          await api.inviteMember(workspaceId, {
            email,
            role: String(data.get("role") || "member"),
          });
          toast("Member added to the workspace.", "success");
          await load();
        } catch (error) {
          toast(error.message, "error", 7000);
        }
      });
      view.querySelectorAll("[data-member-role]").forEach((select) => {
        select.addEventListener("change", async () => {
          try {
            await api.updateMember(workspaceId, select.dataset.memberRole, { role: select.value });
            toast("Role updated. Permissions are re-read per request.", "success", 3200);
            await load();
          } catch (error) {
            toast(error.message, "error", 7000);
            await load();
          }
        });
      });
      view.querySelectorAll("[data-remove-member]").forEach((button) => {
        button.addEventListener("click", async () => {
          try {
            await api.removeMember(workspaceId, button.dataset.removeMember);
            toast("Member removed.", "success");
            await load();
          } catch (error) {
            toast(error.message, "error", 7000);
          }
        });
      });

      /* Onboarding */
      view.querySelectorAll("[data-onboarding]").forEach((checkbox) => {
        checkbox.addEventListener("change", async () => {
          try {
            await api.updateOnboarding(workspaceId, {
              step: checkbox.dataset.onboarding,
              value: checkbox.checked,
            });
            await load();
          } catch (error) {
            toast(error.message, "error");
            await load();
          }
        });
      });

      /* Profile */
      view.querySelector("#profile-form")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = view.querySelector("#save-profile");
        const form = event.currentTarget;
        const data = new FormData(form);
        setButtonLoading(button, true);
        try {
          await api.updateProfile({
            name: String(data.get("name") || "").trim(),
            email: String(data.get("email") || "").trim(),
          });
          toast("Profile saved.", "success");
          await load();
        } catch (error) {
          toast(error.message, "error", 7000);
          setButtonLoading(button, false);
        }
      });

      /* Password */
      view.querySelector("#password-form")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const button = view.querySelector("#save-password");
        const form = event.currentTarget;
        const data = new FormData(form);
        setButtonLoading(button, true);
        try {
          await api.changePassword({
            current_password: String(data.get("current_password") || ""),
            new_password: String(data.get("new_password") || ""),
          });
          form.reset();
          toast("Password changed.", "success");
        } catch (error) {
          toast(error.message, "error", 7000);
        } finally {
          setButtonLoading(button, false);
        }
      });

      /* Workspace rename */
      view.querySelector("#workspace-form-inline")?.addEventListener("submit", async (event) => {
        event.preventDefault();
        const form = event.currentTarget;
        const data = new FormData(form);
        try {
          await api.updateWorkspace(workspaceId, { name: String(data.get("name") || "").trim() });
          toast("Workspace renamed.", "success");
          await load();
        } catch (error) {
          toast(error.message, "error");
        }
      });
    } catch (error) {
      if (!ctx.isActive()) return;
      mountError(view, error, load);
    }
  }

  await load();
}

function workspacePanel(workspace, canRename) {
  return `<section class="panel">
    <div class="panel-head">
      <div><div class="panel-title">Workspace</div><div class="panel-sub">Created ${escapeHtml(formatDate(workspace.created_at))}</div></div>
      ${roleBadge(workspace.role)}
    </div>
    <div class="panel-body">
      <div class="kv mb-12">
        <div><span>Slug</span><strong class="mono">${escapeHtml(workspace.slug)}</strong></div>
        <div><span>Members</span><strong>${workspace.member_count || 0}</strong></div>
        <div><span>Plan</span><strong>${escapeHtml(workspace.subscription?.plan_name || "—")}</strong></div>
        <div><span>Onboarding</span><strong>${workspace.onboarding_completed ? "complete" : "in progress"}</strong></div>
      </div>
      ${
        canRename
          ? `<form id="workspace-form-inline" class="toolbar">
              <input type="text" name="name" required minlength="2" maxlength="120" value="${escapeHtml(workspace.name)}" style="min-width:200px" />
              <button class="btn btn-secondary btn-sm" type="submit">${icon("check")}Rename</button>
            </form>`
          : ""
      }
      <div class="form-actions mt-12"><a class="btn btn-ghost btn-sm" href="#/billing">${icon("chart")}View billing &amp; usage</a></div>
    </div>
  </section>`;
}

"use client";


import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { EllipsisVertical } from "lucide-react";

import { IfButton, IfHelp, IfInput, IfLabel, IfModal, IfNativeSelect, IfSegmented } from "@/components/ui/infloww";
import { EditorFooter } from "@/components/ui/ifModal";
import { menuKeys, useOutsideClose } from "@/components/ui/Menu";
import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { AccessEditor } from "@/components/employees/EmployeeAccess";
import { DeviceList, useDevices } from "@/components/settings/LoginDevicesCard";
import {
  buildEmployeeRequest, canSaveEmployee, picksNoCreators, type SignIn,
} from "@/components/employees/employeeRequest";
import { errText } from "@/lib/errText";
import { shareOrCopy, useInNativeShell } from "@/lib/nativeShell";
import { relay, type AccountMeta, type Employee } from "@/lib/relay";
import type { EmployeeGroup } from "@/lib/employeeGroups";
import type { PermissionRole } from "@/components/settings/PermissionEditor";
import { cn } from "@/lib/utils";

export const ROLE_SETTINGS_HREF = "/settings/roles";
export function ManageRolesLink({ className }: { className?: string }) {
  return (
    <Link href={ROLE_SETTINGS_HREF} className={cn("text-xs text-accent hover:underline whitespace-nowrap", className)}>
      Manage roles &amp; permissions
    </Link>
  );
}


export function Modal({ open, onOpenChange, title, children, footerSlot = false }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: React.ReactNode;
  wide?: boolean;
  footerSlot?: boolean;
}) {
  if (!open) return null;
  return (
    <IfModal title={title} width={520} onClose={() => onOpenChange(false)} footerSlot={footerSlot}>
      {children}
    </IfModal>
  );
}

function Footer({ form, error, saving, canSave, label, onCancel }: {
  form: string;
  error: unknown;
  saving: boolean;
  canSave: boolean;
  label: string;
  onCancel: () => void;
}) {
  return (
    <EditorFooter>
      {error != null && <span role="alert" className="mr-auto text-[12px] text-err">{errText(error, "save failed")}</span>}
      <IfButton onClick={onCancel}>Cancel</IfButton>
      <IfButton type="submit" form={form} variant="primary" disabled={!canSave || saving}>{saving ? "Saving…" : label}</IfButton>
    </EditorFooter>
  );
}

export const assignableRoles = (roles: PermissionRole[]) => roles.filter((r) => r.id !== "owner");

const roleOrChatter = (roles: PermissionRole[], id: string | undefined) =>
  id && assignableRoles(roles).some((r) => r.id === id) ? id : "chatter";

function RoleSelect({ id, roles, value, onChange }: {
  id: string;
  roles: PermissionRole[];
  value: string;
  onChange: (roleId: string) => void;
}) {
  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <IfLabel htmlFor={id}>Role</IfLabel>
        <ManageRolesLink />
      </div>
      <IfNativeSelect id={id} value={value} onChange={(e) => onChange(e.target.value)} className="w-full">
        {assignableRoles(roles).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
      </IfNativeSelect>
    </div>
  );
}

function CreatorPicker({ creators, value, onChange }: {
  creators: AccountMeta[];
  value: string[] | null;
  onChange: (ids: string[] | null) => void;
}) {
  const all = value === null;
  const flip = (id: string) => {
    const cur = value ?? [];
    onChange(cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);
  };
  return (
    <fieldset>
      <legend className="mb-2 block text-[14px] text-fg">Creators</legend>
      <label className="mb-2 flex items-center gap-2">
        <input type="checkbox" checked={all} onChange={() => onChange(all ? [] : null)} />
        All creators
      </label>
      {!all && (
        <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 max-h-40 overflow-y-auto rounded-md border border-border p-2">
          {creators.length === 0 && <span className="text-[12px] text-muted">No creators yet.</span>}
          {creators.map((c) => (
            <label key={c.id} className="flex min-w-0 items-center gap-2">
              <input type="checkbox" checked={(value ?? []).includes(c.id)} onChange={() => flip(c.id)} />
              <span className="truncate">{c.nickname || c.name || c.id}</span>
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}

const SIGN_IN: Array<{ key: SignIn; label: string }> = [
  { key: "create", label: "Create login" },
  { key: "invite", label: "Invite link" },
  { key: "existing", label: "Existing login" },
];

export interface InviteResp { token: string; expires_at: string; accept_path: string; }

function InviteLink({ invite, onDone }: { invite: InviteResp; onDone: () => void }) {
  const linkId = useId();
  const [done, setDone] = useState<"shared" | "copied" | null>(null);
  const url = `${typeof window !== "undefined" ? window.location.origin : ""}${invite.accept_path}`;
  return (
    <div>
      <p className="mb-4">
        Send this link to the new employee. They pick a username and password, and join your team with the role
        and creators you chose. It works once and expires {new Date(invite.expires_at).toLocaleString()}.
      </p>
      <IfLabel htmlFor={linkId}>Invite link</IfLabel>
      <div className="flex items-center gap-2">
        <IfInput id={linkId} readOnly value={url} onFocus={(e) => e.currentTarget.select()} className="min-w-0 flex-1" />
        <IfButton onClick={async () => {
          try {
            const how = await shareOrCopy(url);
            if (how) setDone(how);
          } catch { }
        }}>{done === "shared" ? "Shared" : done ? "Copied" : "Copy"}</IfButton>
      </div>
      <EditorFooter><IfButton variant="primary" onClick={onDone}>Done</IfButton></EditorFooter>
    </div>
  );
}

export function InviteLinkModal({ invite, onClose }: { invite: InviteResp; onClose: () => void }) {
  return (
    <Modal open onOpenChange={onClose} title="Invite link" footerSlot>
      <InviteLink invite={invite} onDone={onClose} />
    </Modal>
  );
}

export function EmployeeFormModal({ employee, roleId, roles, creators, groups, onClose }: {
  employee?: Employee;
  roleId?: string;
  roles: PermissionRole[];
  creators: AccountMeta[];
  groups: EmployeeGroup[];
  onClose: () => void;
}) {
  return (
    <Modal open onOpenChange={onClose} title={employee ? "Edit employee" : "Add employee"} wide footerSlot>
      <EmployeeForm
        employee={employee}
        initialRole={roleOrChatter(roles, roleId)}
        roles={roles}
        creators={creators}
        groups={groups}
        onDone={onClose}
      />
    </Modal>
  );
}

function EmployeeForm({ employee, initialRole, roles, creators, groups, onDone }: {
  employee?: Employee;
  initialRole: string;
  roles: PermissionRole[];
  creators: AccountMeta[];
  groups: EmployeeGroup[];
  onDone: () => void;
}) {
  const formId = useId();
  const qc = useQueryClient();
  const inShell = useInNativeShell();
  const [chosenSignIn, setSignIn] = useState<SignIn>("create");
  const signIn: SignIn = inShell && chosenSignIn === "create" ? "invite" : chosenSignIn;
  const [name, setName] = useState(employee?.display_name ?? "");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState(initialRole);
  const [groupId, setGroupId] = useState<string>(employee?.group_id != null ? String(employee.group_id) : "");
  const [accountIds, setAccountIds] = useState<string[] | null>(employee ? employee.account_ids ?? null : null);
  const [invite, setInvite] = useState<InviteResp | null>(null);

  const form = { employeeId: employee?.id, signIn, name, username, password, role, groupId, accountIds };
  const saveM = useMutation({
    mutationFn: async (): Promise<InviteResp | null> => {
      const req = buildEmployeeRequest(form);
      if (req.kind === "invite") return relay.post<InviteResp>(req.path, req.body);
      await (req.kind === "setup" ? relay.put<unknown>(req.path, req.body) : relay.post<unknown>(req.path, req.body));
      return null;
    },
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ["employees"] });
      void qc.invalidateQueries({ queryKey: ["settings-blob", "roles"] });
      if (res) setInvite(res); else onDone();
    },
  });

  const kind = buildEmployeeRequest(form).kind;
  const noCreators = picksNoCreators(form);
  const canSave = canSaveEmployee(form);

  if (invite) return <InviteLink invite={invite} onDone={onDone} />;

  return (
    <form id={formId} onSubmit={(e) => { e.preventDefault(); if (canSave) saveM.mutate(); }} className="space-y-4">
      {!employee && (
        <IfSegmented aria-label="How they sign in" className="max-w-full overflow-x-auto" value={signIn} onChange={setSignIn}
          options={SIGN_IN.filter((o) => !inShell || o.key !== "create").map((o) => ({ value: o.key, label: o.label }))} />
      )}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <div className={cn(employee && "sm:col-span-2")}>
          <IfLabel htmlFor="emp-name" required>Name</IfLabel>
          <IfInput id="emp-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={64}
            placeholder="Their name on your team" className="w-full" />
        </div>
        {!employee && signIn !== "invite" && (
          <div>
            <IfLabel htmlFor="emp-username" required>Username</IfLabel>
            <IfInput id="emp-username" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off"
              placeholder={signIn === "existing" ? "Their existing username" : "3-32 chars, a-z 0-9 . _ -"} className="w-full" />
          </div>
        )}
        {!employee && signIn === "create" && (
          <div>
            <IfLabel htmlFor="emp-password" required>Password</IfLabel>
            <IfInput id="emp-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)}
              autoComplete="new-password" placeholder="At least 6 characters" className="w-full" />
          </div>
        )}
        <RoleSelect id="emp-role" roles={roles} value={role} onChange={setRole} />
        <div>
          <IfLabel htmlFor="emp-group">Group</IfLabel>
          <IfNativeSelect id="emp-group" value={groupId} onChange={(e) => setGroupId(e.target.value)} className="w-full">
            <option value="">No group</option>
            {groups.map((g) => <option key={g.id} value={String(g.id)}>{g.name}</option>)}
          </IfNativeSelect>
        </div>
      </div>
      <CreatorPicker creators={creators} value={accountIds} onChange={setAccountIds} />
      {noCreators && <IfHelp className="-mt-2">Pick at least one creator, or All creators.</IfHelp>}
      <Footer form={formId} error={saveM.error} saving={saveM.isPending} canSave={canSave}
        label={kind === "setup" ? "Save" : kind === "invite" ? "Create invite link" : "Add employee"} onCancel={onDone} />
    </form>
  );
}

export function RoleModal({ employee, roleId, roles, onClose }: {
  employee: Employee;
  roleId: string;
  roles: PermissionRole[];
  onClose: () => void;
}) {
  return (
    <Modal open onOpenChange={onClose} title="Set role" footerSlot>
      <RoleForm employee={employee} initial={roleId} roles={roles} onDone={onClose} />
    </Modal>
  );
}

function RoleForm({ employee, initial, roles, onDone }: {
  employee: Employee;
  initial: string;
  roles: PermissionRole[];
  onDone: () => void;
}) {
  const formId = useId();
  const qc = useQueryClient();
  const [role, setRole] = useState(roleOrChatter(roles, initial));
  const saveM = useMutation({
    mutationFn: () => relay.put<unknown>(`/admin/employees/${employee.id}/setup`, { role_id: role || null }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["settings-blob", "roles"] });
      onDone();
    },
  });
  const desc = roles.find((r) => r.id === role)?.description;
  return (
    <form id={formId} onSubmit={(e) => { e.preventDefault(); saveM.mutate(); }}>
      <p className="mb-4 text-fg-dim">{employee.display_name}{employee.username ? ` (@${employee.username})` : ""}</p>
      <RoleSelect id={`${formId}-role`} roles={roles} value={role} onChange={setRole} />
      {desc && <IfHelp>{desc}</IfHelp>}
      <Footer form={formId} error={saveM.error} saving={saveM.isPending} canSave={role !== initial} label="Save" onCancel={onDone} />
    </form>
  );
}

export function ResetPasswordModal({ employee, onClose }: { employee: Employee; onClose: () => void }) {
  return (
    <Modal open onOpenChange={onClose} title="Reset password" footerSlot>
      <PasswordForm employee={employee} onDone={onClose} />
    </Modal>
  );
}

function PasswordForm({ employee, onDone }: { employee: Employee; onDone: () => void }) {
  const formId = useId();
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const saveM = useMutation({
    mutationFn: () => relay.post<unknown>(`/admin/employees/${employee.id}/password`, { password: pw }),
  });
  if (saveM.isSuccess) {
    return (
      <div>
        <p>
          {employee.display_name}&rsquo;s password is changed. Give them the new one; it works from their next sign-in.
        </p>
        <EditorFooter><IfButton variant="primary" onClick={onDone}>Done</IfButton></EditorFooter>
      </div>
    );
  }
  const mismatch = again !== "" && again !== pw;
  return (
    <form id={formId} onSubmit={(e) => { e.preventDefault(); saveM.mutate(); }} className="space-y-4">
      <p className="text-fg-dim">
        Set a new password for <span className="text-fg">{employee.display_name}</span>
        {employee.username ? <> (<span>@{employee.username}</span>)</> : null}.
      </p>
      <div>
        <IfLabel htmlFor={`${formId}-pw`} required>New password</IfLabel>
        <IfInput id={`${formId}-pw`} type="password" value={pw} onChange={(e) => setPw(e.target.value)}
          autoComplete="new-password" placeholder="At least 6 characters" className="w-full" />
      </div>
      <div>
        <IfLabel htmlFor={`${formId}-again`} required>Confirm password</IfLabel>
        <IfInput id={`${formId}-again`} type="password" value={again} onChange={(e) => setAgain(e.target.value)}
          autoComplete="new-password" className="w-full" />
        {mismatch && <div className="mt-1 text-[12px] text-err">The passwords don&rsquo;t match.</div>}
      </div>
      <Footer form={formId} error={saveM.error} saving={saveM.isPending} canSave={pw.length >= 6 && pw === again}
        label="Reset password" onCancel={onDone} />
    </form>
  );
}

export function DevicesModal({ employee, onClose }: { employee: Employee; onClose: () => void }) {
  const { q, m, error, logout } = useDevices(employee.id, ["employees", employee.id, "sessions"]);
  return (
    <Modal open onOpenChange={onClose} title="Devices">
      <p className="mb-2 text-fg-dim">{employee.display_name}{employee.username ? ` (@${employee.username})` : ""}</p>
      {q.data ? (q.data.sessions.length
        ? <DeviceList sessions={q.data.sessions} onLogout={logout} disabled={m.isPending} />
        : <p className="text-fg-dim">Not logged in anywhere.</p>)
        : !error && <p className="text-fg-dim">…</p>}
      {error && <p role="alert" className="mt-2 text-sm text-err">{error.message}</p>}
    </Modal>
  );
}

export function AccessLimitsModal({ employee, onClose }: { employee: Employee; onClose: () => void }) {
  return (
    <Modal open onOpenChange={onClose} title="Access limits" wide>
      {employee.chatter_id && <AccessEditor chatterId={employee.chatter_id} />}
    </Modal>
  );
}

export interface RowMenuItem {
  label: string;
  onClick?: () => void;
  disabled?: boolean;
  title?: string;
  danger?: boolean;
  className?: string;
}

const TRIGGER = {
  link: "text-[14px] text-muted hover:text-accent",
  outline: "inline-flex h-8 w-40 items-center justify-center gap-2 rounded border border-[#1677ff] text-[14px] font-medium text-[#1677ff] hover:bg-[#1677ff]/10",
  kebab: "grid h-6 w-6 shrink-0 place-items-center rounded text-fg-dim hover:text-fg",
} as const;

export function RowMenu({ label = "More", ariaLabel, items, variant = "link", disabled = false, guard }: {
  label?: string;
  ariaLabel?: string;
  items: RowMenuItem[];
  variant?: keyof typeof TRIGGER;
  disabled?: boolean;
  guard?: () => boolean;
}) {
  const panel = useRef<HTMLDivElement | null>(null);
  const { open, setOpen, ref: btn } = useOutsideClose<HTMLButtonElement>({ extraRefs: [panel] });
  const hydrated = useHydrated();
  usePortalOwner(panel, btn, open);
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null);

  if (open && disabled) setOpen(false);

  useLayoutEffect(() => {
    if (!open || !btn.current) return;
    const r = btn.current.getBoundingClientRect();
    const h = panel.current?.offsetHeight ?? 180;
    const w = 184;
    const below = r.bottom + 4 + h <= window.innerHeight;
    setPos({ top: below ? r.bottom + 4 : Math.max(8, r.top - 4 - h), left: Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8)) });
  }, [open, btn]);

  useEffect(() => {
    if (!open) return;
    const onScroll = (e: Event) => {
      if (e.target instanceof Node && panel.current?.contains(e.target)) return;
      setOpen(false);
    };
    const onResize = () => setOpen(false);
    window.addEventListener("resize", onResize);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("resize", onResize);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, setOpen]);

  const closeRefocus = () => {
    setOpen(false);
    btn.current?.focus();
  };

  return (
    <>
      <button ref={btn} type="button" aria-haspopup="menu" aria-expanded={open} aria-label={ariaLabel} disabled={disabled}
        onClick={() => { if (!open && guard && !guard()) return; setOpen((o) => !o); }}
        onKeyDown={(e) => open && menuKeys(e, closeRefocus, panel.current)}
        className={cn(TRIGGER[variant], "disabled:cursor-not-allowed disabled:opacity-50")}>
        {variant === "kebab" ? <EllipsisVertical aria-hidden className="h-4 w-4" /> : label}
        {variant === "outline" && (
          <svg aria-hidden viewBox="0 0 12 12" className="h-[15px] w-[15px]"><path d="M3 4.5 6 7.5 9 4.5" fill="none" stroke="currentColor" strokeWidth="1.2" /></svg>
        )}
      </button>
      {open && hydrated && createPortal(
        <div ref={panel} role="menu" style={{ position: "fixed", top: pos?.top ?? -9999, left: pos?.left ?? -9999, width: 184 }}
          onKeyDown={(e) => menuKeys(e, closeRefocus, panel.current)}
          className={cn("rounded-lg border border-border bg-panel p-1 shadow-xl", POPUP_Z)}>
          {items.map((item) => (
            <button key={item.label} type="button" role="menuitem" disabled={item.disabled} title={item.title}
              onClick={() => { setOpen(false); item.onClick?.(); }}
              className={cn(
                "w-full text-left px-3 py-2 rounded-md text-sm",
                item.disabled ? "text-fg-dim opacity-50 cursor-not-allowed"
                  : cn(item.danger ? "text-err hover:bg-err/10" : "hover:bg-bg-elev-1", item.className),
              )}>
              {item.label}
            </button>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}

"use client";


import { useState, type ReactNode } from "react";
import Link from "next/link";
import * as Dialog from "@radix-ui/react-dialog";
import { Plus } from "lucide-react";

import { useSettingsBlob } from "@/lib/settingsBlob";
import { useRoster } from "@/hooks/useRoster";
import { useUser } from "@/contexts/UserContext";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import {
  BlobNotes, Card, Field, FieldInput, FieldTextarea, IF_BTN, IF_BTN_PRIMARY, LoadError, NotAppliedYet, SettingsPanel, SettingsTable,
  Switch, TABLE_CELL, TABLE_ROW, type TableColumn,
} from "@/components/settings/SettingsPanel";
import PermissionEditor, { type PermissionRole } from "@/components/settings/PermissionEditor";
import {
  allPages, assignedRole, isBuiltIn, withBuiltIns, type RolesBlob,
} from "@/lib/roles";
import { IF_MODAL_BOX, IF_MODAL_MASK } from "@/components/ui/ifModal";
import { IfButton, IfInput, IfSelect, type IfOption } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";
import { ifAlert, ifConfirm } from "@/components/ui/ifConfirm";

const ENFORCE = "Enforce role permissions";

const COLUMNS: TableColumn[] = [
  "Role",
  { label: "Description", className: "hidden sm:table-cell" },
  { label: "Users", className: "hidden md:table-cell" },
  "Status",
  "Operations",
];

const LOCKED_BUILT_INS = new Set(["owner", "admin"]);
const isLockedBuiltIn = (id: string) => LOCKED_BUILT_INS.has(id);

const BUILT_IN_DESCRIPTIONS: Record<string, string> = {
  owner: "Full access; owns the Agency",
  admin: "Full access to every page",
  "team-leader": "Chatting, creators, employees and reports for their team",
  chatter: "Dashboard and chatting pages, own chats only",
  creator: "OF Manager pages: posts, vault, queue, profile",
};
const roleDescription = (r: PermissionRole) => r.description || BUILT_IN_DESCRIPTIONS[r.id] || "";

const isOff = (r: PermissionRole) => r.disabled === true && !isBuiltIn(r.id);

type RoleStatus = "all" | "active" | "disabled";
const STATUS_OPTIONS: IfOption<RoleStatus>[] = [
  { value: "all", label: "All" },
  { value: "active", label: "Active" },
  { value: "disabled", label: "Disabled" },
];
type RoleFilters = { name: string; status: RoleStatus };
const NO_FILTERS: RoleFilters = { name: "", status: "all" };
const FILTER_LABEL = "flex items-center gap-2 text-[14px] text-fg-dim whitespace-nowrap";

export function filterRoles(roles: PermissionRole[], f: RoleFilters): PermissionRole[] {
  const q = f.name.trim().toLowerCase();
  return roles.filter((r) =>
    (!q || r.name.toLowerCase().includes(q))
    && (f.status === "all" || (f.status === "disabled") === isOff(r)));
}

const OPERATION = "text-[var(--if-accent)] cursor-pointer disabled:text-[var(--if-fg-3)] disabled:opacity-50 disabled:cursor-not-allowed";
const DELETE = "text-[#ff7c71] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed";
const OP_SEP = "hidden sm:inline-block h-3.5 w-px bg-[var(--if-line)]";

function TableBlock({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mb-8">
      <h3 className="mb-4 text-[length:var(--if-fs-lg)] font-medium text-[var(--if-fg)]">{title}</h3>
      {children}
    </section>
  );
}

const DEFAULT_ROLE = "chatter";


function SaveError({ error }: { error: string | null }) {
  if (!error) return null;
  return <span role="alert" className="text-[length:var(--if-fs-sm)] text-[var(--if-danger)]">{error}</span>;
}

function RoleForm({ role, roles, saving, error, onSubmit, onCancel }: {
  role?: PermissionRole;
  roles: PermissionRole[];
  saving: boolean;
  error: string | null;
  onSubmit: (name: string, description: string) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(role?.name ?? "");
  const [description, setDescription] = useState(role?.description ?? "");
  const key = name.trim().toLowerCase();
  const taken = roles.some((r) => r.id !== role?.id && r.name.trim().toLowerCase() === key);

  return (
    <>
      <Field label="Role Name" htmlFor="role-name">
        <div className="relative w-[var(--if-input-w)] max-w-full">
          <FieldInput
            id="role-name"
            value={name}
            maxLength={64}
            disabled={role !== undefined && isBuiltIn(role.id)}
            onChange={(e) => setName(e.target.value)}
            className="pr-14"
          />
          <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[12px] text-[var(--if-fg-3)] tabular-nums">
            {name.length} / 64
          </span>
        </div>
      </Field>
      <Field label="Description" htmlFor="role-description">
        <div className="w-[var(--if-input-w)] max-w-full">
          <FieldTextarea
            id="role-description"
            rows={3}
            maxLength={256}
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
          <div className="mt-1 text-right text-[12px] text-[var(--if-fg-3)] tabular-nums">
            {description.length} / 256
          </div>
        </div>
      </Field>
      <div className="mb-5 flex items-center justify-end gap-3">
        <SaveError error={error} />
        <button type="button" className={IF_BTN} onClick={onCancel}>Cancel</button>
        <button
          type="button"
          className={IF_BTN_PRIMARY}
          disabled={saving || !key || taken}
          onClick={() => onSubmit(name.trim(), description)}
        >
          Submit
        </button>
      </div>
    </>
  );
}

export default function RoleSettingsTab() {
  const blob = useSettingsBlob<RolesBlob>("roles", { roles: [] });
  const roles = withBuiltIns(blob.value.roles);
  const [modal, setModal] = useState<{ role?: PermissionRole } | null>(null);
  const close = () => setModal(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [filters, setFilters] = useState<RoleFilters>(NO_FILTERS);
  const refilter = (patch: Partial<RoleFilters>) => setFilters((f) => ({ ...f, ...patch }));
  const shown = filterRoles(roles, filters);
  const editRole = roles.find((r) => r.id === editing);
  const { query: rosterQuery, rows: employees } = useRoster({ includeDisabled: false });
  const { user } = useUser();
  const owners = useOptionalChatter()?.chatter?.owners;
  const ownerName = user ? user.username : owners?.length === 1 ? owners[0].username : undefined;
  const assignments = blob.value.assignments ?? {};

  const usersFor = (r: PermissionRole): string => {
    const names = employees.filter((e) => (assignments[String(e.id)] ?? DEFAULT_ROLE) === r.id).map((e) => e.display_name);
    if (r.id === "owner" && ownerName && !names.includes(ownerName)) names.unshift(ownerName);
    return names.join(", ");
  };

  const pageless = employees.filter((e) => {
    const role = assignedRole(roles, { [String(e.id)]: DEFAULT_ROLE, ...assignments }, e.id);
    // Pages only: a `<page>#<action>` key grants no page of its own.
    return typeof role !== "object" || isOff(role)
      || !Object.entries(role.permissions ?? {}).some(([key, ok]) => ok === true && !key.includes("#"));
  }).length;
  const pagelessWho = pageless === 1 ? "1 active Employee holds" : `${pageless} active Employees hold`;

  const enforced = blob.value.enforce !== false;
  const setEnforce = async (on: boolean) => {
    if (on && pageless > 0) {
      if (!(await ifConfirm(`Turn on ${ENFORCE}? ${pagelessWho} a role granting no page and will be refused every page.`)))
        return;
    }
    blob.commit({ enforce: on });
  };

  const add = (name: string, description: string) => {
    const role: PermissionRole = {
      id: `role-${Date.now().toString(36)}`, name, description, permissions: allPages(false), scope: "self",
    };
    blob.commit({ roles: [...roles, role] }, close);
  };

  const replaceRole = (role: PermissionRole, onSaved: () => void) => {
    blob.commit({ roles: roles.map((r) => (r.id === role.id ? role : r)) }, onSaved);
  };

  const setStatus = async (role: PermissionRole, on: boolean) => {
    const holders = employees.filter((e) => assignments[String(e.id)] === role.id).length;
    if (!on && holders > 0) {
      const who = holders === 1 ? "1 active Employee holds it" : `${holders} active Employees hold it`;
      if (!(await ifConfirm(`Disable the role "${role.name}"? ${who} and will be refused every page.`))) return;
    }
    replaceRole({ ...role, disabled: !on }, () => {});
  };

  const removeRole = async (role: PermissionRole) => {
    if (Object.values(assignments).includes(role.id)) {
      void ifAlert("This role is in use and cannot be deleted. Give its Employees another role first.");
      return;
    }
    if (!(await ifConfirm(`Delete the role "${role.name}"?`, { danger: true }))) return;
    blob.commit({ roles: roles.filter((r) => r.id !== role.id) });
  };

  const operations = (r: PermissionRole) => {
    const locked = isLockedBuiltIn(r.id);
    const builtIn = isBuiltIn(r.id);
    return (
      <div className="flex flex-col items-start gap-1 sm:flex-row sm:items-center sm:gap-3">
        <button
          type="button"
          className={OPERATION}
          disabled={!blob.loaded || locked}
          title={locked ? "Owner and Admin always have full access" : undefined}
          onClick={() => setEditing(r.id)}
        >
          Set permissions
        </button>
        <span aria-hidden className={OP_SEP} />
        <button
          type="button"
          className={OPERATION}
          disabled={!blob.loaded || locked}
          title={locked ? "Owner and Admin cannot be edited" : undefined}
          onClick={() => setModal({ role: r })}
        >
          Edit
        </button>
        <span aria-hidden className={OP_SEP} />
        <button
          type="button"
          className={DELETE}
          disabled={!blob.loaded || builtIn}
          title={builtIn ? "Built-in roles cannot be deleted" : undefined}
          onClick={() => removeRole(r)}
        >
          Delete
        </button>
      </div>
    );
  };

  const roleModal = (
    <Dialog.Root open={modal !== null} onOpenChange={(open) => setModal(open ? {} : null)}>
      <Dialog.Trigger asChild>
        <button type="button" className={cn(IF_BTN_PRIMARY, "inline-flex items-center gap-1")} disabled={!blob.loaded}>
          <Plus aria-hidden className="size-4" />
          Add role
        </button>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className={cn("fixed inset-0 z-50", IF_MODAL_MASK)} />
        <Dialog.Content
          aria-describedby={undefined}
          className={cn("fixed left-1/2 top-1/2 z-[51] -translate-x-1/2 -translate-y-1/2 w-[calc(var(--if-input-w)+48px)] max-w-[calc(100vw-32px)] px-6 pt-[22px] pb-px", IF_MODAL_BOX)}
        >
          <Dialog.Title className="mb-6 text-[16px] font-semibold text-fg">
            {modal?.role ? "Edit role" : "Add role"}
          </Dialog.Title>
          <RoleForm
            role={modal?.role}
            roles={roles}
            saving={blob.save.saving}
            error={blob.save.error ?? null}
            onCancel={close}
            onSubmit={(name, description) => {
              const edited = modal?.role;
              if (edited) replaceRole({ ...edited, name, description }, close);
              else add(name, description);
            }}
          />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );

  if (editRole) {
    return (
      <PermissionEditor
        key={editRole.id}
        role={editRole}
        canSave={!blob.save.saving}
        onBack={() => setEditing(null)}
        onSave={(role) => replaceRole(role, () => setEditing(null))}
      >
        {blob.save.error && (
          <div className="mb-4">
            <SaveError error={blob.save.error} />
          </div>
        )}
      </PermissionEditor>
    );
  }

  return (
    <SettingsPanel
      title="Role Settings"
      actions={roleModal}
    >
      <BlobNotes className="mb-4" note={blob.save.gateNote} q={blob.query} />
      {blob.save.error && modal === null && (
        <div className="mb-4"><SaveError error={blob.save.error} /></div>
      )}
      <div className="mb-4">
        <Card
          box="bordered"
          title={ENFORCE}
          control={
            <Switch
              checked={enforced}
              label={ENFORCE}
              onChange={blob.loaded && !blob.save.saving ? setEnforce : undefined}
            />
          }
        />
        {!enforced && (
          <NotAppliedYet>Saved for your organization; not enforced until {ENFORCE} is on.</NotAppliedYet>
        )}
        {enforced && pageless > 0 && (
          <p role="status" className="mt-2 text-[length:var(--if-fs-sm)] text-[var(--if-danger)]">
            {pagelessWho} a role granting no page and {pageless === 1 ? "is" : "are"} refused every page.
          </p>
        )}
      </div>
      <TableBlock title="Roles">
        <form role="search" aria-label="Role filters" className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2"
          onSubmit={(ev) => { ev.preventDefault(); refilter({ name: filters.name.trim() }); }}>
          <label className={FILTER_LABEL}>
            By role:
            <IfInput aria-label="By role" placeholder="Role name" value={filters.name}
              onChange={(ev) => refilter({ name: ev.target.value })} className="w-[200px]" />
          </label>
          <label className={FILTER_LABEL}>
            By status:
            <IfSelect aria-label="By status" value={filters.status} options={STATUS_OPTIONS}
              onChange={(v) => refilter({ status: v })} className="w-[200px]" />
          </label>
          <span className="ml-auto flex items-center gap-2">
            <IfButton type="button" onClick={() => setFilters(NO_FILTERS)}>Reset</IfButton>
            <IfButton type="submit" variant="primary">Search</IfButton>
          </span>
        </form>
        <SettingsTable aria-label="Roles" columns={COLUMNS}>
          {shown.map((r) => {
            const desc = roleDescription(r);
            const users = usersFor(r);
            return (
              <tr key={r.id} className={TABLE_ROW}>
                <td className={TABLE_CELL}>{r.name}</td>
                <td className={cn(TABLE_CELL, "hidden sm:table-cell max-w-[260px] truncate text-[var(--if-fg-2)]")} title={desc || undefined}>
                  {desc || "-"}
                </td>
                <td className={cn(TABLE_CELL, "hidden md:table-cell max-w-[220px] truncate text-[var(--if-fg-2)]")} title={users || undefined}>
                  {users}
                </td>
                <td className={TABLE_CELL}>
                  <Switch
                    checked={!isOff(r)}
                    label={`${r.name} status`}
                    title={isBuiltIn(r.id) ? "Built-in roles are always on" : undefined}
                    onChange={!isBuiltIn(r.id) && blob.loaded && !blob.save.saving ? (on) => setStatus(r, on) : undefined}
                  />
                </td>
                <td className={cn(TABLE_CELL, "max-sm:h-auto max-sm:py-2")}>{operations(r)}</td>
              </tr>
            );
          })}
        </SettingsTable>
      </TableBlock>
      <LoadError error={rosterQuery.error} />
      <p className="text-[length:var(--if-fs)] text-[var(--if-fg-2)]">
        Assign roles to Employees on{" "}
        <Link href="/employees" className="text-[var(--if-accent)] hover:underline">Employees</Link>.
      </p>
    </SettingsPanel>
  );
}

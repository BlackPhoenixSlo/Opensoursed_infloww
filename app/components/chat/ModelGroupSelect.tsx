"use client";

import { useCallback, useMemo, useReducer, useRef, type Dispatch } from "react";
import { ChevronDown, Pencil, Plus } from "lucide-react";

import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { useModelGroups, type ModelGroupsHandle } from "@/contexts/ModelGroupContext";
import { useAccounts } from "@/hooks/useAccounts";
import { MP } from "@/lib/messagesPro";
import { newOpId } from "@/lib/opId";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";
import { MENU, MENU_ITEM } from "./MenuParts";
import { buildPayload, canSubmit, modelGroupFormReducer, type Action, type ModelGroupForm } from "./modelGroupForm";
import { useFanListMenu } from "./useFanListMenu";

const O = MP.ours.ModelGroupSelect;

export function ModelGroupSelect({ className }: { className: string }) {
  const handle = useModelGroups();
  const trigger = useRef<HTMLButtonElement>(null);
  const restoreFocus = useCallback(() => trigger.current?.focus(), []);
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>(restoreFocus);
  if (!handle) return null;

  return (
    <div ref={ref} className="flex">
      <button
        type="button"
        {...triggerProps}
        ref={trigger}
        disabled={!handle.ready}
        aria-label="Model groups"
        title="Model groups"
        className={cn(O.caret, "grid place-items-center transition-colors disabled:opacity-50", className)}
      >
        <ChevronDown aria-hidden className={O.caretIcon} />
      </button>
      {open && <GroupMenu handle={handle} id={menuProps.id} close={() => {
        setOpen(false);
        restoreFocus();
      }} />}
    </div>
  );
}

function GroupMenu({ handle, id, close }: { handle: ModelGroupsHandle; id: string; close: () => void }) {
  const { groups, active, roster: creators, pick, save, remove } = handle;
  const accounts = useAccounts().data?.accounts;
  const known = useMemo(() => new Set(accounts?.map((a) => a.id)), [accounts]);
  const live = useMemo(() => new Set(creators.map((a) => a.id)), [creators]);
  const [form, dispatch] = useReducer(modelGroupFormReducer, null);

  const choose = (groupId: string | null) => {
    pick(groupId);
    close();
  };
  const submit = () => {
    const group = buildPayload(form, newOpId, live, known);
    if (!group) return;
    save(group, { activate: !form?.id || active?.id === group.id });
    close();
  };

  return (
    <section id={id} aria-label={form ? "Edit model group" : "Model groups"} className={cn(MENU, O.place)}>
      {form ? (
        <GroupForm
          form={form}
          creators={creators}
          visible={live}
          dispatch={dispatch}
          onSave={submit}
          onDelete={() => {
            if (form.id) remove(form.id);
            dispatch({ type: "close" });
          }}
        />
      ) : (
        <>
          <button type="button" aria-pressed={active === null} onClick={() => choose(null)} className={MENU_ITEM}>
            <Tick on={active === null} />
            <span>All Models</span>
          </button>
          {groups.map((g) => (
            <div key={g.id} className="flex items-center">
              <button
                type="button"
                aria-pressed={active?.id === g.id}
                onClick={() => choose(g.id)}
                className={cn(MENU_ITEM, "min-w-0 flex-1")}
              >
                <Tick on={active?.id === g.id} />
                <span className="min-w-0 truncate">{g.name}</span>
                <span className={cn(MP.menu.meta, "ml-auto flex-none text-fg-dim")}>
                  {g.accountIds.filter((id) => live.has(id)).length}
                </span>
              </button>
              <button
                type="button"
                aria-label={`Edit group ${g.name}`}
                title="Edit group"
                onClick={() => dispatch({ type: "edit", group: g })}
                className={cn(O.edit, "grid flex-none place-items-center text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
              >
                <Pencil aria-hidden className={O.editIcon} />
              </button>
            </div>
          ))}
          <div role="separator" className={cn(MP.menu.divider, "bg-border")} />
          <button type="button" onClick={() => dispatch({ type: "new" })} className={MENU_ITEM}>
            <Plus aria-hidden className={O.editIcon} />
            <span>New group…</span>
          </button>
        </>
      )}
    </section>
  );
}

function Tick({ on }: { on: boolean }) {
  return <span aria-hidden className="w-4 text-center">{on ? "✓" : ""}</span>;
}

function GroupForm({ form, creators, visible, dispatch, onSave, onDelete }: {
  form: NonNullable<ModelGroupForm>;
  creators: AccountMeta[];
  visible: ReadonlySet<string>;
  dispatch: Dispatch<Action>;
  onSave: () => void;
  onDelete: () => void;
}) {
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onSave();
      }}
      className={cn(O.form, "flex flex-col")}
    >
      <div className={cn(O.actions, "sticky z-10 flex items-center bg-panel border-border")}>
        <span className={cn(MP.menu.head, "mr-auto uppercase text-fg-dim")}>{form.id ? "Edit group" : "New group"}</span>
        {form.id && (
          <button type="button" onClick={onDelete} className={cn(O.action, "text-err hover:bg-bg-elev-1")}>Delete</button>
        )}
        <button
          type="button"
          onClick={() => dispatch({ type: "close" })}
          className={cn(O.action, "text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
        >
          Cancel
        </button>
        <button
          type="submit"
          disabled={!canSubmit(form, visible)}
          className={cn(O.action, "bg-accent text-white disabled:opacity-50 disabled:cursor-not-allowed")}
        >
          Save
        </button>
      </div>
      <input
        autoFocus
        aria-label="Group name"
        maxLength={20}
        placeholder="Group name"
        value={form.name}
        onChange={(e) => dispatch({ type: "rename", name: e.target.value })}
        className={cn(O.name, "bg-bg text-fg border-border")}
      />
      <div className={cn(O.listHead, "flex items-center text-fg-dim")}>
        <span className="mr-auto uppercase">Creators</span>
        <button
          type="button"
          onClick={() => dispatch({ type: "selectAll", accountIds: [...visible] })}
          className="hover:text-fg"
        >
          Select all
        </button>
        <button type="button" onClick={() => dispatch({ type: "deselectAll", accountIds: [...visible] })} className="hover:text-fg">
          Deselect all
        </button>
      </div>
      <div role="group" aria-label="Creators in this group">
        {creators.map((a) => (
          <label key={a.id} className={cn(MENU_ITEM, "cursor-pointer")}>
            <input
              type="checkbox"
              checked={form.accountIds.includes(a.id)}
              onChange={() => dispatch({ type: "toggle", accountId: a.id })}
            />
            <span aria-hidden className={cn(MP.menu.avatar, "overflow-hidden flex-none")}>
              <AccountAvatarPicture account={a} letters={2} initialClassName="" />
            </span>
            <span className="min-w-0 truncate">{a.nickname || a.id}</span>
          </label>
        ))}
      </div>
    </form>
  );
}

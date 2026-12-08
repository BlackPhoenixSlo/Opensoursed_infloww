"use client";

import { useMemo, useReducer, type Dispatch } from "react";
import { ChevronDown, Pencil, Plus } from "lucide-react";

import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { useModelGroups } from "@/contexts/ModelGroupContext";
import { useUngroupedPlatformAccounts } from "@/hooks/useAccounts";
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
  const creators = useUngroupedPlatformAccounts();
  const live = useMemo(() => new Set(creators.map((a) => a.id)), [creators]);
  const { open, setOpen, ref, triggerProps, menuProps } = useFanListMenu<HTMLDivElement>();
  const [form, dispatch] = useReducer(modelGroupFormReducer, null);
  if (!handle) return null;
  const { groups, active, ready, pick, save, remove } = handle;

  const done = () => {
    setOpen(false);
    dispatch({ type: "close" });
  };
  const choose = (id: string | null) => {
    done();
    pick(id);
  };
  const submit = () => {
    const group = buildPayload(form, newOpId);
    if (!group) return;
    save(group);
    if (!form?.id || active?.id === group.id) pick(group.id);
    done();
  };

  return (
    <div ref={ref} className="flex">
      <button
        type="button"
        {...triggerProps}
        onClick={() => {
          dispatch({ type: "close" });
          triggerProps.onClick();
        }}
        disabled={!ready}
        aria-label="Model groups"
        aria-haspopup="true"
        title="Model groups"
        className={cn(O.caret, "grid place-items-center transition-colors disabled:opacity-50", className)}
      >
        <ChevronDown aria-hidden className={O.caretIcon} />
      </button>
      {open && (
        <section {...menuProps} aria-label={form ? "Edit model group" : "Model groups"} className={cn(MENU, O.place)}>
          {form ? (
            <GroupForm
              form={form}
              creators={creators}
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
      )}
    </div>
  );
}

function Tick({ on }: { on: boolean }) {
  return <span aria-hidden className="w-4 text-center">{on ? "✓" : ""}</span>;
}

function GroupForm({ form, creators, dispatch, onSave, onDelete }: {
  form: NonNullable<ModelGroupForm>;
  creators: AccountMeta[];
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
      <div className={cn(MP.menu.head, "uppercase text-fg-dim")}>{form.id ? "Edit group" : "New group"}</div>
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
          onClick={() => dispatch({ type: "selectAll", accountIds: creators.map((a) => a.id) })}
          className="hover:text-fg"
        >
          Select all
        </button>
        <button type="button" onClick={() => dispatch({ type: "deselectAll" })} className="hover:text-fg">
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
      <div className={cn(O.actions, "flex items-center border-border")}>
        {form.id && (
          <button type="button" onClick={onDelete} className={cn(O.action, "text-err hover:bg-bg-elev-1")}>Delete</button>
        )}
        <button
          type="button"
          onClick={() => dispatch({ type: "close" })}
          className={cn(O.action, "ml-auto text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
        >
          Cancel
        </button>
        <button
          type="submit"
          disabled={!canSubmit(form)}
          className={cn(O.action, "bg-accent text-white disabled:opacity-50 disabled:cursor-not-allowed")}
        >
          Save
        </button>
      </div>
    </form>
  );
}

"use client";


import { useEffect, useReducer, useRef } from "react";

import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { dirty, initPersonaDraft, MODEL_NOTES_MAX, personaDraftReducer } from "@/components/automations/personaDraft";
import { useAccountConfig, useAccountConfigBusy, useSaveModelNotes, type AccountConfigResp } from "@/hooks/useAccountConfig";
import { MP } from "@/lib/messagesPro";
import { cn } from "@/lib/utils";

const O = MP.ours.FanDrawer;

export function CreatorAvatar({ accountId, nickname }: { accountId: string; nickname: string }) {
  return (
    <span className={cn(O.creatorAvatar, "shrink-0")}>
      <AccountAvatarPicture account={{ id: accountId, nickname, color: "" }} letters={1} initialClassName={O.creatorInitial} />
    </span>
  );
}

export function CreatorNotes({ accountId }: { accountId: string }) {
  const cfgQ = useAccountConfig(accountId);
  return (
    <section aria-label="Creator notes" className="flex flex-col gap-2">
      {cfgQ.data?.config ? <CreatorNotesForm key={accountId} accountId={accountId} resp={cfgQ.data} />
        : cfgQ.isLoading ? <div className="text-xs text-fg-dim">Loading creator notes…</div>
        : <div className="text-err text-xs">{cfgQ.error?.message || "Could not load creator notes."}</div>}
    </section>
  );
}

function CreatorNotesForm({ accountId, resp }: { accountId: string; resp: AccountConfigResp }) {
  const saveM = useSaveModelNotes(accountId);
  const busy = useAccountConfigBusy(accountId);
  const serverText = resp.config.model_notes || resp.model_notes_template || "";
  const [draft, dispatch] = useReducer(personaDraftReducer, serverText, initPersonaDraft);
  const unsaved = dirty(draft) || saveM.isError;
  const { mutate } = saveM;
  const pending = useRef<string | null>(null);
  useEffect(() => { pending.current = unsaved ? draft.text : null; }, [unsaved, draft.text]);
  useEffect(() => () => { if (pending.current != null) mutate(pending.current); }, [mutate]);
  useEffect(() => {
    if (!unsaved && !busy) dispatch({ type: "serverText", text: serverText });
  }, [serverText, unsaved, busy]);
  return (
    <>
      <textarea
        aria-label="Creator notes"
        title="The creator's Model info: the AI reads it in every reply. Same text as Automations → Model info."
        value={draft.text}
        maxLength={MODEL_NOTES_MAX}
        onChange={(e) => dispatch({ type: "edit", text: e.target.value })}
        onBlur={() => {
          if (!unsaved) return;
          dispatch({ type: "saved", text: draft.text });
          mutate(draft.text);
        }}
        className={cn(MP.insights.note, O.creatorNotes, "block w-full bg-bg border-border focus:outline-none focus:border-accent resize-y")}
      />
      {saveM.error && <div className="text-err text-xs">{saveM.error.message || "save failed"}</div>}
    </>
  );
}

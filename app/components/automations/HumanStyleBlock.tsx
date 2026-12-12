"use client";


import { useState } from "react";

import { FormBlock, SwitchRow } from "@/components/automations/automationPage";
import { Sparkles } from "lucide-react";

import { IfModal } from "@/components/ui/ifModal";
import { LEARN, saveVerdict, type SaveVerdict } from "@/components/ui/infloww";
import { dropSaved, styleBoxes, type StyleEngine } from "@/components/automations/humanStyle";
import type { Saved } from "@/components/automations/sentDraft";
import { useSaveStyleConfig, useStyleConfig, type StyleConfig } from "@/hooks/useStyleConfig";

function HumanStyleSwitches({ engine, accountId }: { engine: StyleEngine; accountId: string }) {
  const q = useStyleConfig(accountId);
  const m = useSaveStyleConfig(accountId);
  const [edits, setEdits] = useState<StyleConfig>({});
  const v: StyleConfig = { ...q.data?.defaults, ...q.data?.config, ...edits };
  const set = (k: keyof StyleConfig, on: boolean) => {
    const sent = { [k]: on } as StyleConfig;
    setEdits((prev) => ({ ...prev, ...sent }));
    const settle = () => setEdits((prev) => dropSaved(prev, sent));
    m.mutateAsync(sent).then(settle, settle);
  };
  if (!q.data) return q.error ? <p className="text-[12px] text-err">{q.error.message}</p> : null;
  return (
    <div className="space-y-4">
      {styleBoxes(engine).map(({ key, label, hint, parent }) => (
        <SwitchRow key={key} label={label} hint={hint} checked={!!v[key]}
          disabled={!!parent && !v[parent]} onChange={(on) => set(key, on)} />
      ))}
      {m.error && <p className="text-[12px] text-err">{m.error.message}</p>}
    </div>
  );
}

export function HumanStyleBlock(props: { engine: StyleEngine; accountId: string }) {
  return <FormBlock title="Human style"><HumanStyleSwitches {...props} /></FormBlock>;
}

export function HumanStyleButton(props: { engine: StyleEngine; accountId: string }) {
  const loaded = !!useStyleConfig(props.accountId).data;
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className={LEARN} onClick={() => setOpen(true)} disabled={!loaded}>
        <Sparkles className="h-4 w-4" aria-hidden /><span className="max-sm:sr-only">Human style</span>
      </button>
      {open && (
        <IfModal title="Human style" onClose={() => setOpen(false)} maskClosable>
          <HumanStyleSwitches {...props} />
        </IfModal>
      )}
    </>
  );
}

interface PageMutation { isPending: boolean; isSuccess: boolean; isError: boolean; error: Error | null; reset: () => void }

export function usePageSave<E extends { type: string }>(
  m: PageMutation,
  pageUnsaved: boolean,
  dispatch: (a: E | Saved) => void,
): SaveVerdict & { edit: (a: E) => void; save: (run: () => void) => void } {
  return {
    edit: (a: E) => { if (m.isError) m.reset(); dispatch(a); },
    save: (run: () => void) => { dispatch({ type: "saved" }); run(); },
    ...saveVerdict({ isPending: m.isPending, isSuccess: m.isSuccess, error: m.error }, !pageUnsaved),
    dirty: pageUnsaved,
  };
}

"use client";


import { useReducer } from "react";

import { IfHelp, IfLabel, IfLearn, IfTextArea } from "@/components/ui/infloww";
import { useAccountPlatform } from "@/hooks/useCan";
import {
  usePurchaseFollowupConfig, useSavePurchaseFollowupConfig, type PurchaseFollowupConfig,
} from "@/hooks/usePurchaseFollowupConfig";

import { useOwnerRefusal } from "@/hooks/useOwnerRefusal";
import { ConfigEditorSave } from "./ConfigEditorSave";
import { NativeAutomationNotice } from "./LifecycleMessageEditor";
import { MessageCollections, ScriptsButton } from "./MessageCollectionsCard";
import {
  buildPayload, initPurchase, purchaseIssues, purchaseReducer, type PurchaseAction,
} from "./purchaseFollowupForm";
import { SmartMessageFields, TriggerMediaPrice } from "./SmartMessageFields";

export const PURCHASE_TEMPLATE = "Thanks for your purchase, {name}! You're in for a treat!";

export default function PurchaseFollowupEditor({ accountId, onTouched }: {
  accountId: string | null;
  onTouched: () => void;
}) {
  const q = usePurchaseFollowupConfig(accountId);
  if (!accountId) return <p className="text-[14px] text-fg-dim">Pick a Creator first.</p>;
  if (q.isError) return <p className="text-[14px] text-err">Couldn&apos;t load this Creator&apos;s purchase message.</p>;
  if (!q.data) return <p className="text-[14px] text-fg-dim">Loading…</p>;
  return <Form accountId={accountId} initial={q.data.config} onTouched={onTouched} />;
}

function Form({ accountId, initial, onTouched }: {
  accountId: string; initial: PurchaseFollowupConfig; onTouched: () => void;
}) {
  const platform = useAccountPlatform(accountId);
  const save = useSavePurchaseFollowupConfig(accountId);
  const ownerRefusal = useOwnerRefusal();
  const [draft, rawDispatch] = useReducer(purchaseReducer, undefined, () => initPurchase(initial, PURCHASE_TEMPLATE));
  const dispatch = (a: PurchaseAction) => { onTouched(); rawDispatch(a); };
  const { text, extras } = draft;
  const { problem, missingText } = purchaseIssues({ ...draft, enabled: true });

  return (
    <div className="space-y-4 text-[14px]">
      <div className="flex items-center justify-between gap-4">
        <h3 className="text-[14px] font-medium text-fg">Message on purchase</h3>
        <IfLearn tip={<>
          Sends this message to a fan who unlocks a PPV after you turn this on, once the delay below has passed:
          once ever, or every time but at most once in 2 hours however many he unlocks. A purchase still unanswered
          a day after its delay ran out is dropped. Skip-listed, paused and blacklisted fans are left out. Only
          the owner can turn it on.
        </>} />
      </div>
      <NativeAutomationNotice platform={platform} trigger="purchase_followup" />
      {ownerRefusal && <p className="text-warn">{ownerRefusal}</p>}
      <MessageCollections count={1} selected={0} onSelect={() => {}}
        shared={<TriggerMediaPrice accountId={accountId} id="pf" draft={extras}
          onChange={(patch) => dispatch({ type: "patchExtras", patch })} />}>
        <div>
          <IfLabel htmlFor="pf-text">Message</IfLabel>
          <IfTextArea
            id="pf-text"
            value={text}
            maxLength={1000}
            rows={4}
            onChange={(e) => dispatch({ type: "setText", text: e.target.value })}
          />
          <IfHelp>Use {"{name}"} for the fan&apos;s name.</IfHelp>
          <ScriptsButton accountId={accountId} extras={extras}
            onExtras={(patch) => dispatch({ type: "patchExtras", patch })}
            target={{ id: "pf-text", text, set: (t) => dispatch({ type: "setText", text: t }) }} />
        </div>
      </MessageCollections>
      <SmartMessageFields
        accountId={accountId}
        id="pf"
        draft={extras}
        onChange={(patch) => dispatch({ type: "patchExtras", patch })}
        delay
        frequency
      />
      {problem && <p className="text-warn">{problem}</p>}
      {missingText && <p className="text-warn">Write a message to turn this on.</p>}
      <ConfigEditorSave draft={draft} build={buildPayload} write={save.mutateAsync}
        setEnabled={(on) => rawDispatch({ type: "setEnabled", on })} pending={save.isPending} error={save.error}
        refusal={ownerRefusal} />
    </div>
  );
}

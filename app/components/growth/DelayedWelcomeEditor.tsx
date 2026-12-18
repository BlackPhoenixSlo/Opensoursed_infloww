"use client";


import { useReducer } from "react";

import { ImportCaptionsButton } from "@/components/compose/ImportCaptionsButton";
import { IfHelp, IfInput, IfLabel, IfLearn, IfSwitch, IfTextArea } from "@/components/ui/infloww";
import { EditorSave, EditorSlot } from "@/components/ui/ifModal";
import { useAutomationRules, useSaveRule, type AutomationRule } from "@/hooks/useAutomations";
import { useAccountPlatform } from "@/hooks/useCan";
import { PLATFORM_NAME, useFallbackPlatform } from "@/lib/platform";

import {
  WELCOME_STOP_NOTE, afterOfDisabled, buildSave, initWelcomeState, mergeTarget, stopOnReplyOf, welcomeIssues,
  welcomePlatformCopy, welcomeRules, welcomeReducer, type WelcomeEdit, type WelcomePatch,
} from "./delayedWelcomeForm";
import { MAX_VARIANTS, TEXT_MAX } from "./lifecycleForm";
import { FollowUpsField } from "./LifecycleMessageEditor";
import { MessageCollections, ScriptsButton } from "./MessageCollectionsCard";
import { MEDIA_PRICE_NOTE, SHARED_FOLLOW_UPS_NOTE } from "./messageCollections";
import { SmartMessageFields, TriggerMediaPrice } from "./SmartMessageFields";

export function DelayedWelcomeEditor({ accountId, onTouched }: {
  accountId: string | null;
  onTouched: () => void;
}) {
  const rulesQ = useAutomationRules(accountId);
  const live = (rulesQ.data ?? []).find((r) => r.kind === "send_welcome" && r.account_id === accountId) ?? null;
  if (rulesQ.isLoading) return <p className="text-[14px] text-fg-dim">Loading…</p>;
  return <Form accountId={accountId} live={live} onTouched={onTouched} />;
}

function Form({ accountId, live, onTouched }: {
  accountId: string | null;
  live: AutomationRule | null;
  onTouched: () => void;
}) {
  const save = useSaveRule(accountId);
  const fallback = useFallbackPlatform();
  const platform = useAccountPlatform(accountId) ?? fallback;
  const name = PLATFORM_NAME[platform];
  const rules = welcomeRules(platform);
  const { refusal, afterLabel } = welcomePlatformCopy(platform);
  const [state, rawDispatch] = useReducer(welcomeReducer, live, initWelcomeState);
  if (live !== state.live && !save.isPending) rawDispatch({ type: "live", rule: live });
  // A save PATCHes the payload merged: a PATCH replaces it whole, so the rule's other knobs would be lost.
  const rule = mergeTarget(state);
  const { draft } = state;
  const dispatch = (a: WelcomeEdit) => {
    onTouched();
    rawDispatch(a);
    if (!save.isPending) save.reset();
  };
  const edit = (patch: WelcomePatch) => dispatch({ type: "patch", patch });
  const { enabled, minutes, afterOf, extras } = draft;
  const { problem, invalid, refused } = welcomeIssues(draft, rules);

  function send(req: Parameters<typeof save.mutateAsync>[0] | null, marks = true) {
    if (!req) return Promise.resolve(false);
    if (marks) rawDispatch({ type: "saved" });
    return save.mutateAsync(req).then(
      (r) => { rawDispatch({ type: "landed", rule: r }); return true; },
      () => { if (marks) rawDispatch({ type: "failed" }); return false; },
    );
  }
  const submit = (publish = false) => send(accountId ? buildSave(draft, rule, accountId, rules, { publish }) : null);

  return (
    <div className="space-y-4 text-[14px]">
      <div className="flex items-center justify-between gap-4">
        <p className="text-fg-dim">
          Sends every new subscriber one welcome.
          {!rule && " This Creator has none yet: Save creates it."}
        </p>
        <IfLearn tip={<>
          Write the welcome below; use {"{name}"} for the fan&apos;s name. Left empty, it sends the welcome set up in
          Brain. The media, price and Auto-unsend go out with your message; the welcome set up in Brain keeps its own
          image. The delay counts from the subscribe, checked as often as set here.
        </>} />
      </div>
      <EditorSlot name="action">
        <div className="space-y-2 text-[14px] text-fg">
          <label className="flex items-center gap-2">
            <span>Check every (minutes)</span>
            <IfInput
              type="number"
              min={1}
              value={String(minutes)}
              onChange={(e) => edit({ minutes: Math.max(1, Number(e.target.value) || 1) })}
              className="w-20"
            />
          </label>
          <IfHelp className="mt-0">A new fan is welcomed within this many minutes.</IfHelp>
        </div>
      </EditorSlot>
      <MessageCollections
        count={draft.variants.length}
        selected={draft.selected}
        onSelect={(i) => rawDispatch({ type: "selectVariant", i })}
        onAdd={() => dispatch({ type: "addVariant" })}
        onDelete={(i) => dispatch({ type: "removeVariant", i })}
        shared={accountId ? (
          <>
            <TriggerMediaPrice accountId={accountId} id="dw" draft={extras} note={MEDIA_PRICE_NOTE}
              onChange={(patch) => dispatch({ type: "patchExtras", patch })} />
            <section aria-labelledby="dw-fu-title" className="space-y-2">
              <div>
                <h4 id="dw-fu-title" className="font-medium">Follow-up messages</h4>
                <IfHelp className="mt-0">{SHARED_FOLLOW_UPS_NOTE}</IfHelp>
              </div>
              <FollowUpsField id="dw-fu" steps={draft.followUps} onChange={(followUps) => edit({ followUps })} />
            </section>
          </>
        ) : null}
      >
        <div>
          <IfLabel htmlFor={`dw-message-${draft.selected}`}>Message</IfLabel>
          <IfTextArea
            key={draft.ids[draft.selected]}
            id={`dw-message-${draft.selected}`}
            value={draft.variants[draft.selected]}
            placeholder="Enter your message..."
            maxLength={TEXT_MAX}
            rows={3}
            onChange={(e) => dispatch({ type: "setVariant", id: draft.ids[draft.selected], text: e.target.value })}
          />
          <div className="flex flex-wrap items-center gap-2">
            <ImportCaptionsButton current={draft.variants} max={MAX_VARIANTS}
              onImport={(items) => dispatch({ type: "importVariants", items })} />
            {accountId && (
              <ScriptsButton accountId={accountId} extras={extras}
                onExtras={(patch) => dispatch({ type: "patchExtras", patch })}
                target={{ id: `dw-message-${draft.selected}`, text: draft.variants[draft.selected],
                  set: (text) => dispatch({ type: "setVariant", id: draft.ids[draft.selected], text }) }} />
            )}
          </div>
        </div>
      </MessageCollections>

      {accountId && (
        <SmartMessageFields
          accountId={accountId}
          id="dw"
          draft={extras}
          onChange={(patch) => dispatch({ type: "patchExtras", patch })}
          delay
          stop={{ on: stopOnReplyOf(draft, rule), set: (stopOnReply) => edit({ stopOnReply }), note: WELCOME_STOP_NOTE }}
        />
      )}
      {problem && <p className="text-warn">{problem}</p>}

      <div>
        <IfSwitch label={afterLabel}
          checked={afterOf} disabled={afterOfDisabled(draft, rules)} onChange={(on) => edit({ afterOf: on })} />
        {rules.refusal !== null && <p className="text-warn">{refusal}</p>}
        {afterOf && rules.refusal === null && (
          <IfHelp>
            Checked once per run on {name}; while it is off or empty, the welcome above goes out as usual.
            {!draft.followUps.some((f) => f.text.trim()) && ` With no follow-up, a fan ${name} welcomes gets nothing from us.`}
          </IfHelp>
        )}
      </div>

      <EditorSave save={() => submit()} canSave={!!accountId && !problem && !invalid && !refused} pending={save.isPending}
        error={save.error ? save.error.message || "Save failed" : null} on={enabled}
        publish={() => submit(true)} canPublish={!!accountId && !!buildSave(draft, rule, accountId, rules, { publish: true })}
        refusal={refused ? refusal : null} turnOff={() => send(rule && { id: rule.id, patch: { is_enabled: false } }, false)} />
    </div>
  );
}

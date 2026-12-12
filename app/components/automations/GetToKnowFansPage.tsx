"use client";


import { useMemo, useReducer, useState } from "react";
import { flushSync } from "react-dom";

import { AiKeyNotice } from "@/components/AiKeyNotice";
import { AiRulesDiagram } from "@/components/automations/AiRulesPage";
import type { Rules } from "@/components/automations/aiRulesView";
import {
  FormBlock, NoCreator, useAutomationCreator,
} from "@/components/automations/automationPage";
import { HeaderSwitch } from "@/components/automations/HeaderSwitch";
import { HumanStyleBlock, usePageSave } from "@/components/automations/HumanStyleBlock";
import { FormSkeleton, ModelInfoBlock } from "@/components/automations/ModelInfoBlock";
import { unsaved } from "@/components/automations/sentDraft";
import { ClosingResults, OfferRows } from "@/components/automations/WelcomeOffers";
import { automationWelcome } from "@/components/automations/welcomeTestChat";
import { WelcomeTestChat } from "@/components/automations/WelcomeTestChatWindow";
import {
  BotOpenerBlock, ClosingSellBlock, EarlyCloseBlock, focusKnob, GifEmojiBlock, HaggleBlock, ImportantSettings,
  MoreSettings, PaceBlock, QuestionsBlock, RatePicBlock, RatedBotLinesBlock, ReplyBlock, StyleBlocks,
} from "@/components/automations/WelcomeTuningForm";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { isChatterOnly } from "@/lib/session";
import type { CreatorPick } from "@/components/shell/CreatorRail";
import { PageFrame } from "@/components/shell/PageFrame";
import { IfModal } from "@/components/ui/ifModal";
import { IfButton, IfInput, IfLearn, IfTextArea, SaveRow } from "@/components/ui/infloww";
import {
  useAutomationKinds, useAutomationRules, useSaveRule, useSwitchKind, type AutomationKind, type AutomationRule,
} from "@/hooks/useAutomations";
import { relay } from "@/lib/relay";

import { gtkfReducer, initState, invalidReason, limitsOf, ruleSave } from "./getToKnowFansForm";
import { buildTuning, defaultDraft, firstTuningError, knobFieldId, sameTuning, type TuningAction } from "./welcomeTuning";

const TITLE = "Welcome chat";
const KIND = "welcome_chatter_for_info";
const NUMBER = "w-20";
const BLURB = "Chats with fans to learn about them and build their profile, then can send one closing PPV.";

const learn = (tip: string) => (
  <IfLearn tip={tip}><span className="max-sm:sr-only">Learn</span></IfLearn>
);

export default function GetToKnowFansPage() {
  const { accountId, creators, loading } = useAutomationCreator();
  if (!accountId) {
    return <PageFrame title={TITLE} creators={creators} actions={learn(BLURB)}><NoCreator loading={loading} /></PageFrame>;
  }
  return <GetToKnowFans key={accountId} accountId={accountId} creators={creators} />;
}

function GetToKnowFans({ accountId, creators }: { accountId: string; creators: CreatorPick }) {
  const kindsQ = useAutomationKinds();
  const rulesQ = useAutomationRules(accountId);
  const switchM = useSwitchKind(accountId);

  const rules = (rulesQ.data ?? []).filter((r) => r.kind === KIND);
  const rule = rules.find((r) => r.is_enabled) ?? rules[0] ?? null;
  const on = rules.some((r) => r.is_enabled);
  const meta = kindsQ.data?.find((k) => k.kind === KIND);
  const chatterOnly = isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);

  const actions = (
    <>
      {learn(meta?.summary || BLURB)}
      <HeaderSwitch label={TITLE} checked={on} disabled={!rulesQ.isSuccess} loading={switchM.isPending}
        onChange={(enable) => switchM.mutate({ kind: KIND, enable })} />
    </>
  );

  return (
    <PageFrame title={TITLE} creators={creators} actions={actions}>
      <div className="max-w-[720px] space-y-8">
        <AiKeyNotice accountId={accountId} kinds={[KIND]} />

        {rulesQ.isSuccess && (
          <p className="text-[14px] text-fg-dim">
            {on ? "On: it is chatting with fans now." : "Off: nothing is sent. The settings below are kept."}
          </p>
        )}
        {switchM.isError && <p className="text-[12px] text-err">{switchM.error.message}</p>}
        {rulesQ.isLoading || kindsQ.isLoading ? (
          <FormSkeleton />
        ) : rulesQ.isError ? (
          <p className="text-[14px] text-muted">
            {(rulesQ.error as Error)?.message || "Could not load this automation."} Model info below still applies.
          </p>
        ) : !meta ? (
          <p className="text-[14px] text-err">
            {(kindsQ.error as Error)?.message || "Could not load this automation's settings."}
          </p>
        ) : null}

        {/* Not keyed by rule: the switch creating or parking the rule must never re-seed typed settings. */}
        {rulesQ.data !== undefined && meta && (
          <RuleSettings accountId={accountId} rule={rule} meta={meta} welcomeFrom={automationWelcome(rulesQ.data)}
            chatterOnly={chatterOnly} />
        )}

        <ModelInfoBlock accountId={accountId} draftFromImages={!chatterOnly} />
      </div>
    </PageFrame>
  );
}

function RuleSettings({ accountId, rule, meta, welcomeFrom, chatterOnly }: {
  accountId: string; rule: AutomationRule | null; meta: AutomationKind; welcomeFrom: string | null; chatterOnly: boolean;
}) {
  const saveM = useSaveRule(accountId);
  const [initial] = useState(() => initState(rule ? rule.payload ?? {} : undefined, meta));
  const [state, dispatch] = useReducer(gtkfReducer, initial);
  const [saves, setSaves] = useState(0);
  const [moreOpen, setMoreOpen] = useState(false);
  const [graphOpen, setGraphOpen] = useState(false);
  const { cutoff, media, caption, price, offers, allFolders, prices, photos, videos } = state.draft;
  const lim = limitsOf(meta);
  const { cutMin, cutMax } = lim;
  const tuningMeta = useMemo(() => limitsOf(meta).tuning, [meta]);
  const defaults = useMemo(() => tuningMeta && defaultDraft(tuningMeta), [tuningMeta]);

  const verdict = usePageSave(saveM, unsaved(state), dispatch);
  const invalid = invalidReason(state.draft, lim);
  const draftTuning = state.draft.tuning;
  const baseTuning = state.sent?.tuning;
  const tuningProps = draftTuning && defaults && tuningMeta
    ? { d: draftTuning, defaults, meta: tuningMeta, edit: (a: TuningAction) => verdict.edit({ type: "tuning", a }) }
    : null;
  const testTuning = tuningProps && firstTuningError(tuningProps.d, tuningProps.meta) === null
    ? buildTuning(tuningProps.d, tuningProps.meta) : null;
  const tuningUnsaved = !!tuningProps && !!baseTuning && !sameTuning(tuningProps.d, baseTuning, tuningProps.meta);
  const welcome = welcomeFrom ?? (tuningProps?.d.welcome_line.trim() || defaults?.welcome_line || "");
  const loadRules = () => relay.get<Rules>(`/admin/welcome-chatter/rules?account_id=${encodeURIComponent(accountId)}`,
    { accountId, priority: "background" });

  const save = () =>
    verdict.save(() => saveM.mutate(ruleSave(state.draft, rule ?? saveM.data ?? null, meta, accountId),
      { onSuccess: () => setSaves((n) => n + 1) }));

  return (
    <>
      <FormBlock title="When the chat ends">
        <label className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
          <span>Stop after</span>
          <IfInput
            id={knobFieldId("max_fan_messages")}
            type="number"
            aria-label="Message cutoff"
            className={NUMBER}
            min={cutMin}
            max={cutMax}
            value={cutoff}
            onChange={(e) => verdict.edit({ type: "field", k: "cutoff", v: e.target.value })}
          />
          <span className="text-[12px] text-muted">fan messages if his info is still not gathered</span>
        </label>

        <div id={knobFieldId("closing_ppv")} className="space-y-2">
          <div className="text-[14px] text-fg">Closing PPV caption</div>
          <IfTextArea
            aria-label="Closing PPV caption"
            rows={3}
            value={caption}
            onChange={(e) => verdict.edit({ type: "field", k: "caption", v: e.target.value })}
          />
          {media.length > 0 && (
            <p data-testid="legacy-set" className="flex flex-wrap items-center gap-2 text-[12px] text-muted">
              <span>{`old hand-picked set (${media.length}) = last fallback`}</span>{" "}
              <span aria-hidden>·</span>{" "}
              <IfButton aria-label="Remove old hand-picked set"
                onClick={() => verdict.edit({ type: "field", k: "media", v: [] })}>Remove</IfButton>
            </p>
          )}
        </div>
        <OfferRows accountId={accountId} offers={offers} allFolders={allFolders} price={price} prices={prices}
          photos={photos} videos={videos} limits={lim} edit={verdict.edit} chatterOnly={chatterOnly} />
      </FormBlock>

      {tuningProps && <ImportantSettings {...tuningProps} fromAutomation={welcomeFrom} />}
      <HumanStyleBlock engine={KIND} accountId={accountId} />
      {tuningProps && (
        <>
          <MoreSettings open={moreOpen} setOpen={setMoreOpen}>
            <QuestionsBlock {...tuningProps} />
            <StyleBlocks {...tuningProps} />
            <ReplyBlock {...tuningProps} />
            <GifEmojiBlock {...tuningProps} />
            <PaceBlock {...tuningProps} />
            <RatePicBlock {...tuningProps} />
            <EarlyCloseBlock {...tuningProps} />
            <HaggleBlock {...tuningProps} />
            <ClosingSellBlock {...tuningProps} />
            <BotOpenerBlock {...tuningProps} />
            <RatedBotLinesBlock {...tuningProps} />
          </MoreSettings>
        </>
      )}

      <SaveRow save={verdict} onSave={save} disabled={!!invalid} warn={invalid} />

      <ClosingResults accountId={accountId} />

      <div>
        <IfButton onClick={() => setGraphOpen(true)}>How the chat works</IfButton>
      </div>
      {graphOpen && (
        <IfModal title="How the chat works" width={1100} onClose={() => setGraphOpen(false)} maskClosable>
          <p className="mb-3 text-[12px] text-muted">
            How one turn runs, with the saved settings. Click a card for its prompts; an edit chip jumps to its setting.
          </p>
          <AiRulesDiagram load={loadRules} loadKey={`${accountId}:${saves}`}
            onFlag={(key) => { flushSync(() => setGraphOpen(false)); focusKnob(key, () => setMoreOpen(true)); }}
            boxClassName="h-[70dvh] min-h-[360px]" />
        </IfModal>
      )}

      {!chatterOnly && (
        <FormBlock title="Test chat">
          <WelcomeTestChat accountId={accountId} media={media}
            tuning={testTuning} unsaved={tuningUnsaved} welcome={welcome} />
        </FormBlock>
      )}
    </>
  );
}

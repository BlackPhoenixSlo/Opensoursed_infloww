"use client";


import { useMemo, useReducer, useState } from "react";

import { AiKeyNotice } from "@/components/AiKeyNotice";
import { AiRulesDiagram } from "@/components/automations/AiRulesPage";
import type { Rules } from "@/components/automations/aiRulesView";
import { VaultPicker } from "@/components/chat/VaultPicker";
import { MediaTray } from "@/components/compose/MediaTray";
import {
  FormBlock, NoCreator, useAutomationCreator,
} from "@/components/automations/automationPage";
import { HeaderSwitch } from "@/components/automations/HeaderSwitch";
import { HumanStyleBlock, useHumanStyle, usePageSave } from "@/components/automations/HumanStyleBlock";
import { FormSkeleton, ModelInfoBlock } from "@/components/automations/ModelInfoBlock";
import { unsaved } from "@/components/automations/sentDraft";
import { ClosingResults, OfferRows } from "@/components/automations/WelcomeOffers";
import { automationWelcome } from "@/components/automations/welcomeTestChat";
import { WelcomeTestChat } from "@/components/automations/WelcomeTestChatWindow";
import {
  BotOpenerBlock, focusKnob, GifEmojiBlock, ImportantSettings, MoreSettings, PaceBlock, QuestionsBlock, RatePicBlock,
  RatedBotLinesBlock, ReplyBlock, StyleBlocks,
} from "@/components/automations/WelcomeTuningForm";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import type { CreatorPick } from "@/components/shell/CreatorRail";
import { PageFrame } from "@/components/shell/PageFrame";
import { IfInput, IfLearn, IfTextArea, SaveRow } from "@/components/ui/infloww";
import {
  useAutomationKinds, useAutomationRules, useSaveRule, useSwitchKind, type AutomationKind, type AutomationRule,
} from "@/hooks/useAutomations";
import { VAULT_PICK_MAX } from "@/lib/ofMirrorChatShared";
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
          <RuleSettings accountId={accountId} rule={rule} meta={meta} welcomeFrom={automationWelcome(rulesQ.data)} />
        )}

        <ModelInfoBlock accountId={accountId} />
      </div>
    </PageFrame>
  );
}

function RuleSettings({ accountId, rule, meta, welcomeFrom }: {
  accountId: string; rule: AutomationRule | null; meta: AutomationKind; welcomeFrom: string | null;
}) {
  const saveM = useSaveRule(accountId);
  const style = useHumanStyle(KIND, accountId);
  const [initial] = useState(() => initState(rule?.payload, meta));
  const [state, dispatch] = useReducer(gtkfReducer, initial);
  const [picking, setPicking] = useState(false);
  const [saves, setSaves] = useState(0);
  const [moreOpen, setMoreOpen] = useState(false);
  const user = useOptionalUser()?.user;
  const chatter = useOptionalChatter()?.chatter;
  const chatterOnly = !user && !!chatter;
  const { cutoff, media, caption, price, offers, prices, photos, videos } = state.draft;
  const lim = limitsOf(meta);
  const { cutMin, cutMax, priceMin, priceMax } = lim;
  const tuningMeta = useMemo(() => limitsOf(meta).tuning, [meta]);
  const defaults = useMemo(() => tuningMeta && defaultDraft(tuningMeta), [tuningMeta]);

  const verdict = usePageSave(saveM, style, unsaved(state), dispatch);
  const invalid = invalidReason(state.draft, lim);
  const draftTuning = state.draft.tuning;
  const baseTuning = (state.sent ?? initial.draft).tuning;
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
          <div className="text-[14px] text-fg">Closing PPV</div>
          <p className="text-[12px] text-muted">
            Sent once, as his last message from this chat. No media = no PPV, it just stops.
          </p>
          <MediaTray
            accountId={accountId}
            attached={media}
            onChange={(next) => verdict.edit({ type: "field", k: "media", v: next.slice(0, VAULT_PICK_MAX) })}
            onOpenVaultPicker={() => setPicking(true)}
          />
          {picking && (
            <VaultPicker
              open
              onClose={() => setPicking(false)}
              accountId={accountId}
              initialSelectedIds={media.map((m) => m.id)}
              onConfirm={(next) => { verdict.edit({ type: "field", k: "media", v: next.slice(0, VAULT_PICK_MAX) }); setPicking(false); }}
            />
          )}
          <IfTextArea
            aria-label="Closing PPV caption"
            rows={3}
            value={caption}
            onChange={(e) => verdict.edit({ type: "field", k: "caption", v: e.target.value })}
          />
          <label className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
            <span>Price $</span>
            <IfInput
              type="number"
              aria-label="Closing PPV price in dollars"
              className={NUMBER}
              min={priceMin}
              max={priceMax}
              step={1}
              value={price}
              onChange={(e) => verdict.edit({ type: "field", k: "price", v: e.target.value })}
            />
            <span className="text-[12px] text-muted">${priceMin} to ${priceMax}</span>
          </label>
        </div>
        <OfferRows accountId={accountId} offers={offers} prices={prices} photos={photos} videos={videos} limits={lim}
          edit={verdict.edit} />
      </FormBlock>

      {tuningProps ? (
        <>
          <ImportantSettings {...tuningProps} fromAutomation={welcomeFrom} />
          <MoreSettings open={moreOpen} setOpen={setMoreOpen}>
            <QuestionsBlock {...tuningProps} />
            <StyleBlocks {...tuningProps} />
            <ReplyBlock {...tuningProps} />
            <GifEmojiBlock {...tuningProps} />
            <PaceBlock {...tuningProps} />
            <RatePicBlock {...tuningProps} />
            <BotOpenerBlock {...tuningProps} />
            <RatedBotLinesBlock {...tuningProps} />
            <HumanStyleBlock style={style} />
          </MoreSettings>
        </>
      ) : (
        <HumanStyleBlock style={style} />
      )}

      <SaveRow save={verdict} onSave={save} disabled={!!invalid} warn={invalid} />

      <ClosingResults accountId={accountId} />

      <FormBlock title="AI graph">
        <p className="text-[12px] text-muted">
          How one turn runs, with the saved settings. Click a card for its prompts; an edit chip jumps to its setting.
        </p>
        <AiRulesDiagram load={loadRules} loadKey={`${accountId}:${saves}`} onFlag={(key) => focusKnob(key, () => setMoreOpen(true))}
          boxClassName="h-[70dvh] min-h-[360px]" />
      </FormBlock>

      {!chatterOnly && (
        <FormBlock title="Test chat">
          <WelcomeTestChat accountId={accountId} media={media}
            tuning={testTuning} unsaved={tuningUnsaved} welcome={welcome} />
        </FormBlock>
      )}
    </>
  );
}

"use client";


import { ArrowLeft } from "lucide-react";
import { useState } from "react";

import {
  FIELD, FlowButton, FlowModal, HB_DIM, RADIO, RADIO_GROUP, RADIO_ITEM, StepIndicator, T,
} from "@/components/setup/creatorFlow";
import { cn } from "@/lib/utils";

export {
  ACT, DraftRow, MENU_BOX, MENU_OFF, MENU_ON, MENU_ROW, MENU_RULE, STICKY,
} from "@/components/setup/AccountsTableRowShared";

export function DeleteCreatorModal({ creator, nickname, watcher = false, pending, error, onClose, onDelete }: {
  creator: string;
  nickname?: string;
  watcher?: boolean;
  pending: boolean;
  error: Error | null;
  onClose: () => void;
  onDelete: () => void;
}) {
  const [step, setStep] = useState<0 | 1>(0);
  const [reason, setReason] = useState<string | null>(null);
  const [other, setOther] = useState("");
  const others = T.surveyReasons[T.surveyReasons.length - 1];
  return (
    <FlowModal
      title={T.deleteTitle(creator, nickname)}
      onClose={onClose}
      footer={
        <div className="flex w-full flex-wrap items-center justify-between gap-2 max-sm:flex-col max-sm:items-stretch">
          <FlowButton disabled={step === 0} onClick={() => setStep(0)}>
            <ArrowLeft className="h-4 w-4" aria-hidden />{T.back}
          </FlowButton>
          <StepIndicator active={step} count={2}>
            {step === 0
              ? <FlowButton stop onClick={() => setStep(1)}>{T.deleteCreator}</FlowButton>
              : <FlowButton stop disabled={pending} onClick={onDelete}>{T.submit}</FlowButton>}
          </StepIndicator>
        </div>
      }
    >
      <div className="text-sm">
        {step === 0 ? (
          <>
            <p>{T.deleteMessage(creator, nickname)}</p>
            {watcher && <p className="mt-2">This watcher account stops reading your Creators.</p>}
          </>
        ) : (
          <fieldset className={RADIO_GROUP}>
            <legend className="mb-4 text-[16px] font-medium">
              {T.surveyTitle} <span className={cn("font-normal", HB_DIM)}>{T.optional}</span>
            </legend>
            {T.surveyReasons.map((r) => (
              <label key={r} className={RADIO_ITEM}>
                <input type="radio" name="delete-reason" checked={reason === r} onChange={() => setReason(r)} className={RADIO} />
                {r}
              </label>
            ))}
            {/* Infloww sends the survey answer with its delete; the Relay has no field, so it stays here. */}
            {reason === others && (
              <textarea
                aria-label={T.surveyOther} placeholder={T.surveyOther} maxLength={120} value={other}
                onChange={(e) => setOther(e.target.value)}
                className={cn(FIELD, "h-auto min-h-20 py-2")}
              />
            )}
          </fieldset>
        )}
        {error && <p className="mt-2 text-err">{error.message}</p>}
      </div>
    </FlowModal>
  );
}

export function ActiveCreatorModal({ creator, activate, pending, error, onClose, onConfirm }: {
  creator: string;
  activate: boolean;
  pending: boolean;
  error: Error | null;
  onClose: () => void;
  onConfirm: () => void;
}) {
  const verb = activate ? "Activate" : "Deactivate";
  return (
    <FlowModal
      title={`${verb} ${creator}`}
      onClose={onClose}
      footer={
        <div className="flex w-full justify-end gap-3">
          <FlowButton onClick={onClose}>{T.cancel}</FlowButton>
          <FlowButton primary={activate} stop={!activate} disabled={pending} onClick={onConfirm}>{verb}</FlowButton>
        </div>
      }
    >
      <p className="text-sm">
        {activate
          ? `${creator}'s chats, sales and automations start syncing again, and it returns to the inbox and the creator switcher.`
          : `${creator}'s chats, sales and automations stop syncing, and it leaves the inbox and the creator switcher. `
            + "Its history and reports are kept. Fees still apply while it is deactivated."}
      </p>
      {error && <p className="mt-2 text-sm text-err">{error.message}</p>}
    </FlowModal>
  );
}

"use client";

import { useReducer, useRef, type FormEvent, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";

import { EmojiPickerButton, insertAtCursor } from "@/components/chat/EmojiPickerButton";
import {
  canSubmit, outcomeOf, planSubmit, QUICK_REPLY_EMPTY, quickReplyReducer, type QuickReplyOutcome, type SendEnded,
} from "@/components/quickReply";
import { useChatMessages } from "@/hooks/useChatMessages";
import { useSendMessage } from "@/hooks/useSendMessage";
import type { FanId } from "@/lib/fanId";
import { ofMeQuery } from "@/lib/ofMe";
import { sendStash } from "@/lib/sendStash";
import { ReplyBar } from "./NotificationReplyBar";

export { EmojiPickerButton };

export function useQuickReply({ accountId, fanId, fromUserId, fromUserName, thread = true, initialText = "" }: {
  accountId: string; fanId: FanId; fromUserId?: number | string; fromUserName: string; thread?: boolean;
  initialText?: string;
}) {
  const [state, dispatch] = useReducer(quickReplyReducer, initialText, (text) => ({ ...QUICK_REPLY_EMPTY, text }));
  const handle = useChatMessages({ accountId, fanId, enabled: thread });
  const sender = useSendMessage({ accountId, fanId, hookHandle: handle, fromUserId, fromUserName });

  const id = state.failed?.tempId;
  const readFailedBubble = () => id == null ? undefined : handle.data?.find((m) => m._tempId === id);
  const uncertain = Boolean(state.failed?.uncertain || readFailedBubble()?._failedUncertain);

  const submit = async (): Promise<QuickReplyOutcome | null> => {
    const entry = id == null ? undefined : sendStash.get(id);
    const bubble = readFailedBubble();
    const uncertainNow = Boolean(uncertain || bubble?._failedUncertain || entry?.uncertain);
    if (!canSubmit(state, uncertainNow)) return null;
    // A failed send keeps its bubble; resending retries or replaces it: one bubble, one send per message.
    const plan = planSubmit(state, {
      stashed: entry !== undefined,
      delivered: id != null && sendStash.delivered(id),
      pending: !!bubble?._pending,
      uncertain: uncertainNow,
    });
    if (plan.kind === "done" || plan.kind === "busy") {
      dispatch({ type: plan.kind });
      return null;
    }
    dispatch({ type: "submit" });
    let ended: SendEnded;
    let tempId: number | undefined = plan.kind === "retry" ? plan.tempId : undefined;
    try {
      if (plan.kind === "retry") {
        ended = await sender.retry(plan.tempId);
      } else {
        if (plan.kind === "replace") sender.cancelOptimistic(plan.tempId);
        const result = await sender.send(plan.payload);
        tempId = result?.tempId;
        ended = result ? await result.settled : undefined;
      }
    } catch (error) {
      ended = { error };
    }
    const outcome = outcomeOf(ended);
    dispatch({ type: "settled", outcome, tempId });
    return outcome;
  };

  return { state, dispatch, submit, uncertain };
}

export function QuickReplyField({ accountId, fanId, name, initialText = "", autoFocus, trailing }: {
  accountId: string;
  fanId: FanId;
  name: string;
  initialText?: string;
  autoFocus?: boolean;
  trailing?: ReactNode;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const meQ = useQuery(ofMeQuery(accountId));
  const { state, dispatch, submit, uncertain } = useQuickReply({
    accountId, fanId, fromUserId: meQ.data?.id, fromUserName: meQ.data?.name ?? meQ.data?.username ?? "you",
    initialText,
  });
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void submit();
  };

  const { text, sending, outcome } = state;
  const insert = (emoji: string) => {
    const input = inputRef.current;
    if (input) insertAtCursor(input, text, emoji, (text) => dispatch({ type: "type", text }));
  };
  return (
    <ReplyBar
      name={name}
      value={text}
      onChange={(t) => dispatch({ type: "type", text: t })}
      onSubmit={onSubmit}
      canSend={canSubmit(state, uncertain)}
      disabled={sending}
      inputRef={inputRef}
      autoFocus={autoFocus}
      emoji={<EmojiPickerButton messagesPro align="left" onInsert={insert} disabled={sending} triggerClassName="w-7 h-7" />}
      trailing={trailing}
      status={<>
        {outcome?.ok && <div role="status" className="text-xs text-ok">Sent</div>}
        {outcome && !outcome.ok && <div role="alert" className="text-xs text-err">{outcome.reason}</div>}
      </>}
    />
  );
}

import { useMemo } from "react";

import { useEffectiveTranslateMode, useTranslateTarget } from "@/hooks/useTranslateMode";
import { useTranslations } from "@/hooks/useTranslations";
import { useTranslateOnSend } from "@/lib/appliedSettings";
import type { FanId } from "@/lib/fanId";
import { DETECT_LAST, detectFanLanguage, useFanLanguage, useSendTranslated } from "@/lib/fanLanguage";
import { ofPlainText } from "@/lib/ofRichText";
import type { OFMessage } from "@/lib/relay";

import { resolveSide } from "./messageListParts";

export function useDetectedFanLanguage(
  messages: OFMessage[], ownerUserId: number | null, accountId: string, fanId: FanId,
) {
  const { on: reading } = useEffectiveTranslateMode(accountId);
  const [sendTranslated] = useSendTranslated(accountId);
  const sendAllowed = useTranslateOnSend(accountId);
  const [hint] = useFanLanguage(accountId, fanId);
  const [target] = useTranslateTarget();
  const detect = sendAllowed && sendTranslated && !hint;
  const texts = useMemo(() => {
    if (!reading && !detect) return [];
    const candidates = messages.filter((m) => m.text && (reading || resolveSide(m, ownerUserId) === "left"));
    return (reading ? candidates : candidates.slice(-DETECT_LAST)).map((m) => ofPlainText(m.text));
  }, [messages, ownerUserId, reading, detect]);
  const translations = useTranslations(texts, reading || detect, accountId, hint, fanId, target);
  const detectedLanguage = detectFanLanguage(messages.filter((m) => m.text).map((m) => {
    const text = ofPlainText(m.text);
    const translation = translations.get(text);
    return {
      inbound: resolveSide(m, ownerUserId) === "left",
      text,
      lang: translation === null ? null : translation?.lang,
    };
  }));
  return { detectedLanguage, translations };
}

"use client";


import { AssistantPanel } from "./AssistantPanel";
import { useOptionalAssistant } from "./AssistantProvider";

// help.infloww.com sends x-frame-options: DENY, so Infloww's frame holds our help bot instead.
export default function HelpCenterPage() {
  if (!useOptionalAssistant()) return null;
  return <AssistantPanel variant="page" />;
}

"use client";


import * as fanListPaneModule from "@/components/chat/FanListPane";
import { fanListMod } from "@/components/chat/LazyFanList";
import { MessagesPro } from "@/components/chat/MessagesPro";
import { ModelGroupProvider } from "@/contexts/ModelGroupContext";
import { useScope } from "@/contexts/ScopeContext";
import { useScreen } from "@/lib/screenBundle";
import type { Screen } from "@/lib/screenKey";

fanListMod.prime(fanListPaneModule);

const INBOX: Screen = { kind: "inbox", cursor: 0 };

export default function MessagesProPage() {
  useScreen(useScope().accountId == null ? INBOX : null);
  return <ModelGroupProvider><MessagesPro /></ModelGroupProvider>;
}

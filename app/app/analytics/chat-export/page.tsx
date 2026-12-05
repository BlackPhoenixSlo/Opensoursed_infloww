import type { Metadata } from "next";

import ChatExport from "@/components/stats/ChatExport";

export const metadata: Metadata = { title: "Chat export" };

export default function Page() {
  return <ChatExport />;
}

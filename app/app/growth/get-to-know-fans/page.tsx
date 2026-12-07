import type { Metadata } from "next";

import GetToKnowFansPage from "@/components/automations/GetToKnowFansPage";

export const metadata: Metadata = { title: "Welcome chat" };

export default function Page() {
  return <GetToKnowFansPage />;
}

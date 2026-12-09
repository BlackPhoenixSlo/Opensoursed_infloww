"use client";

import { ManagerLanding } from "@/components/shell/ManagerLanding";
import { firstFanslyPage } from "@/lib/fansly-mirror-route";

export default function Page() {
  return <ManagerLanding label="Fansly Manager" flag="fansly_manager" first={firstFanslyPage} />;
}

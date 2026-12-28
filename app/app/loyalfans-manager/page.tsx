"use client";

import { ManagerLanding } from "@/components/shell/ManagerLanding";
import { firstLoyalfansPage } from "@/lib/loyalfans-mirror-nav";

export default function Page() {
  return <ManagerLanding label="LoyalFans Manager" flag="loyalfans_manager" first={firstLoyalfansPage} />;
}

"use client";

import { ManagerLanding } from "@/components/shell/ManagerLanding";
import { firstFanvuePage } from "@/lib/fanvueManagerRoute";

export default function Page() {
  return <ManagerLanding label="Fanvue Manager" flag="fanvue_manager" first={firstFanvuePage} />;
}

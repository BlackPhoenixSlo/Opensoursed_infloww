import type { Metadata } from "next";

import LeftCreators from "@/components/analytics/LeftCreators";
import StatsReport from "@/components/stats/StatsReport";

export const metadata: Metadata = { title: "Creator reports" };

export default function Page() {
  return (
    <>
      <StatsReport view="creator" />
      <LeftCreators />
    </>
  );
}

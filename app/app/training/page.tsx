import type { Metadata } from "next";
import { Suspense } from "react";

import { TrainingGate } from "@/components/training/TrainingGate";
import TrainingPage from "@/components/training/TrainingPage";

export const metadata: Metadata = { title: "Training" };

export default function Page() {
  return (
    <Suspense fallback={null}>
      <TrainingGate><TrainingPage /></TrainingGate>
    </Suspense>
  );
}

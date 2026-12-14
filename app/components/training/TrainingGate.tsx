"use client";

import type { ReactNode } from "react";

import { NotAvailable } from "@/components/shell/NotAvailable";
import { useFlags } from "@/components/shell/useFlags";

export function TrainingGate({ children }: { children: ReactNode }) {
  const flags = useFlags();
  if (!flags) return null;
  return flags.training ? children : <NotAvailable label="Training" />;
}

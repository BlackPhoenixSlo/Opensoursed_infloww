"use client";

import type { Dispatch } from "react";

import type { AgentBridge } from "./agentBridge";
import { AgentCursor } from "./AgentCursor";
import type { DoAction, DoRun } from "./doRunReducer";
import { useDoRunner } from "./useDoRunner";

export function DoRunnerHost({
  run, dispatch, bridge, navigate, employeeId,
}: {
  run: DoRun;
  dispatch: Dispatch<DoAction>;
  bridge: AgentBridge;
  navigate: (href: string) => void;
  employeeId: number | null;
}) {
  const cursor = useDoRunner({ run, dispatch, bridge, navigate, employeeId });
  return cursor ? <AgentCursor cursor={cursor} /> : null;
}

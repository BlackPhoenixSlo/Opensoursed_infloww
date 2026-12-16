import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";

import { eventBus } from "@/lib/events";
import { makeTestQueryClient } from "@/test-utils";

import { initMassForm, type MassForm } from "./massMessageReducer";
import { useMassSend } from "./useMassSend";

const postSpy = vi.fn(async (..._a: unknown[]) => ({}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, post: (...a: unknown[]) => postSpy(...a) } };
});
vi.mock("@/hooks/useSmartLists", () => ({ resolveSmartLists: vi.fn(async () => []) }));

afterEach(() => postSpy.mockReset());

describe("useMassSend POSTs exactly sendFrom", () => {
  it.each<[string, MassForm, string[]]>([
    ["All-models", { ...initMassForm(), allModels: true, text: "hi" }, ["of1", "of2"]],
    ["All-models retry", { ...initMassForm(), allModels: true, text: "hi",
      results: [{ accountId: "of1", ok: true }] }, ["of2"]],
    ["one account: sendFrom's, not the form's", { ...initMassForm("fs1"), text: "hi" }, ["ofX"]],
  ])("%s", async (_n, form, sendFrom) => {
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={makeTestQueryClient()}>{children}</QueryClientProvider>
    );
    const { result } = renderHook(() => useMassSend({
      form, dispatch: vi.fn(), online: false, invalid: null, employeeId: 1, onClose: vi.fn(), isEligible: () => true,
    }), { wrapper });
    await act(() => result.current.mutateAsync(sendFrom));
    expect(postSpy.mock.calls.map((c) => (c[2] as { accountId: string }).accountId)).toEqual(sendFrom);
  });
});

it("invalidates the original targets after results shrink the retry set", async () => {
  const client = makeTestQueryClient();
  client.setQueryDefaults(["scheduled"], { gcTime: Infinity });
  client.setQueryDefaults(["mass-messages"], { gcTime: Infinity });
  const keys = [["scheduled", "of1"], ["mass-messages", "of2"], ["scheduled", "other"]];
  keys.forEach((key) => client.setQueryData(key, []));
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  let finish!: (value: object) => void;
  postSpy.mockImplementation((_path, _body, ctx) => (
    (ctx as { accountId: string }).accountId === "of2"
      ? new Promise((resolve) => { finish = resolve; })
      : Promise.resolve({})
  ));
  const form = { ...initMassForm(), allModels: true, text: "hi" };
  const { result, rerender } = renderHook(({ draft }) => useMassSend({
    form: draft, dispatch: vi.fn(), online: false, invalid: null, employeeId: 1, onClose: vi.fn(), isEligible: () => true,
  }), { wrapper, initialProps: { draft: form } });

  act(() => result.current.mutate(["of1", "of2"]));
  await waitFor(() => expect(postSpy).toHaveBeenCalledTimes(2));
  rerender({ draft: { ...form, results: [{ accountId: "of1", ok: true }] } });
  await act(async () => finish({}));
  await waitFor(() => expect(result.current.isSuccess).toBe(true));
  expect(keys.map((key) => client.getQueryState(key)?.isInvalidated)).toEqual([true, true, false]);
});

describe("useMassSend op ids", () => {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={makeTestQueryClient()}>{children}</QueryClientProvider>
  );
  const gifs = ["g0", "g1", "g2"].map((id) => ({ id, title: id })) as MassForm["pickedGifs"];
  const ctxs = () => postSpy.mock.calls.map((c) => c[2] as { opId: string; opPart: number });

  it("main body and each extra GIF share one op, each with its own part", async () => {
    const dispatch = vi.fn();
    const { result } = renderHook(() => useMassSend({
      form: { ...initMassForm("of1"), text: "hi", pickedGifs: gifs }, dispatch, online: false, invalid: null,
      employeeId: 1, onClose: vi.fn(), isEligible: () => true,
    }), { wrapper });
    await act(() => result.current.mutateAsync(["of1"]));
    const op = ctxs()[0].opId;
    expect(op).toMatch(/^[0-9a-f-]{36}$/);
    expect(ctxs()).toEqual([0, 1, 2].map((opPart) => expect.objectContaining({ opId: op, opPart })));
    expect(dispatch).toHaveBeenCalledWith({ type: "opMinted", id: op });
  });

  it.each([
    ["one account", { ...initMassForm("of1"), text: "hi", opId: "op-kept" }, ["of1"]],
    ["All-models", { ...initMassForm(), allModels: true, text: "hi", opId: "op-kept" }, ["of1", "of2"]],
  ])("%s resubmit reuses the minted op", async (_n, form, targets) => {
    const dispatch = vi.fn();
    const { result } = renderHook(() => useMassSend({
      form, dispatch, online: false, invalid: null, employeeId: 1, onClose: vi.fn(), isEligible: () => true,
    }), { wrapper });
    await act(() => result.current.mutateAsync(targets));
    expect(ctxs().map((c) => [c.opId, c.opPart])).toEqual(targets.map(() => ["op-kept", 0]));
    expect(dispatch).not.toHaveBeenCalledWith(expect.objectContaining({ type: "opMinted" }));
  });
});

it.each([
  ["not_built:send_mass_message:list_kind", "Not available on Fanvue yet"],
  ["platform_lacks:schedule_mass_message", "Fanvue doesn't support this"],
  ["platform_lacks:dynamic_lists", "Fanvue won't let us read one of the lists you picked, so nothing was sent. Pick other lists and try again."],
  ["Fan blocked you", "Fan blocked you"],
])("a Fanvue refusal %s reads as %s", async (code, want) => {
  postSpy.mockImplementation(async () => { throw new Error(code); });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={makeTestQueryClient()}>{children}</QueryClientProvider>
  );
  const { result } = renderHook(() => useMassSend({
    form: { ...initMassForm("fv1", "fanvue"), text: "hi" }, dispatch: vi.fn(), online: false, invalid: null,
    employeeId: 1, onClose: vi.fn(), isEligible: () => true,
  }), { wrapper });
  await expect(act(() => result.current.mutateAsync(["fv1"]))).rejects.toThrow(want);
});

describe("useMassSend seeds the in-flight queue", () => {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={makeTestQueryClient()}>{children}</QueryClientProvider>
  );
  const run = async (form: MassForm, targets: string[]) => {
    const seeds: { __account_id: string; mass_queue_seed: { id: number } }[] = [];
    const off = eventBus.on("mass_queue_seed", (env) => { seeds.push(env as (typeof seeds)[number]); });
    const onClose = vi.fn();
    const { result } = renderHook(() => useMassSend({
      form, dispatch: vi.fn(), online: false, invalid: null, employeeId: 1, onClose, isEligible: () => true,
    }), { wrapper });
    const ok = await act(() => result.current.mutateAsync(targets));
    off();
    return { seeds, ok, onClose };
  };
  const seed = (acct: string, id: number) => ({ __account_id: acct, mass_queue_seed: { id } });
  const numberedIds = () => {
    let next = 100;
    postSpy.mockImplementation(async () => ({ id: next++ }));
  };
  afterEach(() => vi.restoreAllMocks());

  it("one Creator with an extra GIF seeds each part's queue id", async () => {
    numberedIds();
    const gifs = ["g0", "g1"].map((id) => ({ id, title: id })) as MassForm["pickedGifs"];
    const { seeds } = await run({ ...initMassForm("of1"), text: "hi", pickedGifs: gifs }, ["of1"]);
    expect(seeds).toEqual([seed("of1", 100), seed("of1", 101)]);
  });

  it("All-models seeds once per Creator", async () => {
    postSpy.mockImplementation(async (_p, _b, ctx) => ({ id: (ctx as { accountId: string }).accountId === "of1" ? 1 : 2 }));
    const { seeds } = await run({ ...initMassForm(), allModels: true, text: "hi" }, ["of1", "of2"]);
    expect([...seeds].sort((a, b) => a.mass_queue_seed.id - b.mass_queue_seed.id)).toEqual([seed("of1", 1), seed("of2", 2)]);
  });

  it.each<[string, Partial<MassForm>, object]>([
    ["scheduled", { schedule: "2099-01-01T10:00" }, { id: 5 }],
    ["missing id", {}, {}],
    ["non-numeric id", {}, { id: "5" }],
  ])("%s does not seed", async (_n, patch, resp) => {
    postSpy.mockImplementation(async () => resp);
    expect((await run({ ...initMassForm("of1"), text: "hi", ...patch }, ["of1"])).seeds).toEqual([]);
  });

  it("a throwing seed never fails the paid send", async () => {
    numberedIds();
    vi.spyOn(eventBus, "emit").mockImplementation(() => { throw new Error("listener blew up"); });
    const { ok, onClose } = await run({ ...initMassForm("of1"), text: "hi" }, ["of1"]);
    expect(ok).toBe(true);
    expect(postSpy).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalled();
  });
});

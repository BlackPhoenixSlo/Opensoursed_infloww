import { describe, expect, it } from "vitest";

import { RelayError } from "@/lib/relay";
import { deleteCreator, HELD_ELSEWHERE, LAST_OWNER, type DeleteClient } from "./deleteCreator";

const PURGE = "/admin/accounts/80000112";
const GRANT = "/admin/users/u1/accounts/80000112";
const err = (status: number, detail: string) => new RelayError(status, { detail: { error: detail } }, "Creator operation failed");

type Answer = "ok" | RelayError;

function fake(answers: Answer[]) {
  const calls: [string, unknown][] = [];
  const client = {
    delete: async (path: string, _ctx?: unknown, body?: unknown) => {
      calls.push([path, body]);
      const a = answers.shift();
      if (a === undefined) throw new Error(`unexpected call ${path}`);
      if (a !== "ok") throw a;
      return {};
    },
  } as DeleteClient;
  return { client, calls };
}

describe("deleteCreator", () => {
  it.each<[string, Answer[], [string, unknown][], "deleted" | "left"]>([
    ["ok → deleted, no revoke", ["ok"], [[PURGE, undefined]], "deleted"],
    ["409 shared → leave only_if_shared", [err(409, HELD_ELSEWHERE), "ok"],
      [[PURGE, undefined], [GRANT, { only_if_shared: true }]], "left"],
    ["leave 409 last_owner → retry delete", [err(409, HELD_ELSEWHERE), err(409, LAST_OWNER), "ok"],
      [[PURGE, undefined], [GRANT, { only_if_shared: true }], [PURGE, undefined]], "deleted"],
  ])("%s", async (_name, answers, want, outcome) => {
    const { client, calls } = fake(answers);
    await expect(deleteCreator(client, "u1", "80000112")).resolves.toEqual({ outcome });
    expect(calls).toEqual(want);
  });

  it.each<[string, Answer[], [string, unknown][], number]>([
    ["other error → no revoke", [err(500, "boom")], [[PURGE, undefined]], 500],
    ["404 surfaces, no revoke", [err(404, "unknown account '80000112'")], [[PURGE, undefined]], 404],
    ["other 409 → no revoke", [err(409, "This Creator is already being removed")], [[PURGE, undefined]], 409],
    ["leave 500 surfaces", [err(409, HELD_ELSEWHERE), err(500, "boom")],
      [[PURGE, undefined], [GRANT, { only_if_shared: true }]], 500],
    ["last_owner twice → surfaces", [err(409, HELD_ELSEWHERE), err(409, LAST_OWNER), err(409, HELD_ELSEWHERE), err(409, LAST_OWNER)],
      [[PURGE, undefined], [GRANT, { only_if_shared: true }], [PURGE, undefined], [GRANT, { only_if_shared: true }]], 409],
  ])("%s", async (_name, answers, want, status) => {
    const { client, calls } = fake(answers);
    await expect(deleteCreator(client, "u1", "80000112")).rejects.toMatchObject({ status });
    expect(calls).toEqual(want);
  });

});

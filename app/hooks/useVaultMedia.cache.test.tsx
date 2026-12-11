import { afterEach, describe, expect, it } from "vitest";
import { wipeIdentityStorage } from "@/contexts/UserContext";

const AID = "acct-1";

afterEach(() => { window.localStorage.clear(); });

describe("per-fan picker position across an identity switch", () => {
  it("BUG: login/logout wipes chatterly:vault-state + vault-mru", () => {
    window.localStorage.setItem(
      `chatterly:vault-state:${AID}:99`,
      JSON.stringify({ listId: 4242, sort: "oldest", type: "video" }),
    );
    window.localStorage.setItem(`chatterly:vault-mru:${AID}:99`, JSON.stringify([4242]));
    window.localStorage.setItem("chatterly:theme", "dark");

    wipeIdentityStorage();

    expect(window.localStorage.getItem("chatterly:theme")).toBe("dark");
    expect(window.localStorage.getItem(`chatterly:vault-state:${AID}:99`)).toBeNull();
    expect(window.localStorage.getItem(`chatterly:vault-mru:${AID}:99`)).toBeNull();
  });
});

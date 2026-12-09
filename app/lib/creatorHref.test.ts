import { describe, expect, it } from "vitest";

import { withCreator } from "./creatorHref";

describe("withCreator", () => {
  it.each([
    ["/fansly-manager/home", "B", "/fansly-manager/home?creator=B"],
    ["/fansly-manager/home?creator=A", "B", "/fansly-manager/home?creator=A"],
    ["/fansly-manager/lists/list?tab=2", "B", "/fansly-manager/lists/list?tab=2&creator=B"],
    ["/fansly-manager/settings#privacy", "B", "/fansly-manager/settings?creator=B#privacy"],
    ["/fansly-manager/settings?tab=2#privacy", "a b", "/fansly-manager/settings?tab=2&creator=a%20b#privacy"],
    ["/fansly-manager/home?tab=2#x", null, "/fansly-manager/home?tab=2#x"],
    ["/fanvue-manager/home", null, "/fanvue-manager/home"],
    ["/fanvue-manager/messages?chat=7", "A", "/fanvue-manager/messages?chat=7&creator=A"],
  ])("%s with %s is %s", (href, creator, out) => {
    expect(withCreator(href, creator)).toBe(out);
  });
});

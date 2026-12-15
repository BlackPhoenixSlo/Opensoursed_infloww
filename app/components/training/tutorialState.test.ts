import { describe, expect, it } from "vitest";

import {
  activeTrackOf, INITIAL_TUTORIAL, tutorialReducer, tutorialStoreKey, type TutorialState,
} from "./tutorialState";

describe("tutorialState reducer", () => {
  it("scopes storage key per principal and keeps legacy fallback", () => {
    expect(tutorialStoreKey()).toBe("trainingTutorial");
    expect(tutorialStoreKey(null)).toBe("trainingTutorial");
    expect(tutorialStoreKey("chatter:c1")).toBe("trainingTutorial:chatter:c1");
    expect(tutorialStoreKey("chatter:c2")).toBe("trainingTutorial:chatter:c2");
  });

  it("derives active track from route and saved progress without disagreeing", () => {
    expect(activeTrackOf(INITIAL_TUTORIAL, "chatter")).toBeNull();
    let s: TutorialState = tutorialReducer(INITIAL_TUTORIAL, { type: "load", saved: {} });
    expect(activeTrackOf(s, "chatter")).toBe("chatter");
    s = tutorialReducer(s, { type: "syncRoute", track: "chatter" });
    expect(s.saved.chatter).toBe(0);
    s = tutorialReducer(s, { type: "move", track: "chatter", to: 1, length: 2 });
    expect(s.saved.chatter).toBe(1);
    expect(activeTrackOf(s, "chatter")).toBe("chatter");
    s = tutorialReducer(s, { type: "move", track: "chatter", to: 2, length: 2 });
    expect(s.saved.chatter).toBe("done");
    expect(activeTrackOf(s, "chatter")).toBeNull();
  });

  it("replay restarts a completed track and clears when done", () => {
    let s: TutorialState = tutorialReducer(INITIAL_TUTORIAL, { type: "load", saved: { chatter: "done" } });
    expect(activeTrackOf(s, "chatter")).toBeNull();
    s = tutorialReducer(s, { type: "replay", track: "chatter", saved: s.saved });
    expect(s.saved.chatter).toBe(0);
    expect(activeTrackOf(s, "chatter")).toBe("chatter");
    s = tutorialReducer(s, { type: "move", track: "chatter", to: "done", length: 2 });
    expect(activeTrackOf(s, "chatter")).toBeNull();
  });
});

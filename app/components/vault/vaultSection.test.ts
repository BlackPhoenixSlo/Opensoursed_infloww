import { describe, expect, it } from "vitest";

import { SECTIONS, aiMediaCounts, aiMediaLine, allRowLabel } from "./vaultSection";

const full = { photos: 1000, videos: 500, total: 1500, described: 320, photo_limit: 1000, video_limit: 500 };

describe("Vault Pro's two sections", () => {
  it("OnlyFans media first, then AI media", () => {
    expect(SECTIONS.map((s) => [s.key, s.label])).toEqual([["of", "OnlyFans media"], ["ai", "AI media"]]);
  });

  it("the rail's first row is named for its section", () => {
    expect(allRowLabel("of")).toBe("All media");
    expect(allRowLabel("ai")).toBe("All AI media");
  });

  it("shows completed and remaining photos and videos separately", () => {
    expect(aiMediaLine({ ...full, described_photos: 310, described_videos: 10 })).toBe(
      "Up to 1,000 eligible photos and 500 eligible videos, newest first. "
      + "Photos · 310 of 1,000 described (690 remaining). Videos · 10 of 500 described (490 remaining).");
  });

  it("preserves the combined count when the relay cannot break it down", () => {
    expect(aiMediaLine(full)).toContain("320 of 1,500 items described. Photo and video breakdown unavailable.");
  });

  it("distinguishes empty media, loading counts and exclusions", () => {
    expect(aiMediaLine(undefined)).toBe("Loading AI media counts…");
    expect(aiMediaLine({ ...full, photos: 0, videos: 0, total: 0, described: 0, left_out_customs: 18 }))
      .toContain("No eligible media. Excluded 18 in custom folders and 0 with another person.");
  });

  it("the section's counts per type: photos and videos only; null while unread", () => {
    expect(aiMediaCounts(undefined)).toBeNull();
    expect(aiMediaCounts(full)).toEqual({ photosCount: 1000, videosCount: 500, gifsCount: 0, audiosCount: 0 });
  });
});

import { describe, expect, it } from "vitest";
import { day, daysUntil, duration, percent, relative } from "./format";

const NOW = Date.parse("2026-12-07T12:00:00Z");

describe("format", () => {
  it("writes a day with the day first", () => {
    expect(day("2027-03-01T10:00:00Z", "en-GB")).toBe("1 Mar 2027");
  });

  it("counts whole days until a moment, negative once it has passed", () => {
    expect(daysUntil("2026-12-09T13:00:00Z", NOW)).toBe(2);
    expect(daysUntil("2026-12-06T12:00:00Z", NOW)).toBe(-1);
  });

  it("says how long ago or ahead, in the largest unit that fits", () => {
    expect(relative("2026-12-07T11:59:30Z", NOW, "en-GB")).toBe("30 seconds ago");
    expect(relative("2026-12-07T09:00:00Z", NOW, "en-GB")).toBe("3 hours ago");
    expect(relative("2027-02-07T12:00:00Z", NOW, "en-GB")).toBe("in 2 months");
    expect(relative("2024-12-01T12:00:00Z", NOW, "en-GB")).toBe("2 years ago");
  });

  it("writes spans of seconds and shares", () => {
    expect([null, undefined, 42, 125, 3600, 3725].map(duration)).toEqual(["–", "–", "42 s", "2 min 05 s", "1 h 00 min", "1 h 02 min"]);
    expect([null, undefined, 0.5, 0.996].map(percent)).toEqual(["–", "–", "50%", "100%"]);
  });
});

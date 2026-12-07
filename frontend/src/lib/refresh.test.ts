import { afterEach, describe, expect, it, vi } from "vitest";
import { keepFresh, REFRESH_MS } from "./refresh";

const visibility = (state: DocumentVisibilityState) =>
  Object.defineProperty(document, "visibilityState", { value: state, configurable: true });

afterEach(() => {
  vi.useRealTimers();
  visibility("visible");
});

describe("keepFresh", () => {
  it("reads again every minute while visible, and when the tab comes back", () => {
    vi.useFakeTimers();
    const load = vi.fn();
    const stop = keepFresh(load);

    vi.advanceTimersByTime(REFRESH_MS);
    expect(load).toHaveBeenCalledTimes(1);
    visibility("hidden");
    vi.advanceTimersByTime(REFRESH_MS * 3);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(load).toHaveBeenCalledTimes(1);
    visibility("visible");
    document.dispatchEvent(new Event("visibilitychange"));
    expect(load).toHaveBeenCalledTimes(2);

    stop();
    vi.advanceTimersByTime(REFRESH_MS * 2);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(load).toHaveBeenCalledTimes(2);
  });
});

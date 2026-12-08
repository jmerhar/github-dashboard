import { afterEach, describe, expect, it, vi } from "vitest";
import { EVENTS_URL, keepFresh, REFRESH_MS, SETTLE_MS } from "./refresh";

const visibility = (state: DocumentVisibilityState) =>
  Object.defineProperty(document, "visibilityState", { value: state, configurable: true });

/** The EventSource jsdom lacks: it records each one opened, and can play a message. */
class FakeSource {
  static opened: FakeSource[] = [];
  onmessage: ((event: MessageEvent) => void) | null = null;
  closed = false;
  constructor(readonly url: string) {
    FakeSource.opened.push(this);
  }
  close() {
    this.closed = true;
  }
  announce() {
    this.onmessage?.(new MessageEvent("message", { data: '{"changed":["repos"]}' }));
  }
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  FakeSource.opened = [];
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

  it("reads again shortly after the server announces a change, once per burst", () => {
    vi.useFakeTimers();
    vi.stubGlobal("EventSource", FakeSource);
    const first = vi.fn();
    const second = vi.fn();
    const stopFirst = keepFresh(first);
    const stopSecond = keepFresh(second);
    const [source] = FakeSource.opened;
    expect(FakeSource.opened).toHaveLength(1);
    expect(source!.url).toBe(EVENTS_URL);

    source!.announce();
    source!.announce();
    vi.advanceTimersByTime(SETTLE_MS - 1);
    expect(first).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect([first.mock.calls.length, second.mock.calls.length]).toEqual([1, 1]);

    visibility("hidden");
    source!.announce();
    vi.advanceTimersByTime(SETTLE_MS);
    expect(first).toHaveBeenCalledTimes(1);
    visibility("visible");

    source!.announce();
    stopFirst();
    vi.advanceTimersByTime(SETTLE_MS);
    expect([first.mock.calls.length, second.mock.calls.length]).toEqual([1, 2]);
    expect(source!.closed).toBe(false);
    stopSecond();
    expect(source!.closed).toBe(true);

    const again = keepFresh(vi.fn());
    expect(FakeSource.opened).toHaveLength(2);
    again();
  });
});

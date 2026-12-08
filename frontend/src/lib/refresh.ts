/**
 * Keeping a page current without a reload. `load` runs again:
 * - shortly after the server announces, on its event stream, that the collector stored
 *   something, such as after a webhook delivery;
 * - every minute while the tab is visible, in case the stream is down;
 * - at once when the tab comes back into view.
 *
 * Every page shares one connection to the stream, opened while any page keeps itself fresh.
 */

/** How often a visible page reads its data again, in milliseconds. */
export const REFRESH_MS = 60_000;
/** How long after an announcement a page reads again, so a burst of them costs one read. */
export const SETTLE_MS = 1_000;
/** The server's stream of changes. */
export const EVENTS_URL = "/api/events";

const listeners = new Set<() => void>();
let source: EventSource | null = null;

/** Call `listener` on every announcement, opening the shared stream for the first listener and
 * closing it after the last. Returns the function that stops listening. */
function listen(listener: () => void): () => void {
  listeners.add(listener);
  if (source === null && typeof EventSource !== "undefined") {
    source = new EventSource(EVENTS_URL);
    source.onmessage = () => listeners.forEach((each) => each());
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && source !== null) {
      source.close();
      source = null;
    }
  };
}

/**
 * Run `load` when the server announces a change, every `every` milliseconds while the document
 * is visible, and when it becomes visible again. Returns the function that stops it, for a
 * component's teardown.
 */
export function keepFresh(load: () => unknown, every: number = REFRESH_MS): () => void {
  const visible = () => document.visibilityState === "visible";
  const timer = setInterval(() => {
    if (visible()) void load();
  }, every);
  const shown = () => {
    if (visible()) void load();
  };
  let settling: ReturnType<typeof setTimeout> | null = null;
  const announced = () => {
    if (settling !== null || !visible()) return;
    settling = setTimeout(() => {
      settling = null;
      void load();
    }, SETTLE_MS);
  };
  document.addEventListener("visibilitychange", shown);
  const unlisten = listen(announced);
  return () => {
    clearInterval(timer);
    if (settling !== null) clearTimeout(settling);
    document.removeEventListener("visibilitychange", shown);
    unlisten();
  };
}

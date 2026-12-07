/**
 * Keeping a page current without a reload: `load` runs again every minute while the tab is
 * visible, and at once when the tab comes back into view. The collector itself polls GitHub
 * every few minutes, so a minute is often enough to show what it has found.
 */

/** How often a visible page reads its data again, in milliseconds. */
export const REFRESH_MS = 60_000;

/**
 * Run `load` every `every` milliseconds while the document is visible, and when it becomes
 * visible again. Returns the function that stops it, for a component's teardown.
 */
export function keepFresh(load: () => unknown, every: number = REFRESH_MS): () => void {
  const timer = setInterval(() => {
    if (document.visibilityState === "visible") void load();
  }, every);
  const shown = () => {
    if (document.visibilityState === "visible") void load();
  };
  document.addEventListener("visibilitychange", shown);
  return () => {
    clearInterval(timer);
    document.removeEventListener("visibilitychange", shown);
  };
}

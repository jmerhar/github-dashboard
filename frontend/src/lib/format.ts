/** Moments and spans of time as people read them, in the interface's language. */

import { moment as format } from "@jmerhar/jigkit/format";
import { intlLocale } from "./language";

const DAY = 86_400_000;

/** A moment in the reader's own time zone: "18 Oct 2026, 14:05". */
export const moment = (iso: string, locale: string = intlLocale()): string => format(iso, locale);

/** A day in the reader's own time zone, day first: "18 Oct 2026". */
export const day = (iso: string, locale: string = intlLocale()): string =>
  new Intl.DateTimeFormat(locale, { day: "numeric", month: "short", year: "numeric" }).format(new Date(iso));

/** Whole days from `now` until `iso`: negative once it has passed. */
export const daysUntil = (iso: string, now: number = Date.now()): number => Math.floor((Date.parse(iso) - now) / DAY);

/** How long ago or from now `iso` is, in the largest unit that fits: "3 days ago", "in 2 months". */
export function relative(iso: string, now: number = Date.now(), locale: string = intlLocale()): string {
  const words = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  const seconds = Math.round((Date.parse(iso) - now) / 1000);
  const steps: [Intl.RelativeTimeFormatUnit, number][] = [
    ["year", 31_536_000],
    ["month", 2_592_000],
    ["day", 86_400],
    ["hour", 3_600],
    ["minute", 60],
  ];
  for (const [unit, size] of steps) {
    if (Math.abs(seconds) >= size) return words.format(Math.trunc(seconds / size), unit);
  }
  return words.format(seconds, "second");
}

/** A span of seconds as people read it: "45 s", "3 min 20 s", "1 h 05 min". */
export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "–";
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min ${String(Math.round(seconds % 60)).padStart(2, "0")} s`;
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
}

/** A share as a whole percentage, or a dash for none. */
export const percent = (share: number | null | undefined): string =>
  share === null || share === undefined ? "–" : `${Math.round(share * 100)}%`;

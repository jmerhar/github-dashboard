/**
 * The interface is written in English only. jigkit's i18n module still settles Paraglide's
 * runtime on that one language, and decides how dates and numbers are written: day first, with a
 * 24-hour clock.
 */

import { createLanguage } from "@jmerhar/jigkit/i18n";
import * as runtime from "../paraglide/runtime.js";
import type { Locale } from "../paraglide/runtime.js";

/** Where jigkit's i18n module would keep a chosen language; with one language, nothing is chosen. */
export const LANGUAGE_KEY = "github-dashboard:language";

const language = createLanguage(runtime, { storageKey: LANGUAGE_KEY, intl: { en: "en-GB" } });

export const useLanguageStrategies = language.useStrategies;
/** Settles the language for as long as the page is open, and names it on <html lang>. */
export const settleLanguage = (): Locale => language.settle();
export const intlLocale = language.intlLocale;

/**
 * How Paraglide compiles the interface's messages, shared by the Vite plugin (builds, the dev
 * server and Vitest) and by compile-messages.ts, which writes them for svelte-check.
 *
 * The interface has one language, English; src/lib/language.ts registers the strategies jigkit's
 * options name.
 */
import { paraglideOptions as options } from "@jmerhar/jigkit/i18n/build";

export const paraglideOptions = options({ project: "./project.inlang", outdir: "./src/paraglide" });

/**
 * This browser's display choices: the theme, shared by the account's menu and the account page,
 * and whether forks are hidden, shared by every page that lists repositories. A choice made on
 * one shows on the others at once.
 */
import { keepStored, readStored } from "@jmerhar/jigkit/storage";
import { chosenTheme, type Theme } from "./theme";

/** Where the choice to hide forks is kept. */
export const HIDE_FORKS_KEY = "github-dashboard:hide-forks";

export const preferences = $state<{ theme: Theme; hideForks: boolean }>({
  theme: chosenTheme(),
  hideForks: readStored(HIDE_FORKS_KEY) === "1",
});

/** Hide forks or show them again, and remember it on this browser. */
export function setHideForks(hide: boolean): void {
  preferences.hideForks = hide;
  keepStored(HIDE_FORKS_KEY, hide ? "1" : null);
}

/** `items` without those of forks while forks are hidden. */
export function withoutHiddenForks<T extends { fork: boolean }>(items: T[]): T[] {
  return preferences.hideForks ? items.filter((item) => !item.fork) : items;
}

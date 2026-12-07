<script lang="ts" module>
  import type { Repo } from "../lib/api";

  /** How a repository is narrowed down on the page. */
  export type Filter = "all" | "failing" | "public" | "private" | "forks" | "archived";
  export type Sort = "name" | "pushed" | "pause";

  /** The days left before GitHub pauses Dependabot alerts that count as close. */
  export const PAUSE_WARNING_DAYS = 65;

  /** A combined check state as the page shows it. */
  export function ciTone(state: string | null): "pass" | "fail" | "running" | "none" {
    if (state === "SUCCESS") return "pass";
    if (state === "FAILURE" || state === "ERROR") return "fail";
    if (state === "PENDING" || state === "EXPECTED") return "running";
    return "none";
  }

  const matches: Record<Filter, (repo: Repo) => boolean> = {
    all: () => true,
    failing: (repo) => ciTone(repo.ci_state) === "fail",
    public: (repo) => !repo.private,
    private: (repo) => repo.private,
    forks: (repo) => repo.fork,
    archived: (repo) => repo.archived,
  };

  const orders: Record<Sort, (a: Repo, b: Repo) => number> = {
    name: (a, b) => a.name.localeCompare(b.name),
    // The most recently pushed first; never pushed last.
    pushed: (a, b) => (b.pushed_at ?? "").localeCompare(a.pushed_at ?? ""),
    // The soonest pause first.
    pause: (a, b) => a.alerts_pause_at.localeCompare(b.alerts_pause_at),
  };

  /** The repositories that pass `filter` and contain `search` in their name or description. */
  export function narrow(repos: Repo[], filter: Filter, search: string, sort: Sort): Repo[] {
    const needle = search.trim().toLowerCase();
    return repos
      .filter(matches[filter])
      .filter((repo) => !needle || `${repo.name} ${repo.description ?? ""}`.toLowerCase().includes(needle))
      .sort(orders[sort]);
  }
</script>

<script lang="ts">
  import { onMount } from "svelte";
  import type { Api } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { day, daysUntil, moment, relative } from "../lib/format";
  import { preferences } from "../lib/preferences.svelte";
  import { keepFresh } from "../lib/refresh";
  import { m } from "../paraglide/messages.js";

  let { api, now = () => Date.now() }: { api: Api; now?: () => number } = $props();

  let repos = $state<Repo[] | null>(null);
  let error = $state("");
  let filter = $state<Filter>("all");
  let search = $state("");
  let sort = $state<Sort>("name");

  /** The repositories the page lists: forks left out while hidden, unless forks are asked for. */
  const visible = $derived(
    repos ? (preferences.hideForks && filter !== "forks" ? repos.filter((repo) => !repo.fork) : repos) : null,
  );
  const shown = $derived(visible ? narrow(visible, filter, search, sort) : []);
  /** The repositories the tiles count: as listed, archived ones left out as the rules do. */
  const counted = $derived(visible?.filter((repo) => !repo.archived) ?? []);
  const failing = $derived(counted.filter(matches.failing).length);
  const paused = $derived(counted.filter((repo) => daysUntil(repo.alerts_pause_at, now()) < 0).length);
  const openPulls = $derived(
    counted.reduce((sum, repo) => sum + repo.pulls.dependabot + repo.pulls.mine + repo.pulls.others, 0),
  );

  const filters: [Filter, () => string][] = [
    ["all", m.filter_all],
    ["failing", m.filter_failing],
    ["public", m.filter_public],
    ["private", m.filter_private],
    ["forks", m.filter_forks],
    ["archived", m.filter_archived],
  ];

  const ciLabel = { pass: m.ci_pass, fail: m.ci_fail, running: m.ci_running, none: m.ci_none };

  async function load(): Promise<void> {
    try {
      repos = await api.repos();
    } catch (failure) {
      error = errorMessage(failure);
    }
  }

  onMount(() => {
    void load();
    return keepFresh(load);
  });
</script>

<h1>{m.repos_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}
{#if repos}
  <ul class="stats" aria-label={m.repos_summary_label()}>
    <li><strong>{visible!.length}</strong><span>{m.stat_repos()}</span></li>
    <li class:alarm={failing > 0}><strong>{failing}</strong><span>{m.stat_failing()}</span></li>
    <li><strong>{openPulls}</strong><span>{m.stat_pulls()}</span></li>
    <li class:alarm={paused > 0}><strong>{paused}</strong><span>{m.stat_paused()}</span></li>
  </ul>
  <div class="toolbar">
    <div class="segments" role="group" aria-label={m.filter_label()}>
      {#each filters as [value, label] (value)}
        <button type="button" aria-pressed={filter === value} onclick={() => (filter = value)}>{label()}</button>
      {/each}
    </div>
    <label class="search">
      <span class="sr-only">{m.search_label()}</span>
      <input type="search" placeholder={m.search_placeholder()} bind:value={search} />
    </label>
    <label class="sort">
      <span>{m.sort_label()}</span>
      <select bind:value={sort}>
        <option value="name">{m.sort_name()}</option>
        <option value="pushed">{m.sort_pushed()}</option>
        <option value="pause">{m.sort_pause()}</option>
      </select>
    </label>
  </div>
  {#if repos.length === 0}
    <p class="muted">{m.repos_empty()}</p>
  {:else}
    <div class="table-scroll">
      <table class="grid repos">
        <thead>
          <tr>
            <th scope="col">{m.col_repo()}</th>
            <th scope="col">{m.col_ci()}</th>
            <th scope="col" class="num">{m.col_pulls()}</th>
            <th scope="col" class="num hide-narrow">{m.col_issues()}</th>
            <th scope="col">{m.col_pushed()}</th>
            <th scope="col" class="hide-narrow">{m.col_pause()}</th>
            <th scope="col" class="hide-narrow">{m.col_release()}</th>
          </tr>
        </thead>
        <tbody>
          {#each shown as repo (repo.name)}
            {@const tone = ciTone(repo.ci_state)}
            {@const left = daysUntil(repo.alerts_pause_at, now())}
            {@const pulls = repo.pulls.dependabot + repo.pulls.mine + repo.pulls.others}
            <tr>
              <th scope="row">
                <span class="title">
                  <a href={repo.url} target="_blank" rel="noopener">{repo.name}</a>
                  {#if repo.private}<span class="tag">{m.tag_private()}</span>{/if}
                  {#if repo.fork}<span class="tag" title={repo.parent ?? ""}>{m.tag_fork()}</span>{/if}
                  {#if repo.archived}<span class="tag">{m.tag_archived()}</span>{/if}
                </span>
                {#if repo.description}<span class="description" title={repo.description}>{repo.description}</span>{/if}
              </th>
              <td><span class="badge {tone}">{ciLabel[tone]()}</span></td>
              <td class="num">
                {#if pulls === 0}
                  <span class="muted">–</span>
                {:else}
                  <span title={m.pulls_breakdown(repo.pulls)}>{pulls}</span>
                  {#if repo.pulls.others > 0}<span class="badge running small">{m.pulls_others({ count: repo.pulls.others })}</span>{/if}
                {/if}
              </td>
              <td class="num hide-narrow">
                {#if repo.open_issues}{repo.open_issues}{:else}<span class="muted">–</span>{/if}
              </td>
              <td class="nowrap">
                {#if repo.pushed_at}
                  <span title={moment(repo.pushed_at)}>{relative(repo.pushed_at, now())}</span>
                {:else}
                  <span class="muted">{m.never_pushed()}</span>
                {/if}
              </td>
              <td class="nowrap hide-narrow">
                {#if left < 0}
                  <span class="badge fail" title={day(repo.alerts_pause_at)}>{m.pause_passed()}</span>
                {:else if left <= PAUSE_WARNING_DAYS}
                  <span class="badge running" title={day(repo.alerts_pause_at)}>{m.pause_in({ days: left })}</span>
                {:else}
                  <span class="muted" title={day(repo.alerts_pause_at)}>{m.pause_in({ days: left })}</span>
                {/if}
              </td>
              <td class="hide-narrow">
                {#if repo.release_tag}
                  <span class="release">
                    <code title={repo.release_tag}>{repo.release_tag}</code>
                    {#if repo.release_at}<small class="muted">{relative(repo.release_at, now())}</small>{/if}
                  </span>
                {:else}
                  <span class="muted">–</span>
                {/if}
              </td>
            </tr>
          {:else}
            <tr><td colspan="7" class="muted">{m.repos_none_match()}</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
{:else if !error}
  <p class="muted">{m.loading()}</p>
{/if}

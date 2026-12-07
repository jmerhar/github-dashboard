<script lang="ts">
  import Activity from "@lucide/svelte/icons/activity";
  import Bot from "@lucide/svelte/icons/bot";
  import CircleDollarSign from "@lucide/svelte/icons/circle-dollar-sign";
  import FolderGit from "@lucide/svelte/icons/folder-git-2";
  import GitPullRequest from "@lucide/svelte/icons/git-pull-request";
  import Workflow from "@lucide/svelte/icons/workflow";
  import { onMount, type Component } from "svelte";
  import type { Api, FindingItem, Findings } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { day, moment, relative } from "../lib/format";
  import { keepFresh } from "../lib/refresh";
  import { withoutHiddenForks } from "../lib/preferences.svelte";
  import { m } from "../paraglide/messages.js";

  let {
    api,
    now = () => Date.now(),
    onCount = () => undefined,
  }: {
    api: Api;
    now?: () => number;
    /** Told how many findings are open whenever that changes, for the navigation's badge. */
    onCount?: (open: number) => void;
  } = $props();

  let loaded = $state<Findings | null>(null);
  /** The category shown, or every one. */
  let category = $state<string>("all");
  /** The findings that count: those of forks left out while forks are hidden. */
  const counted = $derived(
    loaded
      ? {
          open: withoutHiddenForks(loaded.open),
          muted: withoutHiddenForks(loaded.muted),
          resolved: withoutHiddenForks(loaded.resolved),
        }
      : null,
  );
  const inCategory = (finding: FindingItem) => category === "all" || finding.category === category;
  /** The findings shown: those counted, of the category chosen. */
  const findings = $derived(
    counted
      ? {
          open: counted.open.filter(inCategory),
          muted: counted.muted.filter(inCategory),
          resolved: counted.resolved.filter(inCategory),
        }
      : null,
  );
  $effect(() => {
    if (counted) onCount(counted.open.length);
  });

  /** Each category, with its name and icon: identity, not state, so in neutral colours. */
  const categories: [string, () => string, Component][] = [
    ["ci", m.category_ci, Workflow],
    ["pulls", m.category_pulls, GitPullRequest],
    ["dependabot", m.category_dependabot, Bot],
    ["repos", m.category_repos, FolderGit],
    ["spend", m.category_spend, CircleDollarSign],
    ["collector", m.category_collector, Activity],
  ];
  const categoryOf = (key: string | null) => categories.find(([value]) => value === key);
  let error = $state("");

  const groups: ["urgent" | "warn" | "info", () => string][] = [
    ["urgent", m.severity_urgent],
    ["warn", m.severity_warn],
    ["info", m.severity_info],
  ];
  const tone = { urgent: "fail", warn: "running", info: "none" } as Record<string, string>;

  async function load(): Promise<void> {
    try {
      loaded = await api.findings();
    } catch (failure) {
      error = errorMessage(failure);
    }
  }

  /** Run an action on a finding, then read the list again. */
  async function act(action: () => Promise<unknown>): Promise<void> {
    error = "";
    try {
      await action();
      await load();
    } catch (failure) {
      error = errorMessage(failure);
    }
  }

  onMount(() => {
    void load();
    return keepFresh(load);
  });
</script>

{#snippet categoryTag(key: string | null)}
  {@const kind = categoryOf(key)}
  <span class="category">
    {#if kind}
      {@const Icon = kind[2]}
      <Icon size={13} aria-hidden="true" />{kind[1]()}
    {:else}
      {m.category_other()}
    {/if}
  </span>
{/snippet}

{#snippet item(finding: FindingItem, hidden: boolean)}
  <li class="finding">
    <div class="kind">
      <span class="badge {tone[finding.severity]}">{groups.find(([key]) => key === finding.severity)![1]()}</span>
      {@render categoryTag(finding.category ?? null)}
    </div>
    <div class="what">
      <span class="headline">
        {#if finding.repo}<strong>{finding.repo}</strong>{/if}
        {#if finding.url}
          <a href={finding.url} target="_blank" rel="noopener">{finding.title}</a>
        {:else}
          {finding.title}
        {/if}
      </span>
      {#if finding.detail}<small class="detail">{finding.detail}</small>{/if}
      <small class="muted">
        {#if finding.resolved_at}
          {m.finding_resolved({ when: relative(finding.resolved_at, now()) })}
        {:else if finding.snoozed_until && !finding.acknowledged_at}
          {m.finding_snoozed({ until: day(finding.snoozed_until) })}
        {:else if finding.acknowledged_at}
          {m.finding_acknowledged()}
        {:else}
          <span title={moment(finding.first_seen_at)}>{m.finding_since({ when: relative(finding.first_seen_at, now()) })}</span>
        {/if}
      </small>
    </div>
    {#if !finding.resolved_at}
      <div class="actions">
        {#if hidden}
          <button type="button" class="secondary small" onclick={() => act(() => api.restore(finding.id))}>{m.finding_restore()}</button>
        {:else}
          <button type="button" class="secondary small" title={m.finding_snooze_help()} onclick={() => act(() => api.snooze(finding.id, 7))}>{m.finding_snooze_week()}</button>
          <button type="button" class="secondary small" title={m.finding_snooze_help()} onclick={() => act(() => api.snooze(finding.id, 30))}>{m.finding_snooze_month()}</button>
          <button type="button" class="secondary small" title={m.finding_acknowledge_help()} onclick={() => act(() => api.acknowledge(finding.id))}>{m.finding_acknowledge()}</button>
        {/if}
      </div>
    {/if}
  </li>
{/snippet}

<h1>{m.attention_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}
{#if findings && counted}
  <div class="segments chips" role="group" aria-label={m.category_label()}>
    <button type="button" aria-pressed={category === "all"} onclick={() => (category = "all")}>
      {m.filter_all()} <span class="count">{counted.open.length}</span>
    </button>
    {#each categories as [value, label, Icon] (value)}
      {@const count = counted.open.filter((finding) => finding.category === value).length}
      {#if count}
        <button type="button" aria-pressed={category === value} onclick={() => (category = value)}>
          <Icon size={14} aria-hidden="true" />{label()} <span class="count">{count}</span>
        </button>
      {/if}
    {/each}
  </div>
  {#if findings.open.length === 0}
    <div class="all-clear card">
      <strong>{m.attention_clear()}</strong>
      <span class="muted">{m.attention_clear_help()}</span>
    </div>
  {/if}
  {#each groups as [severity, heading] (severity)}
    {@const group = findings.open.filter((finding) => finding.severity === severity)}
    {#if group.length}
      <section class="findings">
        <h2>{heading()} <span class="count">{group.length}</span></h2>
        <ul>{#each group as finding (finding.id)}{@render item(finding, false)}{/each}</ul>
      </section>
    {/if}
  {/each}
  {#if findings.muted.length}
    <details class="findings">
      <summary>{m.attention_muted({ count: findings.muted.length })}</summary>
      <ul>{#each findings.muted as finding (finding.id)}{@render item(finding, true)}{/each}</ul>
    </details>
  {/if}
  {#if findings.resolved.length}
    <details class="findings">
      <summary>{m.attention_resolved({ count: findings.resolved.length })}</summary>
      <ul>{#each findings.resolved as finding (finding.id)}{@render item(finding, false)}{/each}</ul>
    </details>
  {/if}
{:else if !error}
  <p class="muted">{m.loading()}</p>
{/if}

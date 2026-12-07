<script lang="ts">
  import { onMount } from "svelte";
  import type { Api, FindingItem, Findings } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import ForkToggle from "../lib/ForkToggle.svelte";
  import { day, moment, relative } from "../lib/format";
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
  /** The findings shown: those of forks left out while forks are hidden. */
  const findings = $derived(
    loaded
      ? {
          open: withoutHiddenForks(loaded.open),
          muted: withoutHiddenForks(loaded.muted),
          resolved: withoutHiddenForks(loaded.resolved),
        }
      : null,
  );
  $effect(() => {
    if (findings) onCount(findings.open.length);
  });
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

  onMount(load);
</script>

{#snippet item(finding: FindingItem, hidden: boolean)}
  <li class="finding">
    <div class="what">
      <span class="badge {tone[finding.severity]}">{groups.find(([key]) => key === finding.severity)![1]()}</span>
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
          <button type="button" class="secondary small" onclick={() => act(() => api.snooze(finding.id, 7))}>{m.finding_snooze_week()}</button>
          <button type="button" class="secondary small" onclick={() => act(() => api.snooze(finding.id, 30))}>{m.finding_snooze_month()}</button>
          <button type="button" class="secondary small" onclick={() => act(() => api.acknowledge(finding.id))}>{m.finding_acknowledge()}</button>
        {/if}
      </div>
    {/if}
  </li>
{/snippet}

<h1>{m.attention_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}
{#if findings}
  <div class="toolbar"><ForkToggle /></div>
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

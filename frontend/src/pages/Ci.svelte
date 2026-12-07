<script lang="ts" module>
  import type { WorkflowStats } from "../lib/api";

  type Run = WorkflowStats["recent"][number];

  /** A run's outcome as a state: the colour of its mark and the word in its tooltip. */
  export function runTone(run: Pick<Run, "status" | "conclusion">): "pass" | "fail" | "running" | "none" {
    if (run.status !== "completed") return "running";
    if (run.conclusion === "success") return "pass";
    if (run.conclusion === "failure" || run.conclusion === "timed_out" || run.conclusion === "startup_failure") return "fail";
    return "none";
  }

  /** A share of runs that succeeded as a state: green from 95%, amber from 80%, else red. */
  export function rateTone(share: number | null): string {
    if (share === null) return "";
    return share >= 0.95 ? "pass" : share >= 0.8 ? "running" : "fail";
  }
</script>

<script lang="ts">
  import type { Api, Ci } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { day, duration, moment, percent, relative } from "../lib/format";
  import { preferences } from "../lib/preferences.svelte";
  import { m } from "../paraglide/messages.js";

  let { api, now = () => Date.now() }: { api: Api; now?: () => number } = $props();

  let ci = $state<Ci | null>(null);
  let error = $state("");
  let search = $state("");

  const toneWord = { pass: m.run_pass, fail: m.run_fail, running: m.run_running, none: m.run_other };
  const shown = $derived(
    ci
      ? ci.workflows.filter((flow) =>
          `${flow.repo} ${flow.name}`.toLowerCase().includes(search.trim().toLowerCase()),
        )
      : [],
  );
  const busiest = $derived(ci ? Math.max(1, ...ci.per_day.map((d) => d.runs)) : 1);
  const mostMinutes = $derived(ci ? Math.max(1, ...ci.runners.map((r) => r.minutes)) : 1);

  /** Read the page, again whenever forks are hidden or shown: the server leaves them out of
   * the summary, the charts and the tables alike. */
  $effect(() => {
    const includeForks = !preferences.hideForks;
    api.ci(includeForks).then(
      (loaded) => (ci = loaded),
      (failure) => (error = errorMessage(failure)),
    );
  });
</script>

{#snippet strip(recent: Run[])}
  {@const longest = Math.max(1, ...recent.map((run) => run.duration ?? 0))}
  <svg class="strip" viewBox="0 0 {recent.length * 7} 24" width={recent.length * 7} height="24" role="img" aria-label={m.ci_recent_label({ count: recent.length })}>
    {#each recent as run, index (run.url + index)}
      {@const tone = runTone(run)}
      {@const height = Math.max(4, Math.round(((run.duration ?? longest / 3) / longest) * 24))}
      <a href={run.url} target="_blank" rel="noopener">
        <rect class="run {tone}" x={index * 7} y={24 - height} width="5" {height} rx="1.5">
          <title>{toneWord[tone]()} · {moment(run.created_at)} · {duration(run.duration)}</title>
        </rect>
      </a>
    {/each}
  </svg>
{/snippet}

<h1>{m.ci_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}
{#if ci}
  <ul class="stats" aria-label={m.repos_summary_label()}>
    <li><strong>{ci.summary.runs_7d}</strong><span>{m.ci_stat_runs()}</span></li>
    <li class:alarm={ci.summary.success_7d !== null && ci.summary.success_7d < 0.8}>
      <strong>{percent(ci.summary.success_7d)}</strong><span>{m.ci_stat_success()}</span>
    </li>
    <li><strong>{Math.round(ci.summary.minutes_7d)}</strong><span>{m.ci_stat_minutes()}</span></li>
    <li><strong>{ci.summary.running}</strong><span>{m.ci_stat_running()}</span></li>
  </ul>

  {#if ci.running.length}
    <section class="card running">
      <h2>{m.ci_running_now()}</h2>
      <ul>
        {#each ci.running as run (run.url)}
          <li>
            <span class="badge running">{run.status === "queued" ? m.run_queued() : m.run_running()}</span>
            <span class="muted">{run.repo}</span>
            <a href={run.url} target="_blank" rel="noopener">{run.name}</a>
            <small class="muted">{relative(run.created_at, now())}</small>
          </li>
        {/each}
      </ul>
    </section>
  {/if}

  <section class="card">
    <header class="card-head">
      <h2>{m.ci_per_day()}</h2>
      <ul class="legend">
        <li><span class="swatch ok"></span>{m.ci_legend_runs()}</li>
        <li><span class="swatch failed"></span>{m.ci_legend_failed()}</li>
      </ul>
    </header>
    <svg class="days" viewBox="0 0 {ci.per_day.length * 12} 80" preserveAspectRatio="none" role="img" aria-label={m.ci_per_day()}>
      {#each ci.per_day as entry, index (entry.date)}
        {@const total = Math.round((entry.runs / busiest) * 76)}
        {@const failed = Math.round((entry.failures / busiest) * 76)}
        <g>
          <title>{day(entry.date + "T12:00:00Z")}: {m.ci_day_tooltip({ runs: entry.runs, failures: entry.failures })}</title>
          <rect class="hit" x={index * 12} y="0" width="12" height="80" />
          {#if total - failed > 0}<rect class="ok" x={index * 12 + 1} y={80 - total} width="10" height={total - failed} rx="2" />{/if}
          {#if failed > 0}<rect class="failed" x={index * 12 + 1} y={80 - failed} width="10" height={Math.max(failed - 1, 1)} rx="2" />{/if}
        </g>
      {/each}
    </svg>
    <div class="axis"><small class="muted">{day(ci.per_day[0]!.date + "T12:00:00Z")}</small><small class="muted">{m.ci_today()}</small></div>
  </section>

  <div class="toolbar">
    <label class="search">
      <span class="sr-only">{m.search_label()}</span>
      <input type="search" placeholder={m.ci_search_placeholder()} bind:value={search} />
    </label>
  </div>
  {#if ci.workflows.length === 0}
    <p class="muted">{m.ci_empty()}</p>
  {:else}
    <div class="table-scroll">
      <table class="grid workflows">
        <thead>
          <tr>
            <th scope="col">{m.col_workflow()}</th>
            <th scope="col">{m.col_recent()}</th>
            <th scope="col" class="num">{m.col_success_7d()}</th>
            <th scope="col" class="num hide-narrow">{m.col_success_30d()}</th>
            <th scope="col" class="num">{m.col_p50()}</th>
            <th scope="col" class="num hide-narrow">{m.col_p95()}</th>
            <th scope="col" class="num hide-narrow">{m.col_queue()}</th>
          </tr>
        </thead>
        <tbody>
          {#each shown as flow (flow.repo + flow.url + flow.name)}
            <tr>
              <th scope="row">
                <span class="title">
                  <span class="muted">{flow.repo}</span>
                  <a href={flow.url} target="_blank" rel="noopener">{flow.name}</a>
                  {#if flow.scheduled}<span class="tag">{m.tag_scheduled()}</span>{/if}
                  {#if flow.state && flow.state !== "active"}<span class="badge fail small">{m.tag_disabled()}</span>{/if}
                </span>
                <small class="muted">{m.ci_runs_count({ count: flow.runs })}</small>
              </th>
              <td>{@render strip(flow.recent)}</td>
              <td class="num"><span class="rate {rateTone(flow.success_7d)}">{percent(flow.success_7d)}</span></td>
              <td class="num hide-narrow">{percent(flow.success_30d)}</td>
              <td class="num">{duration(flow.p50)}</td>
              <td class="num hide-narrow">{duration(flow.p95)}</td>
              <td class="num hide-narrow">{duration(flow.queue_p50)}</td>
            </tr>
          {:else}
            <tr><td colspan="7" class="muted">{m.repos_none_match()}</td></tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}

  <div class="two">
    <section class="card">
      <h2>{m.ci_slowest()}</h2>
      {#if ci.slowest_jobs.length}
        <table class="grid">
          <tbody>
            {#each ci.slowest_jobs as job (job.repo + job.workflow + job.job)}
              <tr>
                <th scope="row"><span class="muted">{job.repo} · {job.workflow}</span><br />{job.job}</th>
                <td class="num">{duration(job.p50)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      {:else}
        <p class="muted">{m.ci_no_jobs()}</p>
      {/if}
    </section>
    <section class="card">
      <h2>{m.ci_runners()}</h2>
      {#if ci.runners.length}
        <ul class="bars">
          {#each ci.runners as use (use.runner)}
            <li>
              <span class="label">{use.runner}</span>
              <span class="bar"><span style="width: {(use.minutes / mostMinutes) * 100}%"></span></span>
              <span class="value">{m.ci_minutes({ minutes: Math.round(use.minutes) })}</span>
            </li>
          {/each}
        </ul>
        <small class="muted">{m.ci_runners_help()}</small>
      {:else}
        <p class="muted">{m.ci_no_jobs()}</p>
      {/if}
    </section>
  </div>
{:else if !error}
  <p class="muted">{m.loading()}</p>
{/if}

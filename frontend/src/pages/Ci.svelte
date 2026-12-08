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
  import { keepFresh } from "../lib/refresh";
  import Lock from "@lucide/svelte/icons/lock";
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

  /** Read the page, again whenever forks are hidden or shown: the server leaves them out of
   * the summary, the charts and the tables alike. */
  function load(includeForks: boolean): Promise<void> {
    return api.ci(includeForks).then(
      (loaded) => {
        ci = loaded;
      },
      (failure) => {
        error = errorMessage(failure);
      },
    );
  }
  $effect(() => {
    const includeForks = !preferences.hideForks;
    void load(includeForks);
    return keepFresh(() => load(includeForks));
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
    {#if ci.per_day.length}
      <div class="axis"><small class="muted">{day(ci.per_day[0]!.date + "T12:00:00Z")}</small><small class="muted">{m.ci_today()}</small></div>
    {/if}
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

  {#if ci.schedules.length}
    <section class="card">
      <h2>{m.ci_schedules()}</h2>
      <p class="muted help">{m.ci_schedules_help()}</p>
      <div class="table-scroll">
        <table class="grid schedules">
          <thead>
            <tr>
              <th scope="col">{m.col_workflow()}</th>
              <th scope="col" class="hide-narrow">{m.col_schedule()}</th>
              <th scope="col">{m.col_last_run()}</th>
              <th scope="col" class="hide-narrow">{m.col_next_run()}</th>
            </tr>
          </thead>
          <tbody>
            {#each ci.schedules as item (item.url + item.repo)}
              {@const tone = item.last_status ? runTone({ status: item.last_status, conclusion: item.last_conclusion }) : "none"}
              <tr>
                <th scope="row">
                  <span class="title">
                    <span class="muted">{item.repo}</span>
                    <a href={item.url} target="_blank" rel="noopener">{item.name}</a>
                    {#if item.state !== "active"}<span class="badge fail small">{m.tag_disabled()}</span>{/if}
                    {#if item.failing}<span class="badge fail small">{m.schedule_failing({ count: item.failing })}</span>{/if}
                    {#if item.overdue}<span class="badge fail small">{m.schedule_overdue()}</span>{/if}
                  </span>
                </th>
                <td class="hide-narrow"><code>{item.crons.join(", ")}</code></td>
                <td class="nowrap">
                  {#if item.last_at && item.last_url}
                    <a href={item.last_url} target="_blank" rel="noopener" title={moment(item.last_at)}>
                      <span class="dot {tone}" aria-hidden="true"></span>{relative(item.last_at, now())}
                    </a>
                    <small class="muted">{toneWord[tone]()}</small>
                  {:else}
                    <span class="muted">{m.schedule_no_runs()}</span>
                  {/if}
                </td>
                <td class="nowrap hide-narrow">
                  {#if item.next_at}<span title={moment(item.next_at)}>{relative(item.next_at, now())}</span>{:else}<span class="muted">–</span>{/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </section>
  {/if}

  <div class="two">
    <section class="card">
      <h2>{m.ci_slowest()}</h2>
      <p class="muted help">{m.ci_slowest_help()}</p>
      {#if ci.slowest_jobs.length}
        <table class="grid">
          <tbody>
            {#each ci.slowest_jobs as job (job.repo + job.workflow + job.job)}
              <tr>
                <th scope="row">
                  <span class="muted">{job.repo} · {job.workflow}</span>
                  {#if job.private}<span class="tag private" title={m.tag_private_help()}><Lock size={11} aria-hidden="true" />{m.tag_private()}</span>{/if}
                  <br />{job.job}
                </th>
                <td class="num">
                  {duration(job.p50)}<br /><small class="muted">{m.ci_runs_count_short({ count: job.runs })}</small>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      {:else}
        <p class="muted">{m.ci_no_jobs()}</p>
      {/if}
    </section>
    <section class="card usage">
      <h2>{m.usage_title()}</h2>
      {#if ci.usage}
        {@const usage = ci.usage}
        {@const used = usage.billable / usage.included_minutes}
        {@const heading = usage.forecast / usage.included_minutes}
        {@const tone = usage.net > 0 || used > 1 ? "fail" : heading > 1 ? "running" : "pass"}
        <p class="usage-headline">
          <strong>{Math.round(usage.billable)}</strong>
          <span class="muted">{m.usage_of_included({ included: usage.included_minutes })}</span>
          <span class="badge {tone}">
            {tone === "fail" ? m.usage_over() : tone === "running" ? m.usage_heading_over() : m.usage_within()}
          </span>
        </p>
        <div
          class="meter"
          role="meter"
          aria-valuemin="0"
          aria-valuemax={usage.included_minutes}
          aria-valuenow={Math.round(usage.billable)}
          aria-label={m.usage_meter()}
        >
          <span class="used {tone}" style="width: {Math.min(used, 1) * 100}%"></span>
          <span class="forecast" style="left: {Math.min(heading, 1) * 100}%" title={m.usage_forecast({ minutes: Math.round(usage.forecast) })}></span>
        </div>
        <p class="muted small">
          {m.usage_forecast_line({ minutes: Math.round(usage.forecast), day: Math.floor(usage.days_elapsed), days: usage.days_in_month })}
        </p>
        <table class="grid">
          <thead>
            <tr>
              <th scope="col">{m.usage_runner()}</th>
              <th scope="col" class="num">{m.usage_minutes()}</th>
              <th scope="col" class="num">{m.usage_billable()}</th>
            </tr>
          </thead>
          <tbody>
            {#each usage.runners as runner (runner.sku)}
              <tr>
                <th scope="row">{runner.sku.replace(/^Actions /, "")}</th>
                <td class="num">{Math.round(runner.minutes)}</td>
                <td class="num">{Math.round(runner.billable)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
        <dl class="facts compact">
          <div><dt>{m.usage_public()}</dt><dd>{m.ci_minutes({ minutes: Math.round(usage.public_minutes) })}</dd></div>
          <div>
            <dt>{m.usage_storage()}</dt>
            <dd class:over={usage.storage_gb > usage.included_storage_gb}>
              {m.usage_storage_value({ used: Math.round(usage.storage_gb * 1000), included: Math.round(usage.included_storage_gb * 1000) })}
            </dd>
          </div>
          <div><dt>{m.usage_charged()}</dt><dd class:over={usage.net > 0}>${usage.net.toFixed(2)}</dd></div>
        </dl>
        <small class="muted">{m.usage_help()}</small>
      {:else}
        <p class="muted">{m.usage_unread()}</p>
      {/if}
    </section>
  </div>
{:else if !error}
  <p class="muted">{m.loading()}</p>
{/if}

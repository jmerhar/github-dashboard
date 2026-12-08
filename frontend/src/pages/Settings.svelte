<script lang="ts" module>
  import { m } from "../paraglide/messages.js";

  type Words = Record<string, ((inputs?: Record<string, unknown>) => string) | undefined>;

  /** A message by its key, or `fallback` when the catalogue has none. */
  export function word(key: string, fallback: string): string {
    const message = (m as unknown as Words)[key];
    return message ? message() : fallback;
  }

  /** A feature's name: `page.repos` is the message `feature_page_repos`. */
  export const featureName = (key: string): string => word(`feature_${key.replaceAll(".", "_")}`, key);
  /** What a feature does, or nothing when the catalogue says nothing. */
  export const featureHelp = (key: string): string => word(`feature_${key.replaceAll(".", "_")}_help`, "");
</script>

<script lang="ts">
  import { onMount } from "svelte";
  import type { Api, Feature, Status } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { day, moment, relative } from "../lib/format";
  import { keepFresh } from "../lib/refresh";

  let {
    api,
    now = () => Date.now(),
    settle = 3000,
    onFeatures = () => undefined,
  }: {
    api: Api;
    now?: () => number;
    /** How long to give the jobs after a refresh before reading the status again, in ms. */
    settle?: number;
    /** Told the switches whenever one changes, so the navigation can follow. */
    onFeatures?: (features: Feature[]) => void;
  } = $props();

  let status = $state<Status | null>(null);
  let features = $state<Feature[]>([]);
  let error = $state("");
  let refreshing = $state(false);
  let saved = $state("");

  const kinds: ["page" | "rule" | "notification", () => string][] = [
    ["page", m.features_pages],
    ["rule", m.features_rules],
    ["notification", m.features_notifications],
  ];

  async function load(): Promise<void> {
    try {
      [status, features] = await Promise.all([api.status(), api.features()]);
    } catch (failure) {
      error = errorMessage(failure);
    }
  }

  /** Ask for every job to run now, then read the status again once they have had time to. */
  async function refresh(): Promise<void> {
    refreshing = true;
    error = "";
    try {
      await api.refresh();
      await new Promise((done) => setTimeout(done, settle));
      status = await api.status();
    } catch (failure) {
      error = errorMessage(failure);
    } finally {
      refreshing = false;
    }
  }

  async function save(feature: Feature, enabled: boolean, params: Feature["params"]): Promise<void> {
    error = "";
    saved = "";
    try {
      const changed = await api.updateFeature(feature.key, { enabled, params });
      features = features.map((other) => (other.key === changed.key ? changed : other));
      onFeatures(features);
      saved = feature.key;
    } catch (failure) {
      error = errorMessage(failure);
    }
  }

  /** The largest a number threshold may be, as the API allows. */
  const MAX_NUMBER = 100_000;

  /**
   * Save a threshold, typed like its default: a whole number from 1 to 100,000, a yes or no, or
   * text. A number left empty or out of range is refused rather than saved as 0.
   */
  function setParam(feature: Feature, name: string, raw: string | boolean): void {
    const kind = typeof feature.defaults[name];
    let value: string | number | boolean = raw;
    if (kind === "number") {
      value = String(raw).trim() === "" ? NaN : Number(raw);
      if (!Number.isInteger(value) || value < 1 || value > MAX_NUMBER) {
        error = m.error_invalid();
        return;
      }
    } else if (kind === "string") {
      value = String(raw).trim();
    }
    void save(feature, feature.enabled, { ...feature.params, [name]: value });
  }

  onMount(() => {
    void load();
    // Only the status is read again: re-reading the switches could undo an edit under way.
    return keepFresh(async () => {
      try {
        status = await api.status();
      } catch (failure) {
        error = errorMessage(failure);
      }
    });
  });
</script>

<h1>{m.settings_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}

{#if status}
  <section class="card">
    <header class="card-head">
      <h2>{m.status_title()}</h2>
      <button type="button" onclick={refresh} disabled={refreshing} title={m.refresh_help()}>
        {refreshing ? m.refreshing() : m.refresh()}
      </button>
    </header>
    {#if !status.configured}
      <p role="status" class="notice fail">{m.status_unconfigured()}</p>
    {/if}
    <dl class="facts">
      <div><dt>{m.status_owner()}</dt><dd>{status.owner ?? "–"}</dd></div>
      <div><dt>{m.status_collector()}</dt><dd>{status.collector_enabled ? m.on() : m.off()}</dd></div>
      <div>
        <dt>{m.status_token_expiry()}</dt>
        <dd>{status.token_expires_at ? day(status.token_expires_at) : m.status_never()}</dd>
      </div>
      <div><dt>{m.status_packages()}</dt><dd>{status.packages_token ? m.status_set() : m.status_not_set()}</dd></div>
      <div><dt>{m.status_heartbeat()}</dt><dd>{status.heartbeat ? m.status_set() : m.status_not_set()}</dd></div>
      {#each status.rate as rate (rate.resource)}
        <div>
          <dt>{m.status_rate({ resource: rate.resource })}</dt>
          <dd>
            {m.status_rate_left({ remaining: rate.remaining, limit: rate.limit })}
            <small class="muted">{m.status_rate_reset({ reset: moment(rate.reset) })}</small>
          </dd>
        </div>
      {/each}
    </dl>
    <div class="table-scroll">
      <table class="grid jobs">
        <thead>
          <tr>
            <th scope="col">{m.job_name()}</th>
            <th scope="col">{m.job_last_success()}</th>
            <th scope="col">{m.job_state()}</th>
          </tr>
        </thead>
        <tbody>
          {#each status.jobs as job (job.name)}
            <tr>
              <th scope="row">
                <code>{job.name}</code>
                {#if !job.needed}<span class="tag">{m.job_skipped()}</span>{/if}
              </th>
              <td class="nowrap">
                {#if job.last_success_at}
                  <span title={moment(job.last_success_at)}>{relative(job.last_success_at, now())}</span>
                {:else}
                  <span class="muted">{m.job_never()}</span>
                {/if}
              </td>
              <td>
                {#if job.failures > 0 && job.last_error_at}
                  <span class="badge fail">{m.job_failures({ count: job.failures })}</span>
                  <small class="error-text">{job.last_error}</small>
                {:else if job.last_success_at}
                  <span class="badge pass">{m.job_ok()}</span>
                {:else}
                  <span class="muted">–</span>
                {/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>

  <section class="card">
    <h2>{m.webhook_title()}</h2>
    {#if !status.webhook.configured}
      <p class="muted">{m.webhook_unconfigured()}</p>
    {:else}
      {@const hook = status.webhook}
      <dl class="facts">
        <div>
          <dt>{m.webhook_state()}</dt>
          <dd>
            {#if hook.live}
              <span class="badge pass">{m.webhook_live()}</span>
              <small class="muted">{m.webhook_live_help()}</small>
            {:else}
              <span class="badge fail">{m.webhook_silent()}</span>
            {/if}
          </dd>
        </div>
        <div>
          <dt>{m.webhook_last()}</dt>
          <dd>
            {#if hook.last_at}
              <code>{hook.last_event}</code>
              <span title={moment(hook.last_at)}>{relative(hook.last_at, now())}</span>
              <small class="muted">{word(`webhook_outcome_${hook.last_outcome}`, hook.last_outcome ?? "")}</small>
            {:else}
              <span class="muted">{m.job_never()}</span>
            {/if}
          </dd>
        </div>
        <div>
          <dt>{m.webhook_day()}</dt>
          <dd>
            {#each hook.events as item (item.event)}
              <span class="tag"><code>{item.event}</code> × {item.count}</span>
            {:else}
              <span class="muted">{m.webhook_none()}</span>
            {/each}
          </dd>
        </div>
        <div><dt>{m.webhook_refused()}</dt><dd>{hook.refused}</dd></div>
      </dl>
    {/if}
  </section>
{/if}

{#each kinds as [kind, heading] (kind)}
  {@const group = features.filter((feature) => feature.kind === kind)}
  {#if group.length}
    <section class="card">
      <h2>{heading()}</h2>
      <ul class="features">
        {#each group as feature (feature.key)}
          <li>
            <label class="switch">
              <input
                type="checkbox"
                checked={feature.enabled}
                onchange={(event) => save(feature, event.currentTarget.checked, feature.params)}
              />
              <span>
                <strong>{featureName(feature.key)}</strong>
                {#if featureHelp(feature.key)}<small>{featureHelp(feature.key)}</small>{/if}
              </span>
            </label>
            {#each Object.entries(feature.params) as [name, value] (name)}
              <label class="param">
                {#if typeof value === "boolean"}
                  <input
                    type="checkbox"
                    checked={value}
                    onchange={(event) => setParam(feature, name, event.currentTarget.checked)}
                  />
                  {word(`param_${name}`, name)}
                {:else}
                  {word(`param_${name}`, name)}
                  <input
                    type={typeof value === "number" ? "number" : "text"}
                    min={typeof value === "number" ? 1 : undefined}
                    max={typeof value === "number" ? MAX_NUMBER : undefined}
                    class={typeof value === "string" ? "text" : undefined}
                    {value}
                    onchange={(event) => setParam(feature, name, event.currentTarget.value)}
                  />
                {/if}
              </label>
            {/each}
            {#if saved === feature.key}<small role="status">{m.account_saved()}</small>{/if}
          </li>
        {/each}
      </ul>
    </section>
  {/if}
{/each}

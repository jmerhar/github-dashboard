<script lang="ts">
  import { onMount } from "svelte";
  import type { Api, Pull } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import ForkToggle from "../lib/ForkToggle.svelte";
  import { moment, relative } from "../lib/format";
  import { withoutHiddenForks } from "../lib/preferences.svelte";
  import { m } from "../paraglide/messages.js";
  import { ciTone } from "./Repos.svelte";

  let { api, now = () => Date.now() }: { api: Api; now?: () => number } = $props();

  let pulls = $state<Pull[] | null>(null);
  let error = $state("");

  const groups: [string, () => string][] = [
    ["review", m.pulls_review],
    ["mine", m.pulls_mine],
    ["dependabot", m.pulls_dependabot],
    ["bot", m.pulls_bots],
  ];
  const checkLabel = { pass: m.ci_pass, fail: m.ci_fail, running: m.ci_running, none: m.ci_none };
  /** What the daily merge job does with each Dependabot pull request, and its colour. */
  const verdicts: Record<string, [() => string, string]> = {
    merge: [m.verdict_merge, "pass"],
    pending: [m.verdict_pending, "running"],
    failing: [m.verdict_failing, "fail"],
    majors: [m.verdict_majors, "none"],
    held: [m.verdict_held, "none"],
    no_checks: [m.verdict_no_checks, "fail"],
  };

  onMount(async () => {
    try {
      pulls = await api.pulls();
    } catch (failure) {
      error = errorMessage(failure);
    }
  });
</script>

<h1>{m.pulls_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}
{#if pulls}
  <div class="toolbar"><ForkToggle /></div>
  {#if withoutHiddenForks(pulls).length === 0}
    <p class="muted">{m.pulls_none()}</p>
  {/if}
  {#each groups as [group, heading] (group)}
    {@const shown = withoutHiddenForks(pulls).filter((pull) => pull.group === group)}
    {#if shown.length}
      <section class="pulls">
        <h2>{heading()} <span class="count">{shown.length}</span></h2>
        <div class="table-scroll">
          <table class="grid">
            <thead>
              <tr>
                <th scope="col">{m.col_pull()}</th>
                <th scope="col">{m.col_ci()}</th>
                {#if group === "dependabot"}<th scope="col">{m.col_verdict()}</th>{/if}
                <th scope="col">{m.col_opened()}</th>
              </tr>
            </thead>
            <tbody>
              {#each shown as pull (`${pull.repo}#${pull.number}`)}
                {@const tone = ciTone(pull.check_state)}
                <tr>
                  <th scope="row" class="pull">
                    <span class="title">
                      <span class="muted">{pull.repo}</span>
                      <a href={pull.url} target="_blank" rel="noopener">#{pull.number} {pull.title}</a>
                      {#if pull.draft}<span class="tag">{m.tag_draft()}</span>{/if}
                    </span>
                    {#if group !== "dependabot" && group !== "mine"}<small class="muted">{m.pull_by({ author: pull.author ?? "?" })}</small>{/if}
                  </th>
                  <td><span class="badge {tone}">{checkLabel[tone]()}</span></td>
                  {#if group === "dependabot"}
                    {@const [label, colour] = verdicts[pull.verdict ?? "merge"]!}
                    <td><span class="badge {colour}">{label()}</span></td>
                  {/if}
                  <td class="nowrap"><span title={moment(pull.created_at)}>{relative(pull.created_at, now())}</span></td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      </section>
    {/if}
  {/each}
{:else if !error}
  <p class="muted">{m.loading()}</p>
{/if}

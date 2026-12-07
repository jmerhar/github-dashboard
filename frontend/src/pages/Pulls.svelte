<script lang="ts" module>
  import type { Pull } from "../lib/api";

  /** Who opened a pull request, as the page labels it. */
  export function authorKind(pull: Pick<Pull, "group">): "dependabot" | "you" | "bot" | "person" {
    if (pull.group === "dependabot") return "dependabot";
    if (pull.group === "mine" || pull.group === "elsewhere") return "you";
    return pull.group === "bot" ? "bot" : "person";
  }
</script>

<script lang="ts">
  import Bot from "@lucide/svelte/icons/bot";
  import User from "@lucide/svelte/icons/user";
  import { onMount } from "svelte";
  import type { Api } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { moment, relative } from "../lib/format";
  import { withoutHiddenForks } from "../lib/preferences.svelte";
  import { keepFresh } from "../lib/refresh";
  import { m } from "../paraglide/messages.js";
  import { ciTone } from "./Repos.svelte";

  let { api, now = () => Date.now() }: { api: Api; now?: () => number } = $props();

  let pulls = $state<Pull[] | null>(null);
  let error = $state("");

  /** The sections, in the order the API sorts them: what waits on the owner first. */
  const sections: [string, () => string, () => string][] = [
    ["attention", m.pulls_attention, m.pulls_attention_help],
    ["waiting", m.pulls_waiting, m.pulls_waiting_help],
    ["automatic", m.pulls_automatic, m.pulls_automatic_help],
  ];
  const checkLabel = { pass: m.ci_pass, fail: m.ci_fail, running: m.ci_running, none: m.ci_none };
  /** Why each pull request is where it is, and how loudly to say it. */
  const reasons: Record<string, [() => string, string]> = {
    review: [m.reason_review, "running"],
    ready: [m.reason_ready, "running"],
    fix_checks: [m.reason_fix_checks, "fail"],
    migrate: [m.reason_migrate, "running"],
    no_checks: [m.reason_no_checks, "fail"],
    checks_running: [m.reason_checks_running, "none"],
    draft: [m.reason_draft, "none"],
    held: [m.reason_held, "none"],
    fork: [m.reason_fork, "none"],
    auto_merge: [m.reason_auto_merge, "pass"],
    changes_requested: [m.reason_changes_requested, "running"],
    approved: [m.reason_approved, "pass"],
    awaiting_review: [m.reason_awaiting_review, "none"],
  };

  async function load(): Promise<void> {
    try {
      pulls = await api.pulls();
    } catch (failure) {
      error = errorMessage(failure);
    }
  }

  onMount(() => {
    void load();
    return keepFresh(load);
  });
</script>

<h1>{m.pulls_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}
{#if pulls}
  {@const shown = withoutHiddenForks(pulls)}
  {#if shown.length === 0}
    <p class="muted">{m.pulls_none()}</p>
  {/if}
  {#each sections as [action, heading, help] (action)}
    {@const group = shown.filter((pull) => pull.action === action)}
    {#if group.length}
      <section class="pulls {action}">
        <h2>{heading()} <span class="count">{group.length}</span></h2>
        <p class="muted help">{help()}</p>
        <div class="table-scroll">
          <table class="grid">
            <thead>
              <tr>
                <th scope="col">{m.col_repo()}</th>
                <th scope="col">{m.col_pull()}</th>
                <th scope="col">{m.col_author()}</th>
                <th scope="col">{m.col_ci()}</th>
                <th scope="col">{m.col_why()}</th>
                <th scope="col">{m.col_opened()}</th>
              </tr>
            </thead>
            <tbody>
              {#each group as pull (`${pull.repo}#${pull.number}`)}
                {@const tone = ciTone(pull.check_state)}
                {@const [why, whyTone] = reasons[pull.reason] ?? [() => pull.reason, "none"]}
                {@const kind = authorKind(pull)}
                <tr>
                  <td class="repo-cell">
                    <span class="repo-name">{pull.repo}</span>
                    {#if pull.fork}<span class="tag">{m.tag_fork()}</span>{/if}
                    {#if pull.group === "elsewhere"}<span class="tag" title={m.tag_elsewhere_help()}>{m.tag_elsewhere()}</span>{/if}
                  </td>
                  <th scope="row" class="pull">
                    <a href={pull.url} target="_blank" rel="noopener">
                      <span class="number">#{pull.number}</span>
                      {pull.title}
                    </a>
                    {#if pull.draft}<span class="tag">{m.tag_draft()}</span>{/if}
                  </th>
                  <td>
                    <span class="author {kind}">
                      {#if kind === "dependabot" || kind === "bot"}<Bot size={13} aria-hidden="true" />{:else}<User size={13} aria-hidden="true" />{/if}
                      {kind === "dependabot" ? m.author_dependabot() : kind === "you" ? m.author_you() : (pull.author ?? "?")}
                    </span>
                  </td>
                  <td><span class="badge {tone}">{checkLabel[tone]()}</span></td>
                  <td><span class="badge {whyTone}">{why()}</span></td>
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

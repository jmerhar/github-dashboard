/** A fake API for the interface's tests: the real client, over a fetch that answers from a table. */

import type { Authenticator } from "@jmerhar/jigkit/passkeys";
import { vi } from "vitest";
import { Api, type Feature, type FindingItem, type Me, type Pull, type Repo, type Status } from "./lib/api";

/** An answer: a body for 200, or a status with a body (a code for a refusal), or a function. */
export type Answer = unknown | { status: number; body?: unknown } | ((body: unknown) => unknown);

/** A refusal with the API's code. */
export const refuse = (status: number, detail: string) => ({ status, body: { detail } });

export const ME: Me = { id: 1, name: "Ana", login: "ana", notifications: true };

/** The feature switches as a new installation has them. */
export const FEATURES: Feature[] = [
  { key: "page.repos", kind: "page", enabled: true, default: true, params: {}, defaults: {} },
];

/** The collector's status on a configured installation whose jobs have all run. */
export const STATUS: Status = {
  owner: "octo",
  configured: true,
  packages_token: true,
  heartbeat: false,
  collector_enabled: true,
  token_expires_at: null,
  rate: [{ resource: "graphql", limit: 5000, remaining: 4950, reset: "2026-12-07T19:00:00Z" }],
  jobs: [
    {
      name: "repos",
      every: 600,
      needed: true,
      last_started_at: "2026-12-07T17:55:00Z",
      last_success_at: "2026-12-07T17:55:02Z",
      last_error_at: null,
      last_error: null,
      failures: 0,
    },
    {
      name: "snapshot",
      every: 900,
      needed: true,
      last_started_at: null,
      last_success_at: null,
      last_error_at: null,
      last_error: null,
      failures: 0,
    },
  ],
  webhook: {
    configured: false,
    live: false,
    last_at: null,
    last_event: null,
    last_outcome: null,
    events: [],
    refused: 0,
  },
};

/** A repository as the API lists it: public, green, pushed recently, with no pull requests. */
export function repo(name: string, changes: Partial<Repo> = {}): Repo {
  return {
    name,
    url: `https://github.test/octo/${name}`,
    description: `The ${name} project`,
    private: false,
    fork: false,
    archived: false,
    parent: null,
    language: "Python",
    stars: 1,
    open_issues: 0,
    created_at: "2025-01-10T09:00:00Z",
    pushed_at: "2026-12-01T12:00:00Z",
    default_branch: "main",
    head_sha: "a".repeat(40),
    head_at: "2026-12-01T11:59:00Z",
    ci_state: "SUCCESS",
    release_tag: "v1.0.0",
    release_at: "2026-11-01T08:00:00Z",
    pulls: { dependabot: 0, mine: 0, others: 0 },
    alerts_pause_at: "2027-12-01T12:00:00Z",
    ...changes,
  };
}

/** Every page switched on, as on a new installation. */
export const ALL_PAGES: Feature[] = ["page.attention", "page.repos", "page.pulls"].map((key) => ({
  key,
  kind: "page",
  enabled: true,
  default: true,
  params: {},
  defaults: {},
}));

/** A finding as the API lists it: an open warning for a repository, first seen this morning. */
export function finding(id: number, changes: Partial<FindingItem> = {}): FindingItem {
  return {
    id,
    rule: "rule.ci_failing",
    repo: "app",
    severity: "warn",
    title: `Finding ${id}`,
    detail: "",
    url: null,
    first_seen_at: "2026-12-07T09:00:00Z",
    last_seen_at: "2026-12-07T11:55:00Z",
    resolved_at: null,
    snoozed_until: null,
    acknowledged_at: null,
    fork: false,
    category: "ci",
    ...changes,
  };
}

/** An open pull request as the API lists it: Dependabot's, green, opened a day ago. */
export function pull(number: number, changes: Partial<Pull> = {}): Pull {
  return {
    repo: "app",
    number,
    title: `Bump something ${number}`,
    url: `https://github.test/octo/app/pull/${number}`,
    author: "dependabot",
    draft: false,
    labels: [],
    check_state: "SUCCESS",
    created_at: "2026-12-06T12:00:00Z",
    updated_at: "2026-12-06T12:00:00Z",
    group: "dependabot",
    verdict: "merge",
    action: "automatic",
    reason: "auto_merge",
    fork: false,
    ...changes,
  };
}

/** What every page of a logged-in app asks for first, answered with a fresh installation. */
export const READY = { "GET /setup": { required: false }, "GET /features": FEATURES, "GET /repos": [] };

/** An Api whose requests are answered from `answers`, keyed "METHOD /path", and recorded. */
export function fakeApi(answers: Record<string, Answer>) {
  const calls: { method: string; path: string; query: string; body: unknown }[] = [];
  const fetcher = vi.fn(async (url: RequestInfo | URL, init?: RequestInit) => {
    const [path, query = ""] = String(url).replace(/^\/api/, "").split("?") as [string, string?];
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    calls.push({ method, path, query, body });
    let answer = answers[`${method} ${path}`];
    if (typeof answer === "function") answer = (answer as (body: unknown) => unknown)(body);
    if (answer === undefined) return new Response(null, { status: 204 });
    const { status, body: payload } =
      answer && typeof answer === "object" && "status" in answer
        ? (answer as { status: number; body?: unknown })
        : { status: 200, body: answer };
    return new Response(payload === undefined ? null : JSON.stringify(payload), { status });
  });
  return { api: new Api("/api", fetcher as unknown as typeof fetch), calls };
}

/** An authenticator that answers at once, with the given abilities. */
export function fakeAuthenticator(overrides: Partial<Authenticator> = {}): Authenticator {
  return {
    supported: () => true,
    autofill: async () => false,
    builtIn: async () => false,
    register: vi.fn(async () => ({ made: true })),
    authenticate: vi.fn(async () => ({ pressed: true })),
    cancel: vi.fn(),
    ...overrides,
  };
}

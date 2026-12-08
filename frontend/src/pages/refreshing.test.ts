import { render, screen, waitFor } from "@testing-library/svelte";
import { describe, expect, it, vi } from "vitest";
import { FEATURES, ME, STATUS, fakeApi, fakeAuthenticator, finding, pull, repo } from "../testing";

// Each page hands its reload to keepFresh; these tests run those reloads themselves.
const reloads: (() => unknown)[] = [];
vi.mock("../lib/refresh", () => ({
  REFRESH_MS: 60_000,
  keepFresh: (load: () => unknown) => {
    reloads.push(load);
    return () => undefined;
  },
}));

const { default: Repos } = await import("./Repos.svelte");
const { default: Pulls } = await import("./Pulls.svelte");
const { default: Attention } = await import("./Attention.svelte");
const { default: Settings } = await import("./Settings.svelte");
const { default: Ci } = await import("./Ci.svelte");
const { default: App } = await import("../App.svelte");

async function reloadsAgain(component: unknown, props: Record<string, unknown>, path: string) {
  reloads.length = 0;
  const { api, calls } = props.api as ReturnType<typeof fakeApi>;
  render(component as never, { ...props, api } as never);
  const reads = () => calls.filter((call) => call.path === path).length;
  await waitFor(() => expect(reads()).toBeGreaterThan(0));
  const before = reads();
  for (const reload of reloads) await reload();
  await waitFor(() => expect(reads()).toBeGreaterThan(before));
}

describe("pages keep themselves current", () => {
  it("reads the repositories, pull requests, findings and CI again", async () => {
    await reloadsAgain(Repos, { api: fakeApi({ "GET /repos": [repo("a")] }) }, "/repos");
    await reloadsAgain(Pulls, { api: fakeApi({ "GET /pulls": [pull(1)] }) }, "/pulls");
    const findings = { open: [finding(1)], muted: [], resolved: [] };
    await reloadsAgain(Attention, { api: fakeApi({ "GET /findings": findings }) }, "/findings");
    const ci = { usage: null, summary: { runs_7d: 0, success_7d: null, minutes_7d: 0, running: 0 }, workflows: [], schedules: [], slowest_jobs: [], runners: [], per_day: [], running: [] };
    await reloadsAgain(Ci, { api: fakeApi({ "GET /ci": ci }) }, "/ci");
  });

  it("reads the collector's status again, and says when it cannot", async () => {
    let fail = false;
    const api = fakeApi({
      "GET /status": () => (fail ? { status: 500, body: { detail: "down" } } : STATUS),
      "GET /features": FEATURES,
    });
    await reloadsAgain(Settings, { api }, "/status");
    fail = true;
    for (const reload of reloads) await reload();
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong (down).");
  });

  it("counts the open findings again for the navigation's badge", async () => {
    const pages = [{ ...FEATURES[0]!, key: "page.attention" }];
    const api = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": ME,
      "GET /features": pages,
      "GET /findings": { open: [finding(1)], muted: [], resolved: [] },
    });
    await reloadsAgain(App, { api, authenticator: fakeAuthenticator() }, "/findings");
  });
});

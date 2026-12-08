import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { describe, expect, it, vi } from "vitest";
import type { Feature } from "../lib/api";
import { FEATURES, STATUS, fakeApi, refuse } from "../testing";
import Settings, { featureHelp, featureName, word } from "./Settings.svelte";

const NOW = Date.parse("2026-12-07T18:00:02Z");
const RULE: Feature = { key: "rule.test", kind: "rule", enabled: false, default: false, params: { days: 30 }, defaults: { days: 30 } };

describe("Settings", () => {
  it("shows the collector's state and each job's last run", async () => {
    const status = {
      ...STATUS,
      token_expires_at: "2027-03-01T10:00:00Z",
      jobs: [
        { ...STATUS.jobs[0]!, failures: 2, last_error_at: "2026-12-07T17:59:00Z", last_error: "/graphql: 502" },
        { ...STATUS.jobs[1]!, needed: false },
      ],
    };
    render(Settings, { api: fakeApi({ "GET /status": status, "GET /features": FEATURES }).api, now: () => NOW });

    expect(await screen.findByText("octo")).toBeInTheDocument();
    expect(screen.getByText("1 Mar 2027")).toBeInTheDocument();
    expect(screen.getByText(/4950 of 5000 left/)).toBeInTheDocument();
    const [repos, snapshot] = screen.getAllByRole("row").slice(1) as [HTMLElement, HTMLElement];
    expect(within(repos).getByText("5 minutes ago")).toBeInTheDocument();
    expect(within(repos).getByText("2 failed")).toBeInTheDocument();
    expect(within(repos).getByText("/graphql: 502")).toBeInTheDocument();
    expect(within(snapshot).getByText("not needed")).toBeInTheDocument();
    expect(within(snapshot).getByText("not yet")).toBeInTheDocument();
    expect(screen.getByText(/resets 7 Dec 2026/)).toBeInTheDocument();
  });

  it("says when nothing is configured", async () => {
    const bare = { ...STATUS, owner: null, configured: false, packages_token: false, heartbeat: true, collector_enabled: false, rate: [] };
    render(Settings, { api: fakeApi({ "GET /status": bare, "GET /features": [] }).api });

    expect(await screen.findByRole("status")).toHaveTextContent("GITHUB_OWNER and GITHUB_TOKEN are not set");
    expect(screen.getByText("never")).toBeInTheDocument();
    expect(screen.getByText("off")).toBeInTheDocument();
  });

  it("says when no webhook is set up", async () => {
    render(Settings, { api: fakeApi({ "GET /status": STATUS, "GET /features": FEATURES }).api });
    expect(await screen.findByText(/No webhook is set up/)).toBeInTheDocument();
  });

  it("shows how the webhook's deliveries are arriving", async () => {
    const webhook = {
      configured: true,
      live: true,
      last_at: "2026-12-07T17:59:02Z",
      last_event: "workflow_run",
      last_outcome: "accepted",
      events: [
        { event: "workflow_run", count: 12 },
        { event: "push", count: 3 },
      ],
      refused: 2,
    };
    render(Settings, { api: fakeApi({ "GET /status": { ...STATUS, webhook }, "GET /features": FEATURES }).api, now: () => NOW });

    const card = (await screen.findByRole("heading", { name: "Webhook" })).closest("section")!;
    expect(within(card).getByText("arriving")).toHaveClass("pass");
    expect(within(card).getByText("1 minute ago")).toBeInTheDocument();
    expect(within(card).getByText("refreshed")).toBeInTheDocument();
    expect(within(card).getAllByText("workflow_run")).toHaveLength(2);
    expect(within(card).getByText(/× 12/)).toBeInTheDocument();
    expect(within(card).getByText("2")).toBeInTheDocument();
  });

  it("says when the webhook has delivered nothing", async () => {
    const webhook = { ...STATUS.webhook, configured: true };
    render(Settings, { api: fakeApi({ "GET /status": { ...STATUS, webhook }, "GET /features": FEATURES }).api });

    const card = (await screen.findByRole("heading", { name: "Webhook" })).closest("section")!;
    expect(within(card).getByText("none in the last day")).toHaveClass("fail");
    expect(within(card).getByText("not yet")).toBeInTheDocument();
    expect(within(card).getByText("nothing")).toBeInTheDocument();
  });

  it("marks a job that last succeeded as ok", async () => {
    render(Settings, { api: fakeApi({ "GET /status": STATUS, "GET /features": FEATURES }).api });
    const [repos] = (await screen.findAllByRole("row")).slice(1) as [HTMLElement];
    expect(within(repos).getByText("ok")).toHaveClass("pass");
  });

  it("refreshes, then reads the status again", async () => {
    let refreshed = false;
    const { api, calls } = fakeApi({
      "GET /status": () => (refreshed ? { ...STATUS, owner: "after" } : STATUS),
      "GET /features": FEATURES,
      "POST /status/refresh": () => {
        refreshed = true;
        return undefined;
      },
    });
    render(Settings, { api, settle: 0 });
    await fireEvent.click(await screen.findByRole("button", { name: "Refresh now" }));

    expect(await screen.findByText("after")).toBeInTheDocument();
    expect(calls.filter((call) => call.path === "/status")).toHaveLength(2);
  });

  it("says why a refresh failed", async () => {
    const { api } = fakeApi({ "GET /status": STATUS, "GET /features": FEATURES, "POST /status/refresh": refuse(500, "boom") });
    render(Settings, { api, settle: 0 });
    await fireEvent.click(await screen.findByRole("button", { name: "Refresh now" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong (boom).");
  });

  it("switches a feature and sets its threshold, telling the app", async () => {
    const onFeatures = vi.fn();
    const { api, calls } = fakeApi({
      "GET /status": STATUS,
      "GET /features": [...FEATURES, RULE],
      "PUT /features/rule.test": (body: unknown) => ({ ...RULE, ...(body as object) }),
    });
    render(Settings, { api, onFeatures });

    await fireEvent.click(await screen.findByRole("checkbox", { name: /rule.test/ }));
    await waitFor(() => expect(onFeatures).toHaveBeenCalled());
    expect(calls.at(-1)!.body).toEqual({ enabled: true, params: { days: 30 } });
    expect(screen.getByText("Saved.")).toBeInTheDocument();

    const days = screen.getByLabelText("After (days)");
    for (const bad of ["-1", "0", "2.5", "", "100001"]) {
      await fireEvent.change(days, { target: { value: bad } });
    }
    expect(calls.filter((call) => call.method === "PUT")).toHaveLength(1);
    expect(screen.getByRole("alert")).toHaveTextContent("Some of that is not valid.");
    await fireEvent.change(days, { target: { value: "14" } });
    await waitFor(() => expect(calls.at(-1)!.body).toEqual({ enabled: true, params: { days: 14 } }));
  });

  it("says why loading or saving failed", async () => {
    render(Settings, { api: fakeApi({ "GET /status": refuse(500, "down") }).api });
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong (down).");
    document.body.innerHTML = "";

    const { api } = fakeApi({ "GET /status": STATUS, "GET /features": FEATURES, "PUT /features/page.repos": refuse(422, "invalid") });
    render(Settings, { api });
    await fireEvent.click(await screen.findByRole("checkbox", { name: /Repositories/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Some of that is not valid.");
  });
});

describe("thresholds", () => {
  it("edits a yes or no and a text threshold by their types", async () => {
    const stuck: Feature = {
      key: "rule.dependabot_stuck",
      kind: "rule",
      enabled: true,
      default: true,
      params: { forks: false, no_checks_repos: "" },
      defaults: { forks: false, no_checks_repos: "" },
    };
    const { api, calls } = fakeApi({
      "GET /status": STATUS,
      "GET /features": [stuck],
      "PUT /features/rule.dependabot_stuck": (body: unknown) => ({ ...stuck, ...(body as object) }),
    });
    render(Settings, { api });

    await fireEvent.click(await screen.findByLabelText("Include forks"));
    await waitFor(() => expect(calls.at(-1)!.body).toEqual({ enabled: true, params: { forks: true, no_checks_repos: "" } }));
    const repos = screen.getByLabelText("Repositories without checks (comma-separated)");
    await fireEvent.change(repos, { target: { value: "  site, docs " } });
    await waitFor(() => expect(calls.at(-1)!.body).toEqual({ enabled: true, params: { forks: true, no_checks_repos: "site, docs" } }));
  });
});

describe("names", () => {
  it("come from the catalogue, or fall back to the key", () => {
    expect(featureName("page.repos")).toBe("Repositories");
    expect(featureHelp("page.repos")).toMatch(/Every repository/);
    expect(featureName("rule.unknown")).toBe("rule.unknown");
    expect(featureHelp("rule.unknown")).toBe("");
    expect(word("nope", "fallback")).toBe("fallback");
  });
});

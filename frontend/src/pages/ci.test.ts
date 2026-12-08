import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import type { Ci as CiData } from "../lib/api";
import { setHideForks } from "../lib/preferences.svelte";
import { fakeApi, refuse } from "../testing";
import Ci, { rateTone, runTone } from "./Ci.svelte";

const NOW = Date.parse("2026-12-07T12:00:00Z");
const point = (conclusion: string | null, status = "completed", duration: number | null = 120) => ({
  conclusion,
  status,
  duration,
  created_at: "2026-12-06T10:00:00Z",
  url: `https://github.test/run/${conclusion}${status}`,
});

const DATA: CiData = {
  usage: null,
  summary: { runs_7d: 12, success_7d: 0.75, minutes_7d: 42.4, running: 1 },
  workflows: [
    {
      repo: "app",
      fork: false,
      name: "CI",
      state: "active",
      url: "https://github.test/octo/app/actions/workflows/ci.yml",
      scheduled: false,
      runs: 9,
      success_7d: 0.97,
      success_30d: 0.9,
      p50: 125,
      p95: 3700,
      queue_p50: 8,
      recent: [point("success"), point("failure"), point("cancelled"), point(null, "in_progress", null)],
    },
    {
      repo: "tools",
      fork: true,
      name: "Nightly",
      state: "disabled_inactivity",
      url: "https://github.test/octo/tools/actions",
      scheduled: true,
      runs: 2,
      success_7d: null,
      success_30d: 0.5,
      p50: null,
      p95: null,
      queue_p50: null,
      recent: [point("success")],
    },
  ],
  schedules: [],
  slowest_jobs: [{ repo: "app", private: true, workflow: "CI", job: "test", p50: 300, runs: 9 }],
  runners: [
    { runner: "linux", minutes: 400, jobs: 50 },
    { runner: "macos", minutes: 20, jobs: 2 },
  ],
  per_day: [
    { date: "2026-12-06", runs: 4, failures: 1 },
    { date: "2026-12-07", runs: 0, failures: 0 },
  ],
  running: [{ repo: "app", name: "CI", status: "queued", created_at: "2026-12-07T11:58:00Z", url: "https://github.test/run/q" }],
};

describe("Ci", () => {
  it("sums up CI, what runs now, each workflow, the slowest jobs and the runners", async () => {
    render(Ci, { api: fakeApi({ "GET /ci": DATA }).api, now: () => NOW });

    const stats = await screen.findByRole("list", { name: "At a glance" });
    expect(stats).toHaveTextContent("12runs in 7 days 75%succeeded in 7 days 42runner minutes in 7 days 1running now");
    expect(within(stats).getByText("succeeded in 7 days").closest("li")).toHaveClass("alarm");
    expect(screen.getByRole("heading", { name: "Running now" }).closest("section")).toHaveTextContent("queued");
    expect(screen.getByText("2 minutes ago")).toBeInTheDocument();

    const [ci, nightly] = screen.getAllByRole("row").slice(1, 3) as [HTMLElement, HTMLElement];
    expect(within(ci).getByRole("link", { name: "CI" })).toHaveAttribute("href", "https://github.test/octo/app/actions/workflows/ci.yml");
    expect(within(ci).getByText("97%")).toHaveClass("pass");
    expect(within(ci).getByText("2 min 05 s")).toBeInTheDocument();
    expect(within(ci).getByText("1 h 01 min")).toBeInTheDocument();
    expect(within(ci).getByText("8 s")).toBeInTheDocument();
    expect(within(ci).getByRole("img", { name: "The last 4 runs" }).querySelectorAll("rect")).toHaveLength(4);
    expect(within(nightly).getByText("scheduled")).toBeInTheDocument();
    expect(within(nightly).getByText("disabled")).toBeInTheDocument();
    expect(within(nightly).getAllByText("–").length).toBeGreaterThan(0);

    const slowest = screen.getByRole("heading", { name: "Slowest jobs" }).closest("section")!;
    expect(slowest).toHaveTextContent("test5 min 00 s9 runs");
    expect(within(slowest).getByText("private")).toHaveAttribute("title", expect.stringMatching(/monthly allowance/));
    expect(screen.getByText(/Not read from GitHub's billing yet/)).toBeInTheDocument();
    expect(screen.getByText("today")).toBeInTheDocument();
  });

  it("lists the scheduled workflows with their last run, failures and next due time", async () => {
    const schedule = {
      repo: "tools",
      fork: false,
      name: "Merge",
      url: "https://github.test/octo/tools/actions/workflows/merge.yml",
      state: "active",
      crons: ["17 6 * * *"],
      last_at: "2026-12-06T15:38:00Z",
      last_status: "completed",
      last_conclusion: "failure",
      last_url: "https://github.test/run/merge",
      failing: 3,
      overdue: true,
      next_at: "2026-12-08T06:17:00Z",
    };
    const schedules = [
      schedule,
      { ...schedule, name: "Stale", url: "https://github.test/octo/tools/actions/workflows/stale.yml", state: "disabled_inactivity", last_at: null, last_status: null, last_conclusion: null, last_url: null, failing: 0, overdue: false, next_at: null },
      { ...schedule, name: "Backup", url: "https://github.test/octo/tools/actions/workflows/backup.yml", last_conclusion: "success", failing: 0, overdue: false },
    ];
    render(Ci, { api: fakeApi({ "GET /ci": { ...DATA, schedules } }).api, now: () => NOW });

    const card = (await screen.findByRole("heading", { name: "Scheduled workflows" })).closest("section")!;
    const [merge, stale, backup] = within(card).getAllByRole("row").slice(1) as [HTMLElement, HTMLElement, HTMLElement];
    expect(within(merge).getByText("failed 3 in a row")).toHaveClass("fail");
    expect(within(merge).getByText("overdue")).toBeInTheDocument();
    expect(within(merge).getByText("17 6 * * *")).toBeInTheDocument();
    expect(within(merge).getByRole("link", { name: /20 hours ago/ })).toHaveAttribute("href", "https://github.test/run/merge");
    expect(within(merge).getByText("in 18 hours")).toBeInTheDocument();
    expect(within(stale).getByText("disabled")).toBeInTheDocument();
    expect(within(stale).getByText("none in 30 days")).toBeInTheDocument();
    expect(within(stale).getByText("–")).toBeInTheDocument();
    expect(within(backup).queryByText("overdue")).not.toBeInTheDocument();
    expect(within(backup).getByRole("link", { name: /20 hours ago/ }).querySelector(".dot")).toHaveClass("pass");
  });

  it("finds workflows by name or repository", async () => {
    render(Ci, { api: fakeApi({ "GET /ci": DATA }).api, now: () => NOW });
    await screen.findByRole("list", { name: "At a glance" });

    await fireEvent.input(screen.getByRole("searchbox"), { target: { value: "TOOLS" } });
    const table = screen.getAllByRole("table")[0]!;
    expect(within(table).queryByRole("link", { name: "CI" })).not.toBeInTheDocument();
    expect(within(table).getByRole("link", { name: "Nightly" })).toBeInTheDocument();
    await fireEvent.input(screen.getByRole("searchbox"), { target: { value: "nothing" } });
    expect(screen.getByText("No repository matches.")).toBeInTheDocument();
  });

  it("says when there is nothing yet, and what went wrong", async () => {
    const empty = { ...DATA, workflows: [], slowest_jobs: [], runners: [], running: [], summary: { ...DATA.summary, success_7d: null } };
    render(Ci, { api: fakeApi({ "GET /ci": empty }).api });
    expect(await screen.findByText("No workflow runs in the last 30 days yet.")).toBeInTheDocument();
    expect(screen.getByText("No job timings read yet.")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Running now" })).not.toBeInTheDocument();
    document.body.innerHTML = "";

    render(Ci, { api: fakeApi({ "GET /ci": refuse(500, "boom") }).api });
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong (boom).");
  });

  it("shows a loading line until the data arrives", () => {
    render(Ci, { api: fakeApi({ "GET /ci": DATA }).api });
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });
});

const USAGE = {
  month: "2026-12",
  days_elapsed: 10,
  days_in_month: 31,
  runners: [
    { sku: "Actions Linux", minutes: 900, billable: 400 },
    { sku: "Actions macOS 3-core", minutes: 20, billable: 206.7 },
  ],
  billable: 606.7,
  forecast: 1880.8,
  included_minutes: 2000,
  public_minutes: 500,
  storage_gb: 0.12,
  included_storage_gb: 0.5,
  net: 0,
  gross: 4.5,
};

describe("the month's minutes", () => {
  it("shows the minutes counted against the allowance, the forecast and the charges", async () => {
    render(Ci, { api: fakeApi({ "GET /ci": { ...DATA, usage: USAGE } }).api, now: () => NOW });
    const card = (await screen.findByRole("heading", { name: "Actions minutes this month" })).closest("section")!;

    expect(within(card).getByText("607")).toBeInTheDocument();
    expect(within(card).getByText("within the allowance")).toHaveClass("pass");
    expect(within(card).getByRole("meter", { name: "Minutes used of those included" })).toHaveAttribute("aria-valuenow", "607");
    expect(within(card).getByText(/At this pace, 1881 by the month's end \(day 10 of 31\)/)).toBeInTheDocument();
    expect(within(card).getByRole("rowheader", { name: "macOS 3-core" })).toBeInTheDocument();
    expect(within(card).getByText("120 of 500 MB")).not.toHaveClass("over");
    expect(within(card).getByText("$0.00")).not.toHaveClass("over");
  });

  it("warns when heading over, and says when over or charged", async () => {
    const heading = { ...USAGE, forecast: 2500 };
    const { unmount } = render(Ci, { api: fakeApi({ "GET /ci": { ...DATA, usage: heading } }).api });
    expect(await screen.findByText("heading over")).toHaveClass("running");
    unmount();

    const charged = { ...USAGE, billable: 2100, forecast: 6000, net: 1.25, storage_gb: 0.7 };
    render(Ci, { api: fakeApi({ "GET /ci": { ...DATA, usage: charged } }).api });
    expect(await screen.findByText("over the allowance")).toHaveClass("fail");
    expect(screen.getByText("$1.25")).toHaveClass("over");
    expect(screen.getByText("700 of 500 MB")).toHaveClass("over");
  });
});

describe("hiding forks", () => {
  it("asks for the page without forks, and again when they are shown", async () => {
    const { api, calls } = fakeApi({ "GET /ci": DATA });
    render(Ci, { api, now: () => NOW });
    await screen.findByRole("list", { name: "At a glance" });
    expect(calls.map((call) => call.query)).toEqual([""]);

    setHideForks(true);
    await waitFor(() => expect(calls.map((call) => call.query)).toEqual(["", "include_forks=false"]));
    setHideForks(false);
    await waitFor(() => expect(calls).toHaveLength(3));
    expect(localStorage.getItem("github-dashboard:hide-forks")).toBeNull();
  });
});

describe("tones", () => {
  it("reads each run's outcome and each success share", () => {
    expect(
      [point("success"), point("failure"), point("timed_out"), point("startup_failure"), point("skipped"), point(null, "queued")].map(runTone),
    ).toEqual(["pass", "fail", "fail", "fail", "none", "running"]);
    expect([null, 1, 0.95, 0.9, 0.8, 0.5].map(rateTone)).toEqual(["", "pass", "pass", "running", "running", "fail"]);
  });
});

import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import type { Ci as CiData } from "../lib/api";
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
  slowest_jobs: [{ repo: "app", workflow: "CI", job: "test", p50: 300, runs: 9 }],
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

    expect(screen.getByRole("heading", { name: "Slowest jobs" }).closest("section")).toHaveTextContent("test5 min 00 s");
    const runners = screen.getByRole("heading", { name: "Runner minutes, 30 days" }).closest("section")!;
    expect(runners).toHaveTextContent("linux 400 min");
    expect(screen.getByText("today")).toBeInTheDocument();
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
    expect(screen.getAllByText("No job timings read yet.")).toHaveLength(2);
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

describe("hiding forks", () => {
  it("leaves forks' workflows out while forks are hidden", async () => {
    render(Ci, { api: fakeApi({ "GET /ci": DATA }).api, now: () => NOW });
    await screen.findByRole("list", { name: "At a glance" });
    const table = screen.getAllByRole("table")[0]!;
    expect(within(table).getByRole("link", { name: "Nightly" })).toBeInTheDocument();

    await fireEvent.click(screen.getByLabelText("Hide forks"));
    expect(within(table).queryByRole("link", { name: "Nightly" })).not.toBeInTheDocument();
    expect(localStorage.getItem("github-dashboard:hide-forks")).toBe("1");
    await fireEvent.click(screen.getByLabelText("Hide forks"));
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

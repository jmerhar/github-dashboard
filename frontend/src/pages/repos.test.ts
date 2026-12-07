import { fireEvent, render, screen, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { setHideForks } from "../lib/preferences.svelte";
import { describe, expect, it } from "vitest";
import { fakeApi, refuse, repo } from "../testing";
import Repos, { ciTone, narrow } from "./Repos.svelte";

/** 7 Dec 2026, noon UTC: the tests' "now". */
const NOW = Date.parse("2026-12-07T12:00:00Z");

const REPOS = [
  repo("beta", { ci_state: "FAILURE", private: true, pushed_at: "2026-12-06T12:00:00Z" }),
  repo("alpha", {
    pulls: { dependabot: 2, mine: 1, others: 1 },
    alerts_pause_at: "2027-01-20T12:00:00Z",
    description: "Weather station",
  }),
  repo("gamma", {
    fork: true,
    archived: true,
    parent: "up/gamma",
    ci_state: null,
    pushed_at: null,
    release_tag: null,
    release_at: null,
    alerts_pause_at: "2026-11-01T00:00:00Z",
  }),
  repo("delta", { ci_state: "PENDING", release_at: null, description: null, open_issues: 3 }),
];

const rows = () => screen.getAllByRole("row").slice(1);
const names = () => rows().map((row) => within(row).getByRole("rowheader").querySelector("a")!.textContent);

describe("Repos", () => {
  it("lists every repository with its state", async () => {
    render(Repos, { api: fakeApi({ "GET /repos": REPOS }).api, now: () => NOW });

    const stats = await screen.findByRole("list", { name: "At a glance" });
    // gamma is archived: listed, but left out of the failing, paused and pull request counts.
    expect(stats).toHaveTextContent("4repositories 1failing CI 4open pull requests 0alerts paused");
    expect(within(stats).getByText("failing CI").closest("li")).toHaveClass("alarm");
    expect(within(stats).getByText("alerts paused").closest("li")).not.toHaveClass("alarm");
    expect(names()).toEqual(["alpha", "beta", "delta", "gamma"]);
    const [alpha, beta, delta, gamma] = rows() as [HTMLElement, HTMLElement, HTMLElement, HTMLElement];
    expect(within(alpha).getByText("passing")).toHaveClass("pass");
    expect(within(alpha).getByText("1 from others")).toBeInTheDocument();
    expect(within(alpha).getByText("in 44 days")).toHaveClass("running");
    expect(within(beta).getByText("failing")).toHaveClass("fail");
    expect(within(beta).getByText("private")).toBeInTheDocument();
    expect(within(beta).getByText("yesterday")).toBeInTheDocument();
    expect(within(delta).getByText("running")).toHaveClass("running");
    expect(within(delta).getByText("3")).toBeInTheDocument();
    expect(within(gamma).getByText("no checks")).toHaveClass("none");
    expect(within(gamma).getByText("never")).toBeInTheDocument();
    expect(within(gamma).getByText("paused")).toHaveClass("fail");
    expect(within(gamma).getByText("fork")).toHaveAttribute("title", "up/gamma");
    expect(within(gamma).getByText("archived")).toBeInTheDocument();
  });

  it("filters, searches and sorts", async () => {
    render(Repos, { api: fakeApi({ "GET /repos": REPOS }).api, now: () => NOW });
    await screen.findByRole("list", { name: "At a glance" });

    await fireEvent.click(screen.getByRole("button", { name: "Failing CI" }));
    expect(names()).toEqual(["beta"]);
    await fireEvent.click(screen.getByRole("button", { name: "All" }));
    await fireEvent.input(screen.getByRole("searchbox"), { target: { value: "weather" } });
    expect(names()).toEqual(["alpha"]);
    await fireEvent.input(screen.getByRole("searchbox"), { target: { value: "nothing like it" } });
    expect(screen.getByText("No repository matches.")).toBeInTheDocument();
    await fireEvent.input(screen.getByRole("searchbox"), { target: { value: "" } });
    await fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "pushed" } });
    expect(names()).toEqual(["beta", "alpha", "delta", "gamma"]);
    await fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "pause" } });
    expect(names()[0]).toBe("gamma");
  });

  it("says when there is nothing yet, and what went wrong", async () => {
    render(Repos, { api: fakeApi({ "GET /repos": [] }).api });
    expect(await screen.findByText(/No repositories yet/)).toBeInTheDocument();
    document.body.innerHTML = "";

    render(Repos, { api: fakeApi({ "GET /repos": refuse(500, "boom") }).api });
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong (boom).");
  });

  it("shows a loading line until the list arrives", () => {
    render(Repos, { api: fakeApi({ "GET /repos": REPOS }).api });
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });
});

describe("hiding forks", () => {
  it("leaves forks out of the list and the tiles, unless forks are asked for", async () => {
    render(Repos, { api: fakeApi({ "GET /repos": REPOS }).api, now: () => NOW });
    await screen.findByRole("list", { name: "At a glance" });

    setHideForks(true);
    await tick();
    expect(names()).toEqual(["alpha", "beta", "delta"]);
    expect(screen.getByRole("list", { name: "At a glance" })).toHaveTextContent("3repositories");
    await fireEvent.click(screen.getByRole("button", { name: "Forks" }));
    expect(names()).toEqual(["gamma"]);
    setHideForks(false);
  });
});

describe("narrow", () => {
  it("keeps each filter's repositories", () => {
    const by = (filter: Parameters<typeof narrow>[1]) => narrow(REPOS, filter, "", "name").map((r) => r.name);
    expect(by("public")).toEqual(["alpha", "delta", "gamma"]);
    expect(by("private")).toEqual(["beta"]);
    expect(by("forks")).toEqual(["gamma"]);
    expect(by("archived")).toEqual(["gamma"]);
  });
});

describe("ciTone", () => {
  it("reads every state GitHub gives", () => {
    expect(["SUCCESS", "FAILURE", "ERROR", "PENDING", "EXPECTED", null, "ODD"].map(ciTone)).toEqual([
      "pass",
      "fail",
      "fail",
      "running",
      "running",
      "none",
      "none",
    ]);
  });
});

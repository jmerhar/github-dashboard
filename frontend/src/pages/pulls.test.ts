import { render, screen, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { setHideForks } from "../lib/preferences.svelte";
import { describe, expect, it } from "vitest";
import { fakeApi, pull, refuse } from "../testing";
import Pulls, { authorKind } from "./Pulls.svelte";

const NOW = Date.parse("2026-12-07T12:00:00Z");

describe("Pulls", () => {
  it("puts what needs the owner first, says who opened each and why it is where it is", async () => {
    const pulls = [
      pull(1, { group: "review", author: "stranger", action: "attention", reason: "review", verdict: null, check_state: "FAILURE" }),
      pull(2, { group: "mine", author: "octo", action: "attention", reason: "ready", verdict: null }),
      pull(3, { action: "attention", reason: "migrate", verdict: "majors", check_state: "PENDING" }),
      pull(4, { group: "mine", action: "waiting", reason: "draft", verdict: null, draft: true, check_state: null }),
      pull(5, { action: "waiting", reason: "fork", fork: true, repo: "upstream" }),
      pull(6, { group: "bot", author: null, action: "waiting", reason: "checks_running", verdict: null }),
      pull(7, { action: "automatic", reason: "auto_merge" }),
      pull(8, { action: "automatic", reason: "unknown_reason" }),
    ];
    render(Pulls, { api: fakeApi({ "GET /pulls": pulls }).api, now: () => NOW });

    const headings = await screen.findAllByRole("heading", { level: 2 });
    expect(headings.map((h) => h.textContent?.replace(/\s+/g, " ").trim())).toEqual(["Needs you 3", "Waiting 3", "Merges automatically 2"]);
    const [needs, waiting, automatic] = headings.map((h) => h.closest("section")!) as [HTMLElement, HTMLElement, HTMLElement];
    const first = within(needs).getAllByRole("row")[1]!;
    expect(within(first).getByRole("link", { name: "#1 Bump something 1" })).toBeInTheDocument();
    expect(within(first).getByText("stranger")).toBeInTheDocument();
    expect(within(first).getByText("review it")).toHaveClass("running");
    expect(within(first).getByText("failing")).toHaveClass("fail");
    expect(within(needs).getByText("You")).toHaveClass("author", "you");
    expect(within(needs).getByText("ready to merge")).toBeInTheDocument();
    expect(within(needs).getByText("major: migrate by hand")).toBeInTheDocument();
    expect(within(needs).getByText("Dependabot")).toHaveClass("author", "dependabot");
    expect(within(waiting).getByText("draft", { selector: ".tag" })).toBeInTheDocument();
    expect(within(waiting).getByText("fork")).toHaveClass("tag");
    expect(within(waiting).getByText("fork: upstream's")).toBeInTheDocument();
    expect(within(waiting).getByText("?")).toHaveClass("author", "bot");
    expect(within(automatic).getByText("merges when green")).toHaveClass("pass");
    expect(within(automatic).getByText("unknown_reason")).toBeInTheDocument();
    expect(within(automatic).getAllByText("yesterday")).toHaveLength(2);
  });

  it("lists the owner's pull requests on others' repositories, by what they wait on", async () => {
    const pulls = [
      pull(8336, { repo: "them/tool", group: "elsewhere", author: "octo", action: "attention", reason: "changes_requested", verdict: null }),
      pull(12, { repo: "them/lib", group: "elsewhere", author: "octo", action: "waiting", reason: "awaiting_review", verdict: null }),
      pull(5, { repo: "them/app", group: "elsewhere", author: "octo", action: "waiting", reason: "approved", verdict: null }),
    ];
    render(Pulls, { api: fakeApi({ "GET /pulls": pulls }).api, now: () => NOW });

    const needs = (await screen.findByRole("heading", { name: /Needs you/ })).closest("section")!;
    expect(within(needs).getByText("them/tool")).toBeInTheDocument();
    expect(within(needs).getByText("not yours")).toBeInTheDocument();
    expect(within(needs).getByText("You")).toBeInTheDocument();
    expect(within(needs).getByText("changes requested")).toHaveClass("running");
    const waiting = screen.getByRole("heading", { name: /Waiting/ }).closest("section")!;
    expect(within(waiting).getByText("awaiting review")).toBeInTheDocument();
    expect(within(waiting).getByText("approved: awaiting merge")).toHaveClass("pass");
  });

  it("leaves forks' pull requests out while forks are hidden", async () => {
    const pulls = [pull(1), pull(2, { fork: true, repo: "upstream-fork" })];
    render(Pulls, { api: fakeApi({ "GET /pulls": pulls }).api, now: () => NOW });
    await screen.findByRole("link", { name: /#2/ });

    setHideForks(true);
    await tick();
    expect(screen.queryByRole("link", { name: /#2/ })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /#1/ })).toBeInTheDocument();
    setHideForks(false);
  });

  it("says when every pull request is a fork's and forks are hidden", async () => {
    setHideForks(true);
    render(Pulls, { api: fakeApi({ "GET /pulls": [pull(2, { fork: true })] }).api });
    expect(await screen.findByText("No open pull requests.")).toBeInTheDocument();
    setHideForks(false);
  });

  it("says when there are none, and what went wrong", async () => {
    render(Pulls, { api: fakeApi({ "GET /pulls": [] }).api });
    expect(await screen.findByText("No open pull requests.")).toBeInTheDocument();
    document.body.innerHTML = "";

    render(Pulls, { api: fakeApi({ "GET /pulls": refuse(500, "boom") }).api });
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong (boom).");
  });

  it("shows a loading line until the list arrives", () => {
    render(Pulls, { api: fakeApi({ "GET /pulls": [] }).api });
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });
});

describe("authorKind", () => {
  it("names each group of author", () => {
    expect(["dependabot", "mine", "bot", "review"].map((group) => authorKind({ group }))).toEqual(["dependabot", "you", "bot", "person"]);
  });
});

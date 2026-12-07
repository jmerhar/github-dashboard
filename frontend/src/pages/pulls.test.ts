import { render, screen, within } from "@testing-library/svelte";
import { describe, expect, it } from "vitest";
import { fakeApi, pull, refuse } from "../testing";
import Pulls from "./Pulls.svelte";

const NOW = Date.parse("2026-12-07T12:00:00Z");

describe("Pulls", () => {
  it("groups pull requests by who they wait on, with the merge job's verdict for Dependabot's", async () => {
    const pulls = [
      pull(1, { group: "review", author: "stranger", verdict: null, check_state: "FAILURE" }),
      pull(2, { group: "mine", author: "octo", verdict: null, draft: true, check_state: null }),
      pull(3),
      pull(4, { verdict: "majors", check_state: "PENDING" }),
      pull(5, { verdict: null }),
      pull(6, { group: "bot", author: null, verdict: null }),
    ];
    render(Pulls, { api: fakeApi({ "GET /pulls": pulls }).api, now: () => NOW });

    const review = (await screen.findByRole("heading", { name: /Waiting for your review/ })).closest("section")!;
    expect(within(review).getByRole("link", { name: /#1 Bump something 1/ })).toBeInTheDocument();
    expect(within(review).getByText("by stranger")).toBeInTheDocument();
    expect(within(review).getByText("failing")).toHaveClass("fail");
    const mine = screen.getByRole("heading", { name: /Yours/ }).closest("section")!;
    expect(within(mine).getByText("draft")).toBeInTheDocument();
    expect(within(mine).queryByText(/^by /)).not.toBeInTheDocument();
    const dependabot = screen.getByRole("heading", { name: /Dependabot/ }).closest("section")!;
    expect(within(dependabot).getAllByText("merges when green")).toHaveLength(2);
    expect(within(dependabot).getByText("major: by hand")).toHaveClass("none");
    expect(within(dependabot).getAllByText("yesterday")).toHaveLength(3);
    const bots = screen.getByRole("heading", { name: /Other bots/ }).closest("section")!;
    expect(within(bots).getByText("by ?")).toBeInTheDocument();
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

import { fireEvent, render, screen, waitFor, within } from "@testing-library/svelte";
import { tick } from "svelte";
import { setHideForks } from "../lib/preferences.svelte";
import { describe, expect, it, vi } from "vitest";
import { fakeApi, finding, refuse } from "../testing";
import Attention from "./Attention.svelte";

const NOW = Date.parse("2026-12-07T12:00:00Z");

describe("Attention", () => {
  it("groups open findings by severity, with links and how long they have been open", async () => {
    const onCount = vi.fn();
    const findings = {
      open: [
        finding(1, { severity: "urgent", title: "CI is failing on main", url: "https://github.test/x", detail: "The checks failed." }),
        finding(2, { repo: null, title: "The token expires soon" }),
        finding(3, { severity: "info", title: "No push for 400 days" }),
      ],
      muted: [],
      resolved: [],
    };
    render(Attention, { api: fakeApi({ "GET /findings": findings }).api, now: () => NOW, onCount });

    const urgent = await screen.findByRole("heading", { name: /Urgent/ });
    expect(urgent).toHaveTextContent("1");
    const first = urgent.closest("section")!;
    expect(within(first).getByRole("link", { name: "CI is failing on main" })).toHaveAttribute("href", "https://github.test/x");
    expect(within(first).getByText("The checks failed.")).toBeInTheDocument();
    expect(within(first).getByText("since 3 hours ago")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /Warning/ }).closest("section")).toHaveTextContent("The token expires soon");
    expect(screen.getByRole("heading", { name: /Info/ })).toBeInTheDocument();
    expect(onCount).toHaveBeenCalledWith(3);
  });

  it("says when all is clear, and lists hidden and resolved findings apart", async () => {
    const findings = {
      open: [],
      muted: [
        finding(4, { snoozed_until: "2026-12-14T12:00:00Z", title: "Snoozed one" }),
        finding(5, { acknowledged_at: "2026-12-07T10:00:00Z", title: "Acknowledged one" }),
      ],
      resolved: [finding(6, { resolved_at: "2026-12-07T11:00:00Z", title: "Fixed one" })],
    };
    render(Attention, { api: fakeApi({ "GET /findings": findings }).api, now: () => NOW });

    expect(await screen.findByText("All clear")).toBeInTheDocument();
    expect(screen.getByText("Snoozed or acknowledged (2)")).toBeInTheDocument();
    expect(screen.getByText("snoozed until 14 Dec 2026")).toBeInTheDocument();
    expect(screen.getByText("acknowledged until it changes")).toBeInTheDocument();
    expect(screen.getByText("Resolved in the last day (1)")).toBeInTheDocument();
    expect(screen.getByText("resolved 1 hour ago")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Show again" })).toHaveLength(2);
  });

  it("snoozes, acknowledges and restores, reading the list again each time", async () => {
    let calls = 0;
    const { api, calls: sent } = fakeApi({
      "GET /findings": () => {
        calls += 1;
        return { open: [finding(1)], muted: [finding(2, { acknowledged_at: "2026-12-07T10:00:00Z" })], resolved: [] };
      },
    });
    render(Attention, { api, now: () => NOW });
    await screen.findByRole("button", { name: "Snooze 7 days" });

    await fireEvent.click(screen.getByRole("button", { name: "Snooze 7 days" }));
    await fireEvent.click(screen.getByRole("button", { name: "Snooze 30 days" }));
    await fireEvent.click(screen.getByRole("button", { name: "Acknowledge" }));
    await fireEvent.click(screen.getByRole("button", { name: "Show again" }));

    await waitFor(() => expect(calls).toBe(5));
    expect(sent.filter((call) => call.method === "POST").map((call) => [call.path, call.body])).toEqual([
      ["/findings/1/snooze", { days: 7 }],
      ["/findings/1/snooze", { days: 30 }],
      ["/findings/1/acknowledge", undefined],
      ["/findings/2/restore", undefined],
    ]);
  });

  it("says what went wrong", async () => {
    render(Attention, { api: fakeApi({ "GET /findings": refuse(500, "boom") }).api });
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong (boom).");
    document.body.innerHTML = "";

    const { api } = fakeApi({
      "GET /findings": { open: [finding(1)], muted: [], resolved: [] },
      "POST /findings/1/acknowledge": refuse(404, "not_found"),
    });
    render(Attention, { api });
    await fireEvent.click(await screen.findByRole("button", { name: "Acknowledge" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That is no longer here.");
  });

  it("leaves forks' findings out while forks are hidden, and counts only those shown", async () => {
    const onCount = vi.fn();
    const findings = {
      open: [finding(1, { title: "Mine" }), finding(2, { title: "A fork's", fork: true })],
      muted: [finding(3, { fork: true, acknowledged_at: "2026-12-07T10:00:00Z" })],
      resolved: [],
    };
    render(Attention, { api: fakeApi({ "GET /findings": findings }).api, now: () => NOW, onCount });
    await screen.findByText("A fork's");
    expect(onCount).toHaveBeenLastCalledWith(2);

    setHideForks(true);
    await tick();
    expect(screen.queryByText("A fork's")).not.toBeInTheDocument();
    expect(screen.queryByText(/Snoozed or acknowledged/)).not.toBeInTheDocument();
    expect(onCount).toHaveBeenLastCalledWith(1);
    setHideForks(false);
  });

  it("labels each finding by what it is about, and filters by it", async () => {
    const findings = {
      open: [
        finding(1, { title: "CI one", category: "ci" }),
        finding(2, { title: "PR one", category: "pulls" }),
        finding(3, { title: "Old rule", category: null }),
      ],
      muted: [finding(4, { title: "Muted CI", category: "ci", acknowledged_at: "2026-12-07T10:00:00Z" })],
      resolved: [],
    };
    render(Attention, { api: fakeApi({ "GET /findings": findings }).api, now: () => NOW });
    await screen.findByText("CI one");
    expect(screen.getByText("CI one").closest("li")).toHaveTextContent("CI");
    expect(screen.getByText("Old rule").closest("li")).toHaveTextContent("Other");
    const chips = screen.getByRole("group", { name: "Show" });
    expect(within(chips).getAllByRole("button").map((b) => b.textContent?.replace(/\s+/g, " ").trim())).toEqual(["All 3", "CI 1", "Pull requests 1"]);

    await fireEvent.click(within(chips).getByRole("button", { name: /Pull requests/ }));
    expect(screen.queryByText("CI one")).not.toBeInTheDocument();
    expect(screen.getByText("PR one")).toBeInTheDocument();
    expect(screen.queryByText(/Snoozed or acknowledged/)).not.toBeInTheDocument();
    await fireEvent.click(within(chips).getByRole("button", { name: /All/ }));
    expect(screen.getByText("CI one")).toBeInTheDocument();
  });

  it("shows a loading line until the list arrives", () => {
    render(Attention, { api: fakeApi({ "GET /findings": { open: [], muted: [], resolved: [] } }).api });
    expect(screen.getByText("Loading…")).toBeInTheDocument();
  });
});

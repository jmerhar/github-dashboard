import { fireEvent, render, screen, waitFor } from "@testing-library/svelte";
import { afterEach, describe, expect, it } from "vitest";
import App from "./App.svelte";
import { ALL_PAGES, FEATURES, ME, STATUS, fakeApi, fakeAuthenticator, finding, refuse, repo } from "./testing";

afterEach(() => {
  localStorage.clear();
  location.hash = "";
});

/** Open the navigation's menu whose button starts with `name`. */
const openMenu = async (name: string) => fireEvent.click(await screen.findByRole("button", { name: new RegExp(`^${name}`) }));

async function fill(label: string | RegExp, value: string): Promise<void> {
  await fireEvent.input(screen.getByLabelText(label), { target: { value } });
}

describe("starting", () => {
  it("asks for the first account on a new installation, and opens the repositories once made", async () => {
    const { api, calls } = fakeApi({ "GET /setup": { required: true }, "POST /setup": ME, "GET /features": FEATURES, "GET /repos": [] });
    render(App, { api, authenticator: fakeAuthenticator() });

    await screen.findByRole("heading", { name: "Welcome" });
    await fill("Name", "Ana");
    await fill("Username", "ana");
    await fill(/^Password/, "correct horse battery");
    await fireEvent.submit((await screen.findByRole("button", { name: "Create the account" })).closest("form")!);

    expect(await screen.findByRole("heading", { name: "Repositories" })).toBeInTheDocument();
    expect(calls.find((call) => call.path === "/setup" && call.method === "POST")!.body).toEqual({
      name: "Ana",
      login: "ana",
      password: "correct horse battery",
    });
  });

  it("logs in, and logs out again", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": refuse(401, "not_authenticated"),
      "POST /auth/login": ME,
      "GET /features": FEATURES, "GET /repos": [],
    });
    render(App, { api, authenticator: fakeAuthenticator() });

    await screen.findByRole("heading", { name: "Log in" });
    await fill("Username", "ana");
    await fill("Password", "correct horse battery");
    await fireEvent.submit(screen.getByRole("button", { name: "Log in" }).closest("form")!);
    expect(await screen.findByRole("heading", { name: "Repositories" })).toBeInTheDocument();

    await openMenu("Ana");
    await fireEvent.click(screen.getByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("heading", { name: "Log in" })).toBeInTheDocument();
  });

  it("offers a passkey after a password login on a device that can make one", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": refuse(401, "not_authenticated"),
      "POST /auth/login": ME,
      "GET /features": FEATURES, "GET /repos": [],
    });
    render(App, { api, authenticator: fakeAuthenticator({ builtIn: async () => true }) });

    await screen.findByRole("heading", { name: "Log in" });
    await fill("Username", "ana");
    await fill("Password", "correct horse battery");
    await fireEvent.submit(screen.getByRole("button", { name: "Log in" }).closest("form")!);

    expect(await screen.findByRole("button", { name: "Set it up" })).toBeInTheDocument();
  });

  it("opens straight away for a browser already logged in, and moves between pages", async () => {
    const { api } = fakeApi({ "GET /setup": { required: false }, "GET /auth/me": ME, "GET /features": FEATURES, "GET /repos": [], "GET /auth/passkeys": [] });
    render(App, { api, authenticator: fakeAuthenticator() });

    await screen.findByRole("heading", { name: "Repositories" });
    expect(screen.getByRole("link", { name: "Repositories" })).toHaveAttribute("aria-current", "page");
    await openMenu("Ana");
    await fireEvent.click(screen.getByRole("link", { name: "Account" }));
    expect(await screen.findByRole("heading", { name: "Account" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Ana/ })).toHaveClass("current");
    await fireEvent.click(screen.getByRole("link", { name: "Repositories" }));
    expect(await screen.findByRole("heading", { name: "Repositories" })).toBeInTheDocument();
  });

  it("switches the theme from the account's menu", async () => {
    const { api } = fakeApi({ "GET /setup": { required: false }, "GET /auth/me": ME, "GET /features": FEATURES, "GET /repos": [] });
    render(App, { api, authenticator: fakeAuthenticator() });
    await openMenu("Ana");

    await fireEvent.click(screen.getByRole("button", { name: "Dark" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    await fireEvent.click(screen.getByRole("button", { name: "As the device" }));
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });

  it("hides forks everywhere from the header's switch, and remembers it", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": ME,
      "GET /features": FEATURES,
      "GET /repos": [repo("own"), repo("upstream", { fork: true })],
    });
    render(App, { api, authenticator: fakeAuthenticator() });
    expect(await screen.findByRole("link", { name: "upstream" })).toBeInTheDocument();
    const toggle = screen.getByRole("switch", { name: "Show forks" });
    expect(toggle).toHaveAttribute("aria-checked", "true");

    await fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", "false");
    expect(screen.queryByRole("link", { name: "upstream" })).not.toBeInTheDocument();
    expect(localStorage.getItem("github-dashboard:hide-forks")).toBe("1");
    await fireEvent.click(toggle);
    expect(await screen.findByRole("link", { name: "upstream" })).toBeInTheDocument();
  });

  it("leaves a page switched off out, and opens the settings instead", async () => {
    const off = [{ ...FEATURES[0]!, enabled: false }];
    const { api } = fakeApi({ "GET /setup": { required: false }, "GET /auth/me": ME, "GET /features": off, "GET /status": STATUS });
    render(App, { api, authenticator: fakeAuthenticator() });

    expect(await screen.findByRole("heading", { name: "Settings" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Repositories" })).not.toBeInTheDocument();
  });

  it("brings a page back to the navigation once switched on", async () => {
    location.hash = "#/settings";
    const off = [{ ...FEATURES[0]!, enabled: false }];
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": ME,
      "GET /features": off,
      "GET /status": STATUS,
      "PUT /features/page.repos": FEATURES[0],
    });
    render(App, { api, authenticator: fakeAuthenticator() });
    await fireEvent.click(await screen.findByRole("checkbox", { name: /Repositories/ }));

    expect(await screen.findByRole("link", { name: "Repositories" })).toBeInTheDocument();
  });

  it("opens on Attention with every page on, counting what is open, and moves to the others", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": ME,
      "GET /features": ALL_PAGES,
      "GET /findings": { open: [finding(1), finding(2)], muted: [], resolved: [] },
      "GET /repos": [],
      "GET /pulls": [],
    });
    render(App, { api, authenticator: fakeAuthenticator() });

    expect(await screen.findByRole("heading", { name: "Attention" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Attention/ })).toHaveTextContent("2");
    await fireEvent.click(screen.getByRole("link", { name: "Pull requests" }));
    expect(await screen.findByRole("heading", { name: "Pull requests" })).toBeInTheDocument();
    await fireEvent.click(screen.getByRole("link", { name: "Repositories" }));
    expect(await screen.findByRole("heading", { name: "Repositories" })).toBeInTheDocument();
  });

  it("opens the CI page from the navigation", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": ME,
      "GET /features": [...ALL_PAGES, { ...ALL_PAGES[0]!, key: "page.ci" }],
      "GET /findings": { open: [], muted: [], resolved: [] },
      "GET /ci": refuse(500, "boom"),
    });
    render(App, { api, authenticator: fakeAuthenticator() });
    await fireEvent.click(await screen.findByRole("link", { name: "CI" }));
    expect(await screen.findByRole("heading", { name: "CI" })).toBeInTheDocument();
  });

  it("shows no badge when the findings cannot be read", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": ME,
      "GET /features": ALL_PAGES,
      "GET /findings": refuse(500, "boom"),
    });
    location.hash = "#/settings";
    render(App, { api, authenticator: fakeAuthenticator() });

    await screen.findByRole("heading", { name: "Settings" });
    expect(screen.getByRole("link", { name: "Attention" })).toBeInTheDocument();
  });

  it("says why it could not open after a login", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": refuse(401, "not_authenticated"),
      "POST /auth/login": ME,
      "GET /features": refuse(500, "boom"),
    });
    render(App, { api, authenticator: fakeAuthenticator() });
    await screen.findByRole("heading", { name: "Log in" });
    await fill("Username", "ana");
    await fill("Password", "correct horse battery");
    await fireEvent.submit(screen.getByRole("button", { name: "Log in" }).closest("form")!);

    expect(await screen.findByRole("alert")).toHaveTextContent("The app could not start: Something went wrong (boom).");
  });

  it("says why it could not start", async () => {
    const { api } = fakeApi({ "GET /setup": refuse(500, "boom") });
    render(App, { api, authenticator: fakeAuthenticator() });

    expect(await screen.findByRole("alert")).toHaveTextContent("The app could not start: Something went wrong (boom).");
  });

  it("logs in with a passkey, and sets one up when offered", async () => {
    const { api, calls } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": refuse(401, "not_authenticated"),
      "POST /auth/passkey-login/options": { challenge: "c" },
      "POST /auth/passkey-login": ME,
      "POST /auth/login": ME,
      "POST /auth/passkeys/options": { challenge: "r" },
      "POST /auth/passkeys": { id: 1, label: "Mac", created_at: "2026-10-18T14:05:00Z", last_used_at: null },
      "GET /features": FEATURES, "GET /repos": [],
    });
    const { unmount } = render(App, { api, authenticator: fakeAuthenticator() });
    await fireEvent.click(await screen.findByRole("button", { name: "Log in with a passkey" }));
    expect(await screen.findByRole("heading", { name: "Repositories" })).toBeInTheDocument();
    expect(calls.find((call) => call.path === "/auth/passkey-login")!.body).toEqual({ credential: { pressed: true } });
    unmount();
    localStorage.clear();

    render(App, { api, authenticator: fakeAuthenticator({ builtIn: async () => true }) });
    await screen.findByRole("heading", { name: "Log in" });
    await fill("Username", "ana");
    await fill("Password", "correct horse battery");
    await fireEvent.submit(screen.getByRole("button", { name: "Log in" }).closest("form")!);
    await fireEvent.click(await screen.findByRole("button", { name: "Set it up" }));
    expect(await screen.findByText("Done: next time, log in with your passkey.")).toBeInTheDocument();
    expect(calls.some((call) => call.method === "POST" && call.path === "/auth/passkeys")).toBe(true);
  });

  it("logs out even when the server cannot be told", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": ME,
      "GET /features": FEATURES, "GET /repos": [],
      "POST /auth/logout": refuse(500, "boom"),
    });
    render(App, { api, authenticator: fakeAuthenticator() });
    await openMenu("Ana");
    await fireEvent.click(await screen.findByRole("button", { name: "Log out" }));
    expect(await screen.findByRole("heading", { name: "Log in" })).toBeInTheDocument();
  });

  it("says why setup or a login failed", async () => {
    const { api } = fakeApi({ "GET /setup": { required: true }, "POST /setup": refuse(409, "already_set_up") });
    const { unmount } = render(App, { api, authenticator: fakeAuthenticator() });
    await screen.findByRole("heading", { name: "Welcome" });
    await fireEvent.submit(screen.getByRole("button", { name: "Create the account" }).closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent("The app is already set up; log in instead.");
    unmount();

    const login = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": refuse(401, "not_authenticated"),
      "POST /auth/login": refuse(401, "invalid_login"),
    });
    render(App, { api: login.api, authenticator: fakeAuthenticator() });
    await screen.findByRole("heading", { name: "Log in" });
    await fireEvent.submit(screen.getByRole("button", { name: "Log in" }).closest("form")!);
    expect(await screen.findByRole("alert")).toHaveTextContent("That username and password do not match.");
  });

  it("puts the passkey offer away, and explains a failed one", async () => {
    const { api } = fakeApi({
      "GET /setup": { required: false },
      "GET /auth/me": refuse(401, "not_authenticated"),
      "POST /auth/login": ME,
      "POST /auth/passkeys/options": refuse(400, "passkey_expired"),
      "GET /features": FEATURES, "GET /repos": [],
    });
    render(App, { api, authenticator: fakeAuthenticator({ builtIn: async () => true }) });
    await screen.findByRole("heading", { name: "Log in" });
    await fireEvent.submit(screen.getByRole("button", { name: "Log in" }).closest("form")!);
    await fireEvent.click(await screen.findByRole("button", { name: "Set it up" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That took too long; try again.");
    await fireEvent.click(screen.getByRole("button", { name: "Not now" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Set it up" })).not.toBeInTheDocument());
  });
});

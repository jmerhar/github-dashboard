<script lang="ts">
  import { LoginForm, PasskeyOffer, SetupForm } from "@jmerhar/jigkit/auth/svelte";
  import { AppNav, type NavSwitch } from "@jmerhar/jigkit/nav/svelte";
  import { browserAuthenticator, type Authenticator } from "@jmerhar/jigkit/passkeys";
  import CircleUser from "@lucide/svelte/icons/circle-user";
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import LogOut from "@lucide/svelte/icons/log-out";
  import Monitor from "@lucide/svelte/icons/monitor";
  import Moon from "@lucide/svelte/icons/moon";
  import Bell from "@lucide/svelte/icons/bell";
  import FolderGit from "@lucide/svelte/icons/folder-git-2";
  import GitPullRequest from "@lucide/svelte/icons/git-pull-request";
  import Workflow from "@lucide/svelte/icons/workflow";
  import SettingsIcon from "@lucide/svelte/icons/settings";
  import Sun from "@lucide/svelte/icons/sun";
  import User from "@lucide/svelte/icons/user";
  import { onMount } from "svelte";
  import { Api, ApiError, type Feature, type Me } from "./lib/api";
  import { errorMessage } from "./lib/errors";
  import { memory } from "./lib/passkeys";
  import ForksSwitch from "./lib/ForksSwitch.svelte";
  import { keepFresh } from "./lib/refresh";
  import { preferences, withoutHiddenForks } from "./lib/preferences.svelte";
  import { chooseTheme, type Theme } from "./lib/theme";
  import { m } from "./paraglide/messages.js";
  import Account from "./pages/Account.svelte";
  import Attention from "./pages/Attention.svelte";
  import Ci from "./pages/Ci.svelte";
  import Pulls from "./pages/Pulls.svelte";
  import Repos from "./pages/Repos.svelte";
  import Settings from "./pages/Settings.svelte";

  let { api = new Api(), authenticator = browserAuthenticator }: { api?: Api; authenticator?: Authenticator } =
    $props();

  /** What the app is showing. */
  let stage = $state<"loading" | "setup" | "login" | "ready" | "error">("loading");
  type Page = "attention" | "repos" | "pulls" | "ci" | "settings" | "account";
  /** The pages that can be switched off, in the order the navigation lists them. */
  const SWITCHED: Page[] = ["attention", "repos", "pulls", "ci"];
  const ADDRESSES: Record<string, Page> = {
    "#/repos": "repos",
    "#/pulls": "pulls",
    "#/ci": "ci",
    "#/settings": "settings",
    "#/account": "account",
  };
  /** The page the address asks for; the bare address is the first page switched on. */
  const pageOf = (hash: string): Page | null => ADDRESSES[hash] ?? null;
  let asked = $state<Page | null>(pageOf(location.hash));
  let me = $state<Me | null>(null);
  let features = $state<Feature[]>([]);
  /** Whether a page's switch is on; the account and the settings cannot be switched off. */
  const enabled = (key: string) => features.find((feature) => feature.key === key)?.enabled ?? false;
  /** How many findings are open, for the Attention page's badge. */
  let openFindings = $state<number | null>(null);
  /** The page shown: the one asked for unless it is switched off, else the first page on. */
  const page = $derived<Page>(
    asked && !(SWITCHED.includes(asked) && !enabled(`page.${asked}`))
      ? asked
      : (SWITCHED.find((each) => enabled(`page.${each}`)) ?? "settings"),
  );
  let problem = $state("");
  let offerPasskey = $state(false);

  async function start(): Promise<void> {
    try {
      if ((await api.setupState()).required) {
        stage = "setup";
        return;
      }
      me = await api.me();
      await loadFeatures();
      stage = "ready";
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) stage = "login";
      else {
        problem = errorMessage(failure);
        stage = "error";
      }
    }
  }

  /** The feature switches, which decide the pages offered. */
  async function loadFeatures(): Promise<void> {
    features = await api.features();
    await countFindings();
  }

  /** The open findings for the navigation's badge, while the Attention page is on. */
  async function countFindings(): Promise<void> {
    if (!enabled("page.attention")) return;
    const listed = await api.findings().catch(() => null);
    openFindings = listed ? withoutHiddenForks(listed.open).length : null;
  }

  async function loggedIn(): Promise<void> {
    try {
      await loadFeatures();
    } catch (failure) {
      problem = errorMessage(failure);
      stage = "error";
      return;
    }
    stage = "ready";
  }

  const switches = $derived<NavSwitch[]>([
    {
      label: m.field_theme(),
      value: preferences.theme,
      options: [
        { value: "auto", label: m.theme_auto(), icon: Monitor },
        { value: "light", label: m.theme_light(), icon: Sun },
        { value: "dark", label: m.theme_dark(), icon: Moon },
      ],
      onchange: (value) => {
        preferences.theme = value as Theme;
        chooseTheme(preferences.theme);
      },
    },
  ]);

  async function logOut(): Promise<void> {
    await api.logOut().catch(() => undefined);
    me = null;
    offerPasskey = false;
    stage = "login";
  }

  onMount(() => {
    const follow = () => (asked = pageOf(location.hash));
    addEventListener("hashchange", follow);
    void start();
    const stop = keepFresh(() => (stage === "ready" ? countFindings() : undefined));
    return () => {
      removeEventListener("hashchange", follow);
      stop();
    };
  });
</script>

{#if stage === "loading"}
  <p class="muted centre">{m.loading()}</p>
{:else if stage === "error"}
  <p role="alert" class="centre">{m.start_failed({ reason: problem })}</p>
{:else if stage === "setup"}
  <SetupForm
    labels={{
      heading: m.setup_title(),
      intro: m.setup_intro(),
      name: m.field_name(),
      login: m.field_login(),
      password: m.field_password(),
      passwordHint: m.field_password_hint(),
      submit: m.setup_submit(),
      submitting: m.saving(),
    }}
    setUp={async (details) => {
      me = await api.setUp(details);
    }}
    {errorMessage}
    onDone={() => void loggedIn()}
  />
{:else if stage === "login"}
  <LoginForm
    title={m.app_name()}
    labels={{
      heading: m.login_title(),
      login: m.field_login(),
      password: m.field_password(),
      submit: m.login_submit(),
      submitting: m.logging_in(),
      passkey: m.login_passkey(),
      orPassword: m.login_or_password(),
    }}
    logIn={async (login, password) => {
      me = await api.logIn(login, password);
    }}
    passkeys={{
      options: () => api.passkeyLoginOptions(),
      logIn: async (answer) => {
        me = await api.passkeyLogIn(answer);
      },
    }}
    {memory}
    {authenticator}
    {errorMessage}
    onDone={(outcome) => {
      offerPasskey = outcome.offerPasskey;
      void loggedIn();
    }}
  />
{:else if me}
  {#snippet tools()}<ForksSwitch />{/snippet}
  <AppNav
    brand={m.app_name()}
    home="#/"
    pages={[
      ...(enabled("page.attention")
        ? [{ label: m.nav_attention(), href: "#/", icon: Bell, current: page === "attention", badge: openFindings || undefined }]
        : []),
      ...(enabled("page.repos")
        ? [{ label: m.nav_repos(), href: "#/repos", icon: FolderGit, current: page === "repos" }]
        : []),
      ...(enabled("page.pulls")
        ? [{ label: m.nav_pulls(), href: "#/pulls", icon: GitPullRequest, current: page === "pulls" }]
        : []),
      ...(enabled("page.ci") ? [{ label: m.nav_ci(), href: "#/ci", icon: Workflow, current: page === "ci" }] : []),
      { label: m.nav_settings(), href: "#/settings", icon: SettingsIcon, current: page === "settings" },
    ]}
    account={{
      name: me.name,
      icon: CircleUser,
      items: [{ label: m.nav_account(), href: "#/account", icon: User, current: page === "account" }],
      switches,
      logOut: { label: m.log_out(), icon: LogOut, onclick: () => void logOut() },
    }}
    labels={{ nav: m.nav_main(), more: m.nav_more(), moreIcon: Ellipsis }}
    {tools}
  />
  <main>
    <PasskeyOffer
      bind:open={offerPasskey}
      labels={{
        offer: m.passkey_offer(),
        done: m.passkey_offer_done(),
        accept: m.passkey_offer_accept(),
        later: m.passkey_offer_later(),
        close: m.close(),
      }}
      registration={{ options: () => api.passkeyOptions(), add: (label, credential) => api.addPasskey(label, credential) }}
      {memory}
      {authenticator}
      {errorMessage}
    />
    {#if page === "attention"}
      <Attention {api} onCount={(count) => (openFindings = count)} />
    {:else if page === "repos"}
      <Repos {api} />
    {:else if page === "pulls"}
      <Pulls {api} />
    {:else if page === "ci"}
      <Ci {api} />
    {:else if page === "settings"}
      <Settings {api} onFeatures={(changed) => (features = changed)} />
    {:else}
      <Account {api} {authenticator} bind:me={me} />
    {/if}
  </main>
{/if}

<script lang="ts">
  import { LoginForm, PasskeyOffer, SetupForm } from "@jmerhar/jigkit/auth/svelte";
  import { AppNav, type NavSwitch } from "@jmerhar/jigkit/nav/svelte";
  import { browserAuthenticator, type Authenticator } from "@jmerhar/jigkit/passkeys";
  import CircleUser from "@lucide/svelte/icons/circle-user";
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import LogOut from "@lucide/svelte/icons/log-out";
  import Monitor from "@lucide/svelte/icons/monitor";
  import Moon from "@lucide/svelte/icons/moon";
  import FolderGit from "@lucide/svelte/icons/folder-git-2";
  import SettingsIcon from "@lucide/svelte/icons/settings";
  import Sun from "@lucide/svelte/icons/sun";
  import User from "@lucide/svelte/icons/user";
  import { onMount } from "svelte";
  import { Api, ApiError, type Feature, type Me } from "./lib/api";
  import { errorMessage } from "./lib/errors";
  import { memory } from "./lib/passkeys";
  import { preferences } from "./lib/preferences.svelte";
  import { chooseTheme, type Theme } from "./lib/theme";
  import { m } from "./paraglide/messages.js";
  import Account from "./pages/Account.svelte";
  import Repos from "./pages/Repos.svelte";
  import Settings from "./pages/Settings.svelte";

  let { api = new Api(), authenticator = browserAuthenticator }: { api?: Api; authenticator?: Authenticator } =
    $props();

  /** What the app is showing. */
  let stage = $state<"loading" | "setup" | "login" | "ready" | "error">("loading");
  type Page = "repos" | "settings" | "account";
  /** The page the address asks for: #/account, #/settings, or the repositories. */
  const pageOf = (hash: string): Page =>
    hash === "#/account" ? "account" : hash === "#/settings" ? "settings" : "repos";
  let asked = $state<Page>(pageOf(location.hash));
  let me = $state<Me | null>(null);
  let features = $state<Feature[]>([]);
  /** Whether a page's switch is on; the account and the settings cannot be switched off. */
  const enabled = (key: string) => features.find((feature) => feature.key === key)?.enabled ?? false;
  /** The page shown: the one asked for, or the settings when that page is switched off. */
  const page = $derived<Page>(asked === "repos" && !enabled("page.repos") ? "settings" : asked);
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
    return () => removeEventListener("hashchange", follow);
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
  <AppNav
    brand={m.app_name()}
    home="#/"
    pages={[
      ...(enabled("page.repos")
        ? [{ label: m.nav_repos(), href: "#/", icon: FolderGit, current: page === "repos" }]
        : []),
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
    {#if page === "repos"}
      <Repos {api} />
    {:else if page === "settings"}
      <Settings {api} onFeatures={(changed) => (features = changed)} />
    {:else}
      <Account {api} {authenticator} bind:me={me} />
    {/if}
  </main>
{/if}

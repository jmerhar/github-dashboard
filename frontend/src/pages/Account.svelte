<script lang="ts">
  import { PasskeyList } from "@jmerhar/jigkit/auth/svelte";
  import type { Authenticator } from "@jmerhar/jigkit/passkeys";
  import { onMount } from "svelte";
  import type { Api, Me, Passkey } from "../lib/api";
  import { errorMessage } from "../lib/errors";
  import { moment } from "../lib/format";
  import { preferences } from "../lib/preferences.svelte";
  import { chooseTheme } from "../lib/theme";
  import { m } from "../paraglide/messages.js";

  let {
    api,
    authenticator,
    me = $bindable(),
  }: { api: Api; authenticator: Authenticator; me: Me } = $props();

  // The form starts from the account as it is, and is the person's to change from there.
  let name = $state(me.name);
  let current = $state("");
  let next = $state("");
  let passkeys = $state<Passkey[]>([]);
  let error = $state("");
  let notice = $state("");

  function done(text: string): void {
    error = "";
    notice = text;
  }

  function failed(failure: unknown): void {
    notice = "";
    error = errorMessage(failure);
  }

  async function save(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    try {
      me = await api.updateAccount({ name });
      done(m.account_saved());
    } catch (failure) {
      failed(failure);
    }
  }

  async function changePassword(event: SubmitEvent): Promise<void> {
    event.preventDefault();
    try {
      await api.changePassword(current, next);
      current = next = "";
      done(m.password_changed());
    } catch (failure) {
      failed(failure);
    }
  }

  async function sendTest(): Promise<void> {
    try {
      await api.testNotification();
      done(m.notify_sent());
    } catch (failure) {
      failed(failure);
    }
  }

  onMount(async () => {
    try {
      passkeys = await api.passkeys();
    } catch (failure) {
      failed(failure);
    }
  });
</script>

<h1>{m.account_title()}</h1>
{#if error}<p role="alert">{error}</p>{/if}
{#if notice}<p role="status">{notice}</p>{/if}

<form class="card" onsubmit={save}>
  <label>{m.field_name()}<input bind:value={name} required maxlength="100" autocomplete="name" /></label>
  <label>
    {m.field_theme()}
    <select bind:value={preferences.theme} onchange={() => chooseTheme(preferences.theme)}>
      <option value="auto">{m.theme_auto()}</option>
      <option value="light">{m.theme_light()}</option>
      <option value="dark">{m.theme_dark()}</option>
    </select>
  </label>
  <div class="actions">
    <button type="submit">{m.save()}</button>
    {#if me.notifications}
      <button type="button" class="secondary" onclick={sendTest}>{m.notify_test()}</button>
    {/if}
  </div>
</form>

<h2>{m.password_title()}</h2>
<form class="card" onsubmit={changePassword}>
  <label>{m.password_current()}<input type="password" bind:value={current} required autocomplete="current-password" /></label>
  <label>
    {m.password_new()}<input type="password" bind:value={next} required minlength="10" autocomplete="new-password" />
    <small>{m.field_password_hint()}</small>
  </label>
  <div class="actions"><button type="submit">{m.password_submit()}</button></div>
</form>

<h2>{m.passkeys_title()}</h2>
<p class="muted">{m.passkeys_intro()}</p>
<PasskeyList
  bind:passkeys
  labels={{
    empty: m.passkeys_empty(),
    add: m.passkey_add(),
    remove: m.passkey_remove(),
    added: m.passkey_added(),
    unused: m.passkey_unused(),
    lastUsed: (when) => m.passkey_last_used({ when }),
    labelPrompt: m.passkey_label(),
    confirmRemove: m.confirm_remove_passkey(),
  }}
  registration={{ options: () => api.passkeyOptions(), add: (label, credential) => api.addPasskey(label, credential) }}
  remove={(passkey) => api.removePasskey(passkey.id)}
  formatWhen={moment}
  {errorMessage}
  {authenticator}
/>

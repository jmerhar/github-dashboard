import { describe, expect, it } from "vitest";
import { fakeApi } from "../testing";

describe("Api", () => {
  it("names each endpoint the interface uses", async () => {
    const { api, calls } = fakeApi({});
    await api.setupState();
    await api.setUp({ name: "A", login: "a", password: "p" });
    await api.logIn("a", "p");
    await api.logOut();
    await api.me();
    await api.updateAccount({ name: "A" });
    await api.changePassword("old", "new");
    await api.testNotification();
    await api.passkeys();
    await api.passkeyOptions();
    await api.addPasskey("Phone", { id: "c" });
    await api.removePasskey(3);
    await api.passkeyLoginOptions();
    await api.passkeyLogIn({ id: "c" });
    await api.repos();
    await api.pulls();
    await api.ci();
    await api.findings();
    await api.snooze(2, 7);
    await api.acknowledge(2);
    await api.restore(2);
    await api.features();
    await api.updateFeature("page.repos", { enabled: false, params: {} });
    await api.status();
    await api.refresh();

    expect(calls.map((call) => `${call.method} ${call.path}`)).toEqual([
      "GET /setup",
      "POST /setup",
      "POST /auth/login",
      "POST /auth/logout",
      "GET /auth/me",
      "PUT /account",
      "PUT /account/password",
      "POST /account/test-notification",
      "GET /auth/passkeys",
      "POST /auth/passkeys/options",
      "POST /auth/passkeys",
      "DELETE /auth/passkeys/3",
      "POST /auth/passkey-login/options",
      "POST /auth/passkey-login",
      "GET /repos",
      "GET /pulls",
      "GET /ci",
      "GET /findings",
      "POST /findings/2/snooze",
      "POST /findings/2/acknowledge",
      "POST /findings/2/restore",
      "GET /features",
      "PUT /features/page.repos",
      "GET /status",
      "POST /status/refresh",
    ]);
    expect(calls[6]!.body).toEqual({ current: "old", new: "new" });
  });
});

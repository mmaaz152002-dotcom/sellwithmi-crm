/* Auth refresh tests for src/lib/api.ts: single-flight refresh, retry
 * once on 401 "Not authenticated", no retry for credential 401s, and
 * session-dead signalling only on a rejected refresh token.
 * Run: npm run test:auth (node --test scripts/auth-refresh.test.mjs) */
import { test } from "node:test";
import assert from "node:assert/strict";
import { api, setAuthFailureHandler } from "../src/lib/api.ts";

const json = (status, body) => new Response(JSON.stringify(body),
  { status, headers: { "Content-Type": "application/json" } });
const notAuth = () => json(401, { error: { code: "http_error", message: "Not authenticated" } });
const me = { user: { id: "u1", name: "O", email: "o@test.hu", is_active: true }, memberships: [] };

function stubFetch(handler) {
  const calls = [];
  globalThis.fetch = async (path, init) => { calls.push(path); return handler(path, init, calls); };
  return calls;
}
const count = (calls, path) => calls.filter(p => p === path).length;

test("parallel 401s share one refresh and all retry once", async () => {
  setAuthFailureHandler(null);
  let refreshed = false;
  const calls = stubFetch(async (path) => {
    if (path === "/api/v1/auth/refresh") {
      await new Promise(r => setTimeout(r, 20));
      refreshed = true;
      return json(200, me);
    }
    return refreshed ? json(200, { ok: path }) : notAuth();
  });
  const results = await Promise.all([
    api.get("/api/v1/businesses"), api.get("/api/v1/auth/me"), api.post("/api/v1/things", {})]);
  assert.deepEqual(results.map(r => r.ok),
    ["/api/v1/businesses", "/api/v1/auth/me", "/api/v1/things"]);
  assert.equal(count(calls, "/api/v1/auth/refresh"), 1);
  assert.equal(count(calls, "/api/v1/businesses"), 2);
});

test("request sent before refresh finished retries without a second refresh", async () => {
  setAuthFailureHandler(null);
  let refreshed = false;
  let releaseSlow;
  const slowGate = new Promise(r => { releaseSlow = r; });
  const calls = stubFetch(async (path) => {
    if (path === "/api/v1/auth/refresh") { refreshed = true; return json(200, me); }
    if (path === "/api/v1/slow" && !refreshed) { await slowGate; return notAuth(); }
    return refreshed ? json(200, { ok: path }) : notAuth();
  });
  const slow = api.get("/api/v1/slow");            // sent with old cookie, 401 lands late
  await api.get("/api/v1/businesses");              // triggers + completes the refresh
  releaseSlow();
  assert.deepEqual(await slow, { ok: "/api/v1/slow" });
  assert.equal(count(calls, "/api/v1/auth/refresh"), 1);
});

test("rejected refresh token signals auth failure, no retry loop", async () => {
  let failures = 0;
  setAuthFailureHandler(() => { failures += 1; });
  const calls = stubFetch(async (path) =>
    path === "/api/v1/auth/refresh"
      ? json(401, { error: { message: "Invalid or expired refresh token" } })
      : notAuth());
  await assert.rejects(api.get("/api/v1/businesses"), /Not authenticated/);
  assert.equal(failures, 1);
  assert.equal(count(calls, "/api/v1/businesses"), 1);
  assert.equal(count(calls, "/api/v1/auth/refresh"), 1);
  setAuthFailureHandler(null);
});

test("still unauthenticated after refresh: one retry, then auth failure", async () => {
  let failures = 0;
  setAuthFailureHandler(() => { failures += 1; });
  const calls = stubFetch(async (path) =>
    path === "/api/v1/auth/refresh" ? json(200, me) : notAuth());
  await assert.rejects(api.get("/api/v1/businesses"), /Not authenticated/);
  assert.equal(failures, 1);
  assert.equal(count(calls, "/api/v1/businesses"), 2);
  assert.equal(count(calls, "/api/v1/auth/refresh"), 1);
  setAuthFailureHandler(null);
});

test("credential 401s never refresh (wrong password, login)", async () => {
  let failures = 0;
  setAuthFailureHandler(() => { failures += 1; });
  const calls = stubFetch(async (path) => path === "/api/v1/auth/login"
    ? json(401, { error: { message: "Invalid email or password" } })
    : json(401, { error: { message: "Invalid password" } }));
  await assert.rejects(api.login("o@test.hu", "wrong"), /Invalid email or password/);
  await assert.rejects(api.post("/api/v1/auth/2fa/setup", { password: "wrong" }), /Invalid password/);
  assert.equal(count(calls, "/api/v1/auth/refresh"), 0);
  assert.equal(failures, 0);
  setAuthFailureHandler(null);
});

test("transient refresh failure keeps session, surfaces original 401", async () => {
  let failures = 0;
  setAuthFailureHandler(() => { failures += 1; });
  stubFetch(async (path) => {
    if (path === "/api/v1/auth/refresh") throw new TypeError("network down");
    return notAuth();
  });
  await assert.rejects(api.get("/api/v1/businesses"), /Not authenticated/);
  assert.equal(failures, 0);
  setAuthFailureHandler(null);
});

test("upload retries once after refresh without JSON content type", async () => {
  setAuthFailureHandler(null);
  let refreshed = false;
  const seen = [];
  stubFetch(async (path, init) => {
    seen.push([path, init.headers]);
    if (path === "/api/v1/auth/refresh") { refreshed = true; return json(200, me); }
    return refreshed ? json(200, { ok: true }) : notAuth();
  });
  const form = new FormData();
  form.append("file", new Blob(["x"]), "x.csv");
  assert.deepEqual(await api.upload("/api/v1/import", form), { ok: true });
  const uploadHeaders = seen.filter(([p]) => p === "/api/v1/import").map(([, h]) => h);
  assert.equal(uploadHeaders.length, 2);
  for (const h of uploadHeaders) assert.equal(h["Content-Type"], undefined);
});

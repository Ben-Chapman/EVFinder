// Copyright (C) 2023 - 2026 Ben Chapman
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <https://www.gnu.org/licenses/>.

// Run: npm test (in relay/gm-relay)
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import { MAX_BODY_BYTES, RELAY_KEY_HEADER } from "../src/limits.js";
import worker from "../src/worker.js";

const KEY = "test-relay-key";
const ENV = { RELAY_KEY: KEY };
const SEARCH = "/chevrolet/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search";

let calls;
const realFetch = globalThis.fetch;

beforeEach(() => {
  calls = [];
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init });
    return new Response('{"data":{"count":1}}', {
      status: 200,
      headers: { "content-type": "application/json", "set-cookie": "a=b", "server": "akamai" },
    });
  };
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

function relayRequest(path, { key = KEY, method = "POST", headers = {}, body = "{}" } = {}) {
  const h = new Headers(headers);
  if (key !== null) h.set(RELAY_KEY_HEADER, key);
  return new Request(`https://relay.example.workers.dev${path}`, {
    method,
    headers: h,
    body: method === "GET" ? undefined : body,
  });
}

test("forwards an AEC search to the brand host with only the adapter's headers", async () => {
  const res = await worker.fetch(
    relayRequest(SEARCH, {
      headers: {
        "content-type": "application/json",
        "user-agent": "python-httpx2/1.0",
        oemId: "GM",
        programId: "CHEVROLET",
        client: "T1_VSR",
        cookie: "session=1",
        "x-forwarded-for": "10.0.0.1",
      },
      body: '{"filters":{}}',
    }),
    ENV,
  );
  assert.equal(res.status, 200);
  assert.equal(await res.text(), '{"data":{"count":1}}');
  assert.equal(res.headers.get("content-type"), "application/json");
  assert.equal(res.headers.get("set-cookie"), null);

  assert.equal(calls.length, 1);
  const { url, init } = calls[0];
  assert.equal(url, "https://www.chevrolet.com" + SEARCH);
  assert.equal(init.redirect, "manual");
  assert.equal(new TextDecoder().decode(init.body), '{"filters":{}}');
  const sent = Object.fromEntries(init.headers.entries());
  assert.deepEqual(sent, {
    client: "T1_VSR",
    "content-type": "application/json",
    oemid: "GM",
    programid: "CHEVROLET",
    "user-agent": "python-httpx2/1.0",
  });
});

test("relays the detail endpoint for each GM brand", async () => {
  for (const brand of ["chevrolet", "gmc", "cadillac"]) {
    const path = `/${brand}/shopping/api/aec-cp-ims-apigateway/p/v1/vehicles/detail`;
    const res = await worker.fetch(relayRequest(path), ENV);
    assert.equal(res.status, 200);
    assert.equal(calls.at(-1).url, `https://www.${brand}.com${path}`);
  }
});

test("passes upstream errors through unchanged", async () => {
  globalThis.fetch = async () => new Response("denied", { status: 403, headers: { "retry-after": "60" } });
  const res = await worker.fetch(relayRequest(SEARCH), ENV);
  assert.equal(res.status, 403);
  assert.equal(res.headers.get("retry-after"), "60");
  assert.equal(await res.text(), "denied");
});

test("rejects a missing or wrong key without calling GM", async () => {
  for (const key of [null, "", "wrong", KEY + "x"]) {
    const res = await worker.fetch(relayRequest(SEARCH, { key }), ENV);
    assert.equal(res.status, 401);
  }
  assert.equal(calls.length, 0);
});

test("refuses to run without a configured key", async () => {
  const res = await worker.fetch(relayRequest(SEARCH, { key: "" }), {});
  assert.equal(res.status, 503);
  assert.equal(calls.length, 0);
});

test("relays nothing outside the three AEC endpoints of the three GM brands", async () => {
  for (const path of [
    "/buick/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search",
    "/chevrolet/shopping/api/aec-cp-discovery-api/p/v1/vehicles/other",
    SEARCH + "/extra",
    "/chevrolet/aec-cp-discovery-api/p/v1/vehicles/search",
    "/",
    SEARCH + "?redirect=https://example.com",
  ]) {
    const res = await worker.fetch(relayRequest(path), ENV);
    assert.equal(res.status, 404, path);
  }
  assert.equal(calls.length, 0);
});

test("rejects other methods and oversized bodies", async () => {
  assert.equal((await worker.fetch(relayRequest(SEARCH, { method: "GET" }), ENV)).status, 405);
  const big = "x".repeat(MAX_BODY_BYTES + 1);
  assert.equal((await worker.fetch(relayRequest(SEARCH, { body: big }), ENV)).status, 413);
  assert.equal(calls.length, 0);
});

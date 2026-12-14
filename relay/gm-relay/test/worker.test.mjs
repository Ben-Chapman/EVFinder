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

test("relays search, facets and detail for each GM brand, uncached", async () => {
  for (const brand of ["chevrolet", "gmc", "cadillac"]) {
    for (const endpoint of [
      "aec-cp-discovery-api/p/v1/vehicles/search",
      "aec-cp-discovery-api/p/v1/vehicles/facets",
      "aec-cp-ims-apigateway/p/v1/vehicles/detail",
    ]) {
      const path = `/${brand}/shopping/api/${endpoint}`;
      const res = await worker.fetch(relayRequest(path), ENV);
      assert.equal(res.status, 200, path);
      assert.equal(res.headers.get("cache-control"), "no-store");
      assert.equal(calls.at(-1).url, `https://www.${brand}.com${path}`);
    }
  }
  assert.equal(calls.length, 9);
});

test("passes upstream errors through unchanged", async () => {
  globalThis.fetch = async () => new Response("denied", { status: 403, headers: { "retry-after": "60" } });
  const res = await worker.fetch(relayRequest(SEARCH), ENV);
  assert.equal(res.status, 403);
  assert.equal(res.headers.get("retry-after"), "60");
  assert.equal(await res.text(), "denied");
});

test("returns a GM redirect as-is without its Location", async () => {
  globalThis.fetch = async () =>
    new Response(null, { status: 302, headers: { location: "https://evil.example/" } });
  const res = await worker.fetch(relayRequest(SEARCH), ENV);
  assert.equal(res.status, 302);
  assert.equal(res.headers.get("location"), null);
});

test("answers a JSON 502 when GM cannot be reached", async () => {
  globalThis.fetch = async () => {
    throw new TypeError("network down");
  };
  const res = await worker.fetch(relayRequest(SEARCH), ENV);
  assert.equal(res.status, 502);
  assert.equal(res.headers.get("x-evf-relay"), "gm");
  assert.deepEqual(await res.json(), { error: { code: "UPSTREAM_FETCH_FAILED" } });
});

test("rejects a missing or wrong key without calling GM", async () => {
  for (const key of [null, "", "wrong", KEY + "x"]) {
    const res = await worker.fetch(relayRequest(SEARCH, { key }), ENV);
    assert.equal(res.status, 401);
  }
  assert.equal(calls.length, 0);
});

test("refuses to run without a configured key", async () => {
  for (const env of [{}, { RELAY_KEY: "" }, { RELAY_KEY: "  " }]) {
    const res = await worker.fetch(relayRequest(SEARCH, { key: env.RELAY_KEY ?? "" }), env);
    assert.equal(res.status, 503);
  }
  assert.equal(calls.length, 0);
});

test("relays nothing outside the three AEC endpoints of the three GM brands", async () => {
  for (const path of [
    "/buick/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search",
    "/chevrolet/shopping/api/aec-cp-discovery-api/p/v1/vehicles/other",
    SEARCH + "/extra",
    "/chevrolet/aec-cp-discovery-api/p/v1/vehicles/search",
    "/",
    "/" + SEARCH,
    SEARCH + "/",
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

  const declared = relayRequest(SEARCH, { headers: { "content-length": String(MAX_BODY_BYTES + 1) } });
  assert.equal((await worker.fetch(declared, ENV)).status, 413);
  assert.equal(calls.length, 0);

  const exact = "x".repeat(MAX_BODY_BYTES);
  assert.equal((await worker.fetch(relayRequest(SEARCH, { body: exact }), ENV)).status, 200);
});

test("stops reading a chunked body once it passes the limit", async () => {
  let pulled = 0;
  const chunk = new Uint8Array(4096);
  const stream = new ReadableStream({
    pull(controller) {
      pulled += 1;
      controller.enqueue(chunk);
    },
  });
  const request = new Request(`https://relay.example.workers.dev${SEARCH}`, {
    method: "POST",
    headers: { [RELAY_KEY_HEADER]: KEY },
    body: stream,
    duplex: "half",
  });
  assert.equal(request.headers.get("content-length"), null);
  const res = await worker.fetch(request, ENV);
  assert.equal(res.status, 413);
  assert.ok(pulled <= MAX_BODY_BYTES / chunk.byteLength + 2, `pulled ${pulled} chunks`);
  assert.equal(calls.length, 0);
});

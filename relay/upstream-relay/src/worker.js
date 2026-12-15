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

// Upstream relay (§9 Q41, Q43): GM, Honda and Nissan reject requests from Google Cloud egress, so
// the API sends those calls here and this Worker forwards them unchanged from Cloudflare's
// network. It forwards only the fixed endpoints below, only for callers holding the relay key,
// and adds no identity of its own: the User-Agent is whatever the API sent.

import { MAX_BODY_BYTES, MAX_QUERY_VALUE_LENGTH, RELAY_KEY_HEADER } from "./limits.js";

// The adapters' own headers (UPS-002); everything else the caller sends is dropped.
const BASE_HEADERS = ["accept", "content-type", "user-agent"];
const GM_HEADERS = [...BASE_HEADERS, "oemid", "programid", "tenantid", "dealerid", "client"];

// Relay path -> route. Targets are built from constants only, so a caller can never choose the
// host or path. `query` lists the parameter names a route forwards; routes without one take none.
const ROUTES = new Map([
  ...["chevrolet", "gmc", "cadillac"].flatMap((brand) =>
    [
      "/aec-cp-discovery-api/p/v1/vehicles/search",
      "/aec-cp-discovery-api/p/v1/vehicles/facets",
      "/aec-cp-ims-apigateway/p/v1/vehicles/detail",
    ].map((path) => {
      const relayPath = `/${brand}/shopping/api${path}`;
      return [
        relayPath,
        { target: `https://www.${brand}.com${relayPath}`, method: "POST", headers: GM_HEADERS },
      ];
    }),
  ),
  [
    "/honda/platform/api/v3/inventoryAndDealers",
    {
      target: "https://automobiles.honda.com/platform/api/v3/inventoryAndDealers",
      method: "GET",
      headers: BASE_HEADERS,
      query: new Set([
        "productDivisionCode",
        "modelYear",
        "modelGroup",
        "zipCode",
        "maxDealers",
        "preferredDealerId",
        "showOnlineRetailingURL",
      ]),
    },
  ],
  [
    "/nissan/graphql",
    { target: "https://graphql.nissanusa.com/graphql", method: "POST", headers: BASE_HEADERS },
  ],
]);
const QUERY_VALUE = new RegExp(`^[A-Za-z0-9_-]{0,${MAX_QUERY_VALUE_LENGTH}}$`);
const RESPONSE_HEADERS = ["content-type", "retry-after"];
const ENCODER = new TextEncoder();

function relayHeaders() {
  return new Headers({ "x-evf-relay": "upstream", "cache-control": "no-store" });
}

function error(status, code) {
  return Response.json({ error: { code } }, { status, headers: relayHeaders() });
}

// Constant time in the key's length; a length mismatch still walks the expected key.
function keysMatch(given, expected) {
  const a = ENCODER.encode(given);
  const b = ENCODER.encode(expected);
  let diff = a.length ^ b.length;
  for (let i = 0; i < b.length; i++) diff |= (a[i] ?? 0) ^ b[i];
  return diff === 0;
}

// Re-encodes the query from allow-listed names only; null when anything else is present, a name
// repeats or a value leaves the plain token alphabet. Routes without an allow-list take no query.
function relayQuery(url, allowed) {
  if (allowed === undefined) return url.search === "" ? "" : null;
  const out = new URLSearchParams();
  for (const [name, value] of url.searchParams) {
    if (!allowed.has(name) || out.has(name) || !QUERY_VALUE.test(value)) return null;
    out.append(name, value);
  }
  const query = out.toString();
  return query === "" ? "" : `?${query}`;
}

// Reads at most MAX_BODY_BYTES; returns null as soon as the body grows past it.
async function readCappedBody(request) {
  const declared = request.headers.get("content-length");
  if (declared !== null && !(Number(declared) <= MAX_BODY_BYTES)) return null;
  if (request.body === null) return new Uint8Array(0);
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY_BYTES) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const body = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return body;
}

export default {
  async fetch(request, env) {
    const expected = env.RELAY_KEY;
    if (typeof expected !== "string" || !expected.trim()) {
      return error(503, "RELAY_NOT_CONFIGURED");
    }
    if (!keysMatch(request.headers.get(RELAY_KEY_HEADER) ?? "", expected)) {
      return error(401, "UNAUTHORIZED");
    }

    const url = new URL(request.url);
    const route = ROUTES.get(url.pathname);
    if (route === undefined || (route.query === undefined && url.search)) {
      return error(404, "NOT_RELAYED");
    }
    if (request.method !== route.method) return error(405, "METHOD_NOT_ALLOWED");
    const query = relayQuery(url, route.query);
    if (query === null) return error(400, "QUERY_NOT_ALLOWED");

    // GET routes forward no body, so theirs is never read.
    let body;
    if (route.method === "POST") {
      body = await readCappedBody(request);
      if (body === null) return error(413, "BODY_TOO_LARGE");
    }

    const headers = new Headers();
    for (const name of route.headers) {
      const value = request.headers.get(name);
      if (value !== null) headers.set(name, value);
    }

    let upstream;
    try {
      upstream = await fetch(route.target + query, {
        method: route.method,
        headers,
        body,
        redirect: "manual",
      });
    } catch {
      return error(502, "UPSTREAM_FETCH_FAILED");
    }

    const out = relayHeaders();
    for (const name of RESPONSE_HEADERS) {
      const value = upstream.headers.get(name);
      if (value !== null) out.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: out });
  },
};

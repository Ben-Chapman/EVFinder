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

// GM AEC relay (§9 Q41): GM rejects requests from Google Cloud egress, so the API sends its
// Chevrolet, GMC and Cadillac calls here and this Worker forwards them unchanged from
// Cloudflare's network. It forwards only the three AEC endpoints the GM adapter uses, only for
// callers holding the relay key, and adds no browser identity of its own.

import { MAX_BODY_BYTES, RELAY_KEY_HEADER } from "./limits.js";

// Relay path -> GM URL. Built from constants only, so a caller can never choose the target.
const ROUTES = new Map(
  ["chevrolet", "gmc", "cadillac"].flatMap((brand) =>
    [
      "/aec-cp-discovery-api/p/v1/vehicles/search",
      "/aec-cp-discovery-api/p/v1/vehicles/facets",
      "/aec-cp-ims-apigateway/p/v1/vehicles/detail",
    ].map((path) => {
      const relayPath = `/${brand}/shopping/api${path}`;
      return [relayPath, `https://www.${brand}.com${relayPath}`];
    }),
  ),
);
// The GM adapter's own headers (UPS-002); everything else the caller sends is dropped.
const FORWARDED_HEADERS = [
  "accept",
  "content-type",
  "user-agent",
  "oemid",
  "programid",
  "tenantid",
  "dealerid",
  "client",
];
const RESPONSE_HEADERS = ["content-type", "retry-after"];
const ENCODER = new TextEncoder();

function relayHeaders() {
  return new Headers({ "x-evf-relay": "gm", "cache-control": "no-store" });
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
    const target = ROUTES.get(url.pathname);
    if (target === undefined || url.search) return error(404, "NOT_RELAYED");
    if (request.method !== "POST") return error(405, "METHOD_NOT_ALLOWED");

    const body = await readCappedBody(request);
    if (body === null) return error(413, "BODY_TOO_LARGE");

    const headers = new Headers();
    for (const name of FORWARDED_HEADERS) {
      const value = request.headers.get(name);
      if (value !== null) headers.set(name, value);
    }

    let upstream;
    try {
      upstream = await fetch(target, { method: "POST", headers, body, redirect: "manual" });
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

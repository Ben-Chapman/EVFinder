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

const BRANDS = new Set(["chevrolet", "gmc", "cadillac"]);
const AEC_PATHS = new Set([
  "/aec-cp-discovery-api/p/v1/vehicles/search",
  "/aec-cp-discovery-api/p/v1/vehicles/facets",
  "/aec-cp-ims-apigateway/p/v1/vehicles/detail",
]);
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
const PATH_RE = /^\/(chevrolet|gmc|cadillac)\/shopping\/api(\/.+)$/;

function error(status, code) {
  return Response.json({ error: { code } }, { status, headers: { "x-evf-relay": "gm" } });
}

function keysMatch(given, expected) {
  const enc = new TextEncoder();
  const a = enc.encode(given);
  const b = enc.encode(expected);
  let diff = a.length ^ b.length;
  for (let i = 0; i < b.length; i++) diff |= (a[i] ?? 0) ^ b[i];
  return diff === 0;
}

export default {
  async fetch(request, env) {
    const expected = env.RELAY_KEY;
    if (!expected) return error(503, "RELAY_NOT_CONFIGURED");
    if (!keysMatch(request.headers.get(RELAY_KEY_HEADER) ?? "", expected)) {
      return error(401, "UNAUTHORIZED");
    }

    const url = new URL(request.url);
    const match = PATH_RE.exec(url.pathname);
    if (!match || !BRANDS.has(match[1]) || !AEC_PATHS.has(match[2]) || url.search) {
      return error(404, "NOT_RELAYED");
    }
    if (request.method !== "POST") return error(405, "METHOD_NOT_ALLOWED");

    const body = await request.arrayBuffer();
    if (body.byteLength > MAX_BODY_BYTES) return error(413, "BODY_TOO_LARGE");

    const headers = new Headers();
    for (const name of FORWARDED_HEADERS) {
      const value = request.headers.get(name);
      if (value !== null) headers.set(name, value);
    }

    const upstream = await fetch(`https://www.${match[1]}.com${url.pathname}`, {
      method: "POST",
      headers,
      body,
      redirect: "manual",
    });

    const out = new Headers({ "x-evf-relay": "gm" });
    for (const name of ["content-type", "retry-after"]) {
      const value = upstream.headers.get(name);
      if (value !== null) out.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: out });
  },
};

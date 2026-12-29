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

// Run: npm test (in relay/upstream-relay)
import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';

import { MAX_BODY_BYTES, RELAY_KEY_HEADER } from '../src/limits.js';
import worker from '../src/worker.js';

const KEY = 'test-relay-key';
const ENV = { RELAY_KEY: KEY };
const SEARCH = '/chevrolet/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search';

let calls;
const realFetch = globalThis.fetch;

beforeEach(() => {
	calls = [];
	globalThis.fetch = async (url, init) => {
		calls.push({ url, init });
		return new Response('{"data":{"count":1}}', {
			status: 200,
			headers: { 'content-type': 'application/json', 'set-cookie': 'a=b', server: 'akamai' }
		});
	};
});

afterEach(() => {
	globalThis.fetch = realFetch;
});

function relayRequest(path, { key = KEY, method = 'POST', headers = {}, body = '{}' } = {}) {
	const h = new Headers(headers);
	if (key !== null) h.set(RELAY_KEY_HEADER, key);
	return new Request(`https://relay.example.workers.dev${path}`, {
		method,
		headers: h,
		body: method === 'GET' ? undefined : body
	});
}

test("forwards an AEC search to the brand host with only the adapter's headers", async () => {
	const res = await worker.fetch(
		relayRequest(SEARCH, {
			headers: {
				'content-type': 'application/json',
				'user-agent': 'python-httpx2/1.0',
				oemId: 'GM',
				programId: 'CHEVROLET',
				client: 'T1_VSR',
				cookie: 'session=1',
				'x-forwarded-for': '10.0.0.1'
			},
			body: '{"filters":{}}'
		}),
		ENV
	);
	assert.equal(res.status, 200);
	assert.equal(await res.text(), '{"data":{"count":1}}');
	assert.equal(res.headers.get('content-type'), 'application/json');
	assert.equal(res.headers.get('set-cookie'), null);

	assert.equal(calls.length, 1);
	const { url, init } = calls[0];
	assert.equal(url, 'https://www.chevrolet.com' + SEARCH);
	assert.equal(init.redirect, 'manual');
	assert.equal(new TextDecoder().decode(init.body), '{"filters":{}}');
	const sent = Object.fromEntries(init.headers.entries());
	assert.deepEqual(sent, {
		client: 'T1_VSR',
		'content-type': 'application/json',
		oemid: 'GM',
		programid: 'CHEVROLET',
		'user-agent': 'python-httpx2/1.0'
	});
});

test('relays search, facets and detail for each GM brand, uncached', async () => {
	for (const brand of ['chevrolet', 'gmc', 'cadillac']) {
		for (const endpoint of [
			'aec-cp-discovery-api/p/v1/vehicles/search',
			'aec-cp-discovery-api/p/v1/vehicles/facets',
			'aec-cp-ims-apigateway/p/v1/vehicles/detail'
		]) {
			const path = `/${brand}/shopping/api/${endpoint}`;
			const res = await worker.fetch(relayRequest(path), ENV);
			assert.equal(res.status, 200, path);
			assert.equal(res.headers.get('cache-control'), 'no-store');
			assert.equal(calls.at(-1).url, `https://www.${brand}.com${path}`);
		}
	}
	assert.equal(calls.length, 9);
});

test('passes upstream errors through unchanged', async () => {
	globalThis.fetch = async () =>
		new Response('denied', { status: 403, headers: { 'retry-after': '60' } });
	const res = await worker.fetch(relayRequest(SEARCH), ENV);
	assert.equal(res.status, 403);
	assert.equal(res.headers.get('retry-after'), '60');
	assert.equal(await res.text(), 'denied');
});

test('returns a GM redirect as-is without its Location', async () => {
	globalThis.fetch = async () =>
		new Response(null, { status: 302, headers: { location: 'https://evil.example/' } });
	const res = await worker.fetch(relayRequest(SEARCH), ENV);
	assert.equal(res.status, 302);
	assert.equal(res.headers.get('location'), null);
});

test('answers a JSON 502 when GM cannot be reached', async () => {
	globalThis.fetch = async () => {
		throw new TypeError('network down');
	};
	const res = await worker.fetch(relayRequest(SEARCH), ENV);
	assert.equal(res.status, 502);
	assert.equal(res.headers.get('x-evf-relay'), 'upstream');
	assert.deepEqual(await res.json(), { error: { code: 'UPSTREAM_FETCH_FAILED' } });
});

test('rejects a missing or wrong key without calling GM', async () => {
	for (const key of [null, '', 'wrong', KEY + 'x']) {
		const res = await worker.fetch(relayRequest(SEARCH, { key }), ENV);
		assert.equal(res.status, 401);
	}
	assert.equal(calls.length, 0);
});

test('refuses to run without a configured key', async () => {
	for (const env of [{}, { RELAY_KEY: '' }, { RELAY_KEY: '  ' }]) {
		const res = await worker.fetch(relayRequest(SEARCH, { key: env.RELAY_KEY ?? '' }), env);
		assert.equal(res.status, 503);
	}
	assert.equal(calls.length, 0);
});

test('relays nothing outside the three AEC endpoints of the three GM brands', async () => {
	for (const path of [
		'/buick/shopping/api/aec-cp-discovery-api/p/v1/vehicles/search',
		'/chevrolet/shopping/api/aec-cp-discovery-api/p/v1/vehicles/other',
		SEARCH + '/extra',
		'/chevrolet/aec-cp-discovery-api/p/v1/vehicles/search',
		'/',
		'/' + SEARCH,
		SEARCH + '/',
		SEARCH + '?redirect=https://example.com'
	]) {
		const res = await worker.fetch(relayRequest(path), ENV);
		assert.equal(res.status, 404, path);
	}
	assert.equal(calls.length, 0);
});

test('rejects other methods and oversized bodies', async () => {
	assert.equal((await worker.fetch(relayRequest(SEARCH, { method: 'GET' }), ENV)).status, 405);
	const big = 'x'.repeat(MAX_BODY_BYTES + 1);
	assert.equal((await worker.fetch(relayRequest(SEARCH, { body: big }), ENV)).status, 413);
	assert.equal(calls.length, 0);

	const declared = relayRequest(SEARCH, {
		headers: { 'content-length': String(MAX_BODY_BYTES + 1) }
	});
	assert.equal((await worker.fetch(declared, ENV)).status, 413);
	assert.equal(calls.length, 0);

	const exact = 'x'.repeat(MAX_BODY_BYTES);
	assert.equal((await worker.fetch(relayRequest(SEARCH, { body: exact }), ENV)).status, 200);
});

test('stops reading a chunked body once it passes the limit', async () => {
	let pulled = 0;
	const chunk = new Uint8Array(4096);
	const stream = new ReadableStream({
		pull(controller) {
			pulled += 1;
			controller.enqueue(chunk);
		}
	});
	const request = new Request(`https://relay.example.workers.dev${SEARCH}`, {
		method: 'POST',
		headers: { [RELAY_KEY_HEADER]: KEY },
		body: stream,
		duplex: 'half'
	});
	assert.equal(request.headers.get('content-length'), null);
	const res = await worker.fetch(request, ENV);
	assert.equal(res.status, 413);
	assert.ok(pulled <= MAX_BODY_BYTES / chunk.byteLength + 2, `pulled ${pulled} chunks`);
	assert.equal(calls.length, 0);
});

const HONDA_PATH = '/platform/api/v3/inventoryAndDealers';
const HONDA = `/honda${HONDA_PATH}`;
const HONDA_QUERY =
	'productDivisionCode=A&modelYear=2026&modelGroup=prologue&zipCode=90210' +
	'&maxDealers=50&preferredDealerId=&showOnlineRetailingURL=true';
const NISSAN = '/nissan/graphql';
const VOLVO = '/volvo/graphql';
const CHROME_UA =
	'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/160.0.0.0 Safari/537.36';

test('forwards a Honda inventory GET with its allow-listed query and only base headers', async () => {
	const res = await worker.fetch(
		relayRequest(`${HONDA}?${HONDA_QUERY}`, {
			method: 'GET',
			headers: { accept: 'application/json', 'user-agent': CHROME_UA, cookie: 'a=b', oemId: 'GM' }
		}),
		ENV
	);
	assert.equal(res.status, 200);
	assert.equal(calls.length, 1);
	const { url, init } = calls[0];
	assert.equal(url, `https://automobiles.honda.com${HONDA_PATH}?${HONDA_QUERY}`);
	assert.equal(init.method, 'GET');
	assert.equal(init.body, undefined);
	assert.equal(init.redirect, 'manual');
	assert.deepEqual(Object.fromEntries(init.headers.entries()), {
		accept: 'application/json',
		'user-agent': CHROME_UA
	});
});

test('re-encodes the Honda query instead of passing the raw string', async () => {
	const res = await worker.fetch(
		relayRequest(`${HONDA}?zipCode=%39%30210&modelYear=2026`, { method: 'GET' }),
		ENV
	);
	assert.equal(res.status, 200);
	assert.equal(
		calls[0].url,
		`https://automobiles.honda.com${HONDA_PATH}?zipCode=90210&modelYear=2026`
	);

	await worker.fetch(relayRequest(`${HONDA}?`, { method: 'GET' }), ENV);
	assert.equal(calls[1].url, `https://automobiles.honda.com${HONDA_PATH}`);
});

test('rejects Honda queries with unknown or repeated names or unsafe values', async () => {
	for (const query of [
		`${HONDA_QUERY}&callback=x`,
		'zipCode=90210&zipCode=10001',
		'zipCode=90210%26maxDealers%3D500',
		'zipCode=../../x',
		'zipCode=' + '9'.repeat(33),
		'zipcode=90210',
		'zipCode=90210&=1'
	]) {
		const res = await worker.fetch(relayRequest(`${HONDA}?${query}`, { method: 'GET' }), ENV);
		assert.equal(res.status, 400, query);
		assert.deepEqual(await res.json(), { error: { code: 'QUERY_NOT_ALLOWED' } });
	}
	assert.equal(calls.length, 0);
});

test('accepts Honda only as GET and Nissan/Volvo only as POST', async () => {
	assert.equal((await worker.fetch(relayRequest(`${HONDA}?${HONDA_QUERY}`), ENV)).status, 405);
	assert.equal((await worker.fetch(relayRequest(NISSAN, { method: 'GET' }), ENV)).status, 405);
	assert.equal((await worker.fetch(relayRequest(VOLVO, { method: 'GET' }), ENV)).status, 405);
	assert.equal(calls.length, 0);
});

test('forwards a Nissan GraphQL POST to the fixed target and refuses a query string', async () => {
	const body = '{"operationName":"getInventory"}';
	const res = await worker.fetch(
		relayRequest(NISSAN, {
			headers: { 'content-type': 'application/json', 'user-agent': CHROME_UA, 'x-api-key': 'k' },
			body
		}),
		ENV
	);
	assert.equal(res.status, 200);
	const { url, init } = calls[0];
	assert.equal(url, 'https://graphql.nissanusa.com/graphql');
	assert.equal(init.method, 'POST');
	assert.equal(new TextDecoder().decode(init.body), body);
	assert.deepEqual(Object.fromEntries(init.headers.entries()), {
		'content-type': 'application/json',
		'user-agent': CHROME_UA
	});

	assert.equal((await worker.fetch(relayRequest(`${NISSAN}?operationName=x`), ENV)).status, 404);
	assert.equal(
		(await worker.fetch(relayRequest(NISSAN, { body: 'x'.repeat(MAX_BODY_BYTES + 1) }), ENV))
			.status,
		413
	);
	assert.equal(calls.length, 1);
});

test('requires the key on the Honda, Nissan and Volvo routes too', async () => {
	assert.equal(
		(await worker.fetch(relayRequest(`${HONDA}?${HONDA_QUERY}`, { method: 'GET', key: null }), ENV))
			.status,
		401
	);
	assert.equal((await worker.fetch(relayRequest(NISSAN, { key: 'wrong' }), ENV)).status, 401);
	assert.equal((await worker.fetch(relayRequest(VOLVO, { key: 'wrong' }), ENV)).status, 401);
	assert.equal(calls.length, 0);
});

test('forwards a Volvo GraphQL POST with only base and Volvo client headers and refuses queries', async () => {
	const body = '{"operationName":"VolvoStockCarsSearch"}';
	const res = await worker.fetch(
		relayRequest(VOLVO, {
			headers: {
				accept: 'application/json',
				'content-type': 'application/json',
				'user-agent': 'python-httpx2/1.0',
				'apollographql-client-name': 'site-navigation',
				'federated-graph-client-name': 'site-navigation',
				'federated-graph-client-key': 'public-nav-key',
				cookie: 'session=1',
				oemId: 'GM'
			},
			body
		}),
		ENV
	);
	assert.equal(res.status, 200);
	const { url, init } = calls[0];
	assert.equal(url, 'https://www.volvocars.com/api/graphql');
	assert.equal(init.method, 'POST');
	assert.equal(init.redirect, 'manual');
	assert.equal(new TextDecoder().decode(init.body), body);
	assert.deepEqual(Object.fromEntries(init.headers.entries()), {
		accept: 'application/json',
		'apollographql-client-name': 'site-navigation',
		'content-type': 'application/json',
		'federated-graph-client-key': 'public-nav-key',
		'federated-graph-client-name': 'site-navigation',
		'user-agent': 'python-httpx2/1.0'
	});

	assert.equal((await worker.fetch(relayRequest(`${VOLVO}?operationName=x`), ENV)).status, 404);
	assert.equal(
		(await worker.fetch(relayRequest(VOLVO, { body: 'x'.repeat(MAX_BODY_BYTES + 1) }), ENV)).status,
		413
	);
	assert.equal(calls.length, 1);
});

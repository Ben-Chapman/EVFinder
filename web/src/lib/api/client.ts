/**
 * Copyright (C) 2023 - 2026 Ben Chapman
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

// Typed same-origin API client (API-001..005, DET-002, DET-005, MSG-003, URL-008).
import { candidateMakes, normalizeVin, type WmiTable } from '../vin/wmi.ts';
import { mapCatalogResponse, mapInventoryResponse, mapVinDetailResponse } from './mappers.ts';
import type {
	ApiErrorInfo,
	ApiInventoryResponse,
	ApiVinDetailResponse,
	CatalogLookup,
	CatalogResponse,
	ClientErrorIn,
	ErrorEnvelope,
	UiInventoryResponse,
	UiVinDetail
} from './types.ts';

export const DEFAULT_TIMEOUT_MS = 35_000; // SRCH-006: upstream 30s budget + margin
const CLIENT_ERROR_TIMEOUT_MS = 3_000; // MSG-003
const CLIENT_ERROR_DEDUP_MS = 10_000; // MSG-003

export class ApiError extends Error implements ApiErrorInfo {
	readonly status: number;
	readonly code: string;
	readonly detail?: unknown;
	readonly requestId?: string;
	readonly retryable: boolean;

	constructor(info: ApiErrorInfo) {
		super(info.message);
		this.name = 'ApiError';
		this.status = info.status;
		this.code = info.code;
		this.detail = info.detail;
		this.requestId = info.requestId;
		this.retryable = info.retryable;
	}
}

export function isAbortError(err: unknown): boolean {
	return (
		(err instanceof DOMException && err.name === 'AbortError') ||
		(err instanceof Error && err.name === 'AbortError')
	);
}

function isRetryableStatus(status: number): boolean {
	return status === 429 || status === 502 || status === 503 || status === 504 || status >= 500;
}

async function parseErrorResponse(res: Response): Promise<ApiError> {
	let code = `HTTP_${res.status}`;
	let message =
		res.status >= 500
			? 'The inventory service is temporarily unavailable.'
			: `Request failed (${res.status}).`;
	let detail: unknown;
	let requestId: string | undefined;

	try {
		const ct = res.headers.get('content-type') ?? '';
		if (ct.includes('json')) {
			const body = (await res.json()) as Partial<ErrorEnvelope>;
			if (body.error && typeof body.error === 'object') {
				if (typeof body.error.code === 'string' && body.error.code) code = body.error.code;
				if (typeof body.error.message === 'string' && body.error.message) {
					message = body.error.message;
				}
				if ('detail' in body.error) detail = body.error.detail;
				if (typeof body.error.requestId === 'string') requestId = body.error.requestId;
			}
		}
	} catch {
		// Ignore malformed error body and fall back to status defaults.
	}

	return new ApiError({
		status: res.status,
		code,
		message,
		detail,
		requestId,
		retryable: isRetryableStatus(res.status) && code !== 'MAKE_DISABLED'
	});
}

async function fetchWithTimeout(
	url: string,
	init: RequestInit,
	opts: { fetchImpl?: typeof fetch; signal?: AbortSignal; timeoutMs?: number } = {}
): Promise<Response> {
	const fetchImpl = opts.fetchImpl ?? globalThis.fetch;
	const timeoutMs = opts.timeoutMs ?? DEFAULT_TIMEOUT_MS;
	const controller = new AbortController();
	let timedOut = false;

	const onExternalAbort = () => controller.abort();
	if (opts.signal) {
		if (opts.signal.aborted) {
			controller.abort();
		} else {
			opts.signal.addEventListener('abort', onExternalAbort, { once: true });
		}
	}

	const timer =
		timeoutMs > 0
			? setTimeout(() => {
					timedOut = true;
					controller.abort();
				}, timeoutMs)
			: null;

	try {
		return await fetchImpl(url, { ...init, signal: controller.signal });
	} catch (err) {
		if (timedOut) {
			throw new ApiError({
				status: 504,
				code: 'UPSTREAM_TIMEOUT',
				message: 'The request timed out before the manufacturer responded.',
				retryable: true
			});
		}
		if (opts.signal?.aborted || isAbortError(err)) {
			const abortErr = new Error('The operation was aborted.');
			abortErr.name = 'AbortError';
			throw abortErr;
		}
		throw new ApiError({
			status: 0,
			code: 'NETWORK_ERROR',
			message: 'Could not reach the inventory service. Check your connection and retry.',
			retryable: true
		});
	} finally {
		if (timer != null) clearTimeout(timer);
		opts.signal?.removeEventListener('abort', onExternalAbort);
	}
}

// ---------- Catalog (API-001) ----------

let catalogCache: Promise<CatalogLookup> | null = null;

export function clearCatalogCache(): void {
	catalogCache = null;
}

export function fetchCatalog(opts: {
	fetchImpl?: typeof fetch;
	signal?: AbortSignal;
	force?: boolean;
	timeoutMs?: number;
} = {}): Promise<CatalogLookup> {
	if (!opts.force && catalogCache) return catalogCache;

	const pending = (async () => {
		const res = await fetchWithTimeout(
			'/api/v1/catalog',
			{ method: 'GET', headers: { Accept: 'application/json' } },
			opts
		);
		if (!res.ok) throw await parseErrorResponse(res);
		const data = (await res.json()) as CatalogResponse;
		return mapCatalogResponse(data);
	})();

	catalogCache = pending;
	pending.catch(() => {
		if (catalogCache === pending) catalogCache = null;
	});
	return pending;
}

// ---------- Inventory (API-003) ----------

export async function fetchInventory(
	makeSlug: string,
	modelSlug: string,
	zip: string,
	radius: number,
	opts: { fetchImpl?: typeof fetch; signal?: AbortSignal; timeoutMs?: number } = {}
): Promise<UiInventoryResponse> {
	const params = new URLSearchParams();
	params.set('zip', zip);
	params.set('radius', String(radius));
	const url = `/api/v1/inventory/${encodeURIComponent(makeSlug)}/${encodeURIComponent(modelSlug)}?${params.toString()}`;
	const res = await fetchWithTimeout(
		url,
		{ method: 'GET', headers: { Accept: 'application/json' } },
		opts
	);
	if (!res.ok) throw await parseErrorResponse(res);
	const data = (await res.json()) as ApiInventoryResponse;
	return mapInventoryResponse(data);
}

// ---------- VIN Detail (API-004, DET-002, DET-005, URL-008) ----------

const vinReadyCache = new Map<string, UiVinDetail>();
const vinInflight = new Map<string, Promise<UiVinDetail | null>>();

export function cachedVinDetail(vin: string): UiVinDetail | null {
	return vinReadyCache.get(normalizeVin(vin)) ?? null;
}

export function clearVinDetailCache(): void {
	vinReadyCache.clear();
	vinInflight.clear();
}

export async function fetchVinDetail(
	makeSlug: string,
	vin: string,
	opts: {
		ref?: string | null;
		fetchImpl?: typeof fetch;
		signal?: AbortSignal;
		timeoutMs?: number;
	} = {}
): Promise<UiVinDetail | null> {
	const norm = normalizeVin(vin);
	const qs = opts.ref ? `?ref=${encodeURIComponent(opts.ref)}` : '';
	const url = `/api/v1/vin/${encodeURIComponent(makeSlug)}/${encodeURIComponent(norm)}${qs}`;
	const res = await fetchWithTimeout(
		url,
		{ method: 'GET', headers: { Accept: 'application/json' } },
		opts
	);
	if (res.status === 404) return null;
	if (!res.ok) throw await parseErrorResponse(res);
	const data = (await res.json()) as ApiVinDetailResponse;
	return mapVinDetailResponse(data, opts.ref ?? null);
}

export function loadVinDetail(
	vin: string,
	opts: {
		make?: string | null;
		ref?: string | null;
		fetchImpl?: typeof fetch;
		signal?: AbortSignal;
		timeoutMs?: number;
		wmiTable?: WmiTable;
	} = {}
): Promise<UiVinDetail | null> {
	const norm = normalizeVin(vin);
	const hit = vinReadyCache.get(norm);
	if (hit) return Promise.resolve(hit);

	const explicitMake = opts.make?.trim().toLowerCase() || null;
	const ref = opts.ref ?? null;
	const inflightKey = `${explicitMake ?? '*'}:${norm}:${ref ?? ''}`;

	const existing = vinInflight.get(inflightKey);
	if (existing && !opts.signal) return existing;

	const run = (async (): Promise<UiVinDetail | null> => {
		if (explicitMake) {
			// URL-008: With explicit make, call once and never consult the WMI table.
			const detail = await fetchVinDetail(explicitMake, norm, {
				ref,
				fetchImpl: opts.fetchImpl,
				signal: opts.signal,
				timeoutMs: opts.timeoutMs
			});
			if (detail) vinReadyCache.set(norm, detail);
			return detail;
		}

		// URL-008: Bare ?vin= fallback tries WMI candidate makes in declared order.
		const candidates = candidateMakes(norm, opts.wmiTable);
		if (candidates.length === 0) return null;

		let transientError: ApiError | null = null;
		for (const candidate of candidates) {
			try {
				const detail = await fetchVinDetail(candidate, norm, {
					ref: null,
					fetchImpl: opts.fetchImpl,
					signal: opts.signal,
					timeoutMs: opts.timeoutMs
				});
				if (detail) {
					vinReadyCache.set(norm, detail);
					return detail;
				}
			} catch (err) {
				if (isAbortError(err)) throw err;
				if (err instanceof ApiError && err.code === 'MAKE_DISABLED') {
					// CAT-005 / URL-008: skip disabled candidate makes without blocking subsequent WMI matches.
					continue;
				}
				if (err instanceof ApiError && err.retryable) {
					transientError = err;
					continue;
				}
				throw err;
			}
		}

		// URL-008: If any candidate failed with 502/503/504 (or network error) and none answered 200,
		// show the retryable DET-005 error rather than claiming "not listed".
		if (transientError) throw transientError;
		return null;
	})();

	if (!opts.signal) {
		vinInflight.set(inflightKey, run);
		const cleanup = () => {
			if (vinInflight.get(inflightKey) === run) vinInflight.delete(inflightKey);
		};
		run.then(cleanup, cleanup);
	}

	return run;
}

// ---------- Client error reporting (MSG-003) ----------

const recentErrorReports = new Map<string, number>();

export function clearClientErrorThrottle(): void {
	recentErrorReports.clear();
}

export async function reportClientError(
	errorMessage: string,
	opts: {
		appVersion?: string;
		userAgent?: string;
		nowMs?: number;
		fetchImpl?: typeof fetch;
	} = {}
): Promise<boolean> {
	const trimmed = errorMessage.trim().slice(0, 4096);
	if (!trimmed) return false;

	const now = opts.nowMs ?? Date.now();
	const last = recentErrorReports.get(trimmed);
	if (last != null && now - last < CLIENT_ERROR_DEDUP_MS) {
		return false;
	}
	recentErrorReports.set(trimmed, now);

	const envVersion =
		typeof import.meta !== 'undefined' && import.meta.env?.VITE_APP_VERSION
			? String(import.meta.env.VITE_APP_VERSION)
			: undefined;

	const payload: ClientErrorIn = {
		errorMessage: trimmed,
		userAgent: (opts.userAgent ?? (typeof navigator !== 'undefined' ? navigator.userAgent : 'unknown')).slice(0, 1024),
		appVersion: (opts.appVersion ?? envVersion ?? '2.0.0').slice(0, 128)
	};

	try {
		await fetchWithTimeout(
			'/api/v1/client-errors',
			{
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body: JSON.stringify(payload)
			},
			{ fetchImpl: opts.fetchImpl, timeoutMs: CLIENT_ERROR_TIMEOUT_MS }
		);
		return true;
	} catch {
		// MSG-003: reporting failures never surface or block UI.
		return false;
	}
}

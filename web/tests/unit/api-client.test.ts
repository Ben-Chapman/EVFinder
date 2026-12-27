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

import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	ApiError,
	cachedVinDetail,
	clearCatalogCache,
	clearClientErrorThrottle,
	clearVinDetailCache,
	fetchCatalog,
	fetchInventory,
	isAbortError,
	loadVinDetail,
	reportClientError
} from '#lib/api/client.ts';
import {
	computeMapFitTarget,
	isDirect,
	isPdfUrl,
	mapColorFamily,
	mapDealer,
	pickMediaSrcset,
	resolveVehicleImage,
	safeHttpUrl,
	vehicleDisclaimer,
	vehicleDisclaimerSource
} from '#lib/api/mappers.ts';
import type {
	ApiInventoryResponse,
	ApiVinDetailResponse,
	CatalogResponse,
	ErrorEnvelope
} from '#lib/api/types.ts';

function jsonResponse(body: unknown, status = 200): Response {
	return new Response(JSON.stringify(body), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

const SAMPLE_CATALOG: CatalogResponse = {
	modelYearWindow: { first: 2025, last: 2027 },
	makes: [
		{
			slug: 'ford',
			name: 'Ford',
			brandColor: '#003478',
			enabled: false,
			notice: {
				title: 'Inventory Not Available',
				body: 'Temporarily disabled.',
				url: 'https://shop.ford.com'
			},
			models: [
				{
					slug: 'e-transit',
					displayName: 'E-Transit™',
					bodyStyle: 'Van',
					lifecycle: 'active',
					commercial: true,
					supportedYears: [2026],
					aliases: [],
					showcase: [],
					capabilities: {
						hasDetail: true,
						hasWindowSticker: false,
						hasDealerVdp: true,
						needsGeo: false
					},
					enabled: false
				},
				{
					slug: 'mustang-mach-e',
					displayName: 'Mustang Mach-E®',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2026],
					aliases: [],
					showcase: [],
					capabilities: {
						hasDetail: true,
						hasWindowSticker: false,
						hasDealerVdp: true,
						needsGeo: false
					},
					enabled: false
				}
			]
		},
		{
			slug: 'hyundai',
			name: 'Hyundai',
			brandColor: '#002c5f',
			enabled: true,
			models: [
				{
					slug: 'ioniq-5',
					displayName: 'IONIQ 5',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2025, 2026, 2027],
					aliases: ['ioniq5'],
					showcase: [{ file: '2023-ioniq5-2', focus: '42% 74%' }],
					capabilities: {
						hasDetail: true,
						hasWindowSticker: false,
						hasDealerVdp: true,
						needsGeo: false
					},
					enabled: true
				}
			]
		}
	]
};

const SAMPLE_INVENTORY: ApiInventoryResponse = {
	query: { make: 'hyundai', model: 'ioniq-5', zip: '90210', radius: 25 },
	vehicles: [
		{
			id: 'KM8KRDDF0SU123456',
			vin: 'KM8KRDDF0SU123456',
			make: 'Hyundai',
			makeSlug: 'hyundai',
			model: 'IONIQ 5',
			modelSlug: 'ioniq-5',
			modelVariant: null,
			modelYear: 2026,
			trim: 'Limited',
			exteriorColor: 'Atlas White',
			exteriorColorFamily: 'WHITE',
			exteriorSwatchHex: '#f2f2ef',
			interiorColor: 'Black',
			drivetrain: 'AWD',
			drivetrainLabel: 'All Wheel Drive',
			msrp: 57245,
			pricing: { advertised: 55995 },
			availability: { status: 'IN_STOCK', label: 'Dealer Stock', date: null },
			seller: { type: 'DEALER' },
			dealerCode: 'hyundai:CA123',
			distanceMiles: 7.1,
			upstreamDaysOnLot: 12,
			media: {
				primary: {
					url: 'https://s7d1.scene7.com/is/image/hyundai/ioniq5',
					profileUrl: null,
					kind: 'RENDER'
				},
				hotlinkOnly: true,
				attribution: null
			},
			links: {
				dealerVehiclePage: 'https://dealer.example.com/vdp/KM8KRDDF0SU123456',
				windowSticker: null,
				onlineSales: null
			},
			detailRef: 'opaque-ref-token',
			attribution: null
		}
	],
	dealers: {
		'hyundai:CA123': {
			name: 'Example Hyundai',
			code: 'CA123',
			address: '100 Example Blvd',
			city: 'Beverly Hills',
			state: 'CA',
			zip: '90210',
			phone: '+13105550100',
			websiteUrl: 'https://dealer.example.com',
			geo: { lat: 34.0736, lon: -118.4004, precision: 'EXACT' }
		}
	},
	meta: {
		years: [2025, 2026, 2027],
		totalReported: 1,
		returned: 1,
		complete: true,
		warnings: [],
		unreportedFields: [],
		totalsAllowed: true,
		fetchedAt: '2026-12-07T12:00:00Z',
		source: 'hyundai'
	}
};

const SAMPLE_VIN_DETAIL: ApiVinDetailResponse = {
	id: 'KM8KRDDF0SU123456',
	vin: 'KM8KRDDF0SU123456',
	listing: {
		...SAMPLE_INVENTORY.vehicles[0],
		dealer: SAMPLE_INVENTORY.dealers['hyundai:CA123'],
		retrievedAt: '2026-12-07T12:00:00Z'
	},
	items: [
		{ section: 'Pricing', label: 'MSRP', value: '$57,245' },
		{ section: 'Pricing', label: 'Dealer Price', value: '$55,995' },
		{ section: 'Performance', label: 'Horsepower', value: '320 hp' },
		{ section: 'Drivetrain & range', label: 'EPA Est. Range', value: '260 miles' },
		{ section: 'Options & packages', label: 'Package', value: 'Cargo Net' },
		{ section: 'Specs & warranty', label: 'Empty value skipped', value: '   ' },
		{ section: null, label: 'Fallback section item', value: 'Present' }
	],
	links: {
		dealerVehiclePage: 'https://dealer.example.com/vdp/KM8KRDDF0SU123456',
		windowSticker: null,
		onlineSales: null
	},
	media: {
		primary: {
			url: 'https://s7d1.scene7.com/is/image/hyundai/ioniq5-vin',
			profileUrl: null,
			kind: 'RENDER'
		},
		angles: ['https://s7d1.scene7.com/is/image/hyundai/ioniq5-rear'],
		hotlinkOnly: true
	}
};

afterEach(() => {
	clearCatalogCache();
	clearVinDetailCache();
	clearClientErrorThrottle();
	vi.restoreAllMocks();
});

describe('api/client & mappers', () => {
	it('fetches and memoizes catalog, placing passenger models before commercial models', async () => {
		const fetchMock = vi.fn(async () => jsonResponse(SAMPLE_CATALOG));
		const first = await fetchCatalog({ fetchImpl: fetchMock });
		const second = await fetchCatalog({ fetchImpl: fetchMock });

		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(first).toBe(second);
		expect(first.selectableModels.map((m) => m.key)).toEqual(['hyundai/ioniq-5']);
		expect(first.models.filter((m) => m.makeSlug === 'ford').map((m) => m.modelSlug)).toEqual([
			'mustang-mach-e',
			'e-transit'
		]);
		expect(first.get('ford/mustang-mach-e')?.notice?.title).toBe('Inventory Not Available');
		expect(first.hasMake('hyundai')).toBe(true);
		expect(first.hasMake('unknown')).toBe(false);

		// Force refresh bypasses memoization
		await fetchCatalog({ fetchImpl: fetchMock, force: true });
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it('evicts failed catalog fetches from cache and parses ErrorEnvelope', async () => {
		const errBody: ErrorEnvelope = {
			error: {
				code: 'UPSTREAM_ERROR',
				message: 'Temporary failure',
				requestId: 'req-123'
			}
		};
		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(jsonResponse(errBody, 503))
			.mockResolvedValueOnce(jsonResponse(SAMPLE_CATALOG, 200));

		await expect(fetchCatalog({ fetchImpl: fetchMock })).rejects.toMatchObject({
			status: 503,
			code: 'UPSTREAM_ERROR',
			message: 'Temporary failure',
			requestId: 'req-123',
			retryable: true
		});

		const recovered = await fetchCatalog({ fetchImpl: fetchMock });
		expect(recovered.has('hyundai/ioniq-5')).toBe(true);
		expect(fetchMock).toHaveBeenCalledTimes(2);
	});

	it('fetches inventory from canonical same-origin URL and maps dealers, colors, and center', async () => {
		const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
			expect(String(input)).toBe('/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25');
			return jsonResponse(SAMPLE_INVENTORY);
		});

		const inv = await fetchInventory('hyundai', 'ioniq-5', '90210', 25, { fetchImpl: fetchMock });
		expect(inv.modelKey).toBe('hyundai/ioniq-5');
		expect(inv.vehicles).toHaveLength(1);
		expect(inv.vehicles[0].dealer.name).toBe('Example Hyundai');
		expect(inv.vehicles[0].exteriorFamily).toBe('white');
		expect(inv.vehicles[0].exteriorSwatch).toEqual({ hex: '#f2f2ef' });
		expect(inv.origin).toBeNull();
		expect(inv.center).toEqual({ lat: 34.0736, lon: -118.4004 });

		// When the server supplies meta.origin, UiInventoryResponse exposes origin and prefers it for center.
		const withOrigin: ApiInventoryResponse = {
			...SAMPLE_INVENTORY,
			dealers: {
				'hyundai:CA123': {
					...SAMPLE_INVENTORY.dealers['hyundai:CA123'],
					geo: { lat: null, lon: null, precision: 'NONE' }
				}
			},
			meta: {
				...SAMPLE_INVENTORY.meta,
				origin: { zip: '90210', lat: 34.10052, lng: -118.41463 }
			}
		};
		const originFetch = vi.fn(async () => jsonResponse(withOrigin));
		const invOrigin = await fetchInventory('hyundai', 'ioniq-5', '90210', 25, {
			fetchImpl: originFetch
		});
		expect(invOrigin.origin).toEqual({ zip: '90210', lat: 34.10052, lng: -118.41463 });
		expect(invOrigin.center).toEqual({ lat: 34.10052, lon: -118.41463 });
	});

	it('propagates AbortError and maps timeouts and network failures to ApiError', async () => {
		const controller = new AbortController();
		controller.abort();
		const abortFetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
			if (init?.signal?.aborted) {
				const err = new Error('aborted');
				err.name = 'AbortError';
				throw err;
			}
			return jsonResponse(SAMPLE_INVENTORY);
		});

		await expect(
			fetchInventory('hyundai', 'ioniq-5', '90210', 25, {
				fetchImpl: abortFetch,
				signal: controller.signal
			})
		).rejects.toSatisfy(isAbortError);

		const networkFetch = vi.fn(async () => {
			throw new TypeError('Failed to fetch');
		});
		await expect(
			fetchInventory('hyundai', 'ioniq-5', '90210', 25, { fetchImpl: networkFetch })
		).rejects.toMatchObject({
			code: 'NETWORK_ERROR',
			retryable: true
		});

		const slowFetch = vi.fn(
			(_url: RequestInfo | URL, init?: RequestInit) =>
				new Promise<Response>((_resolve, reject) => {
					init?.signal?.addEventListener('abort', () => {
						const err = new Error('aborted');
						err.name = 'AbortError';
						reject(err);
					});
				})
		);
		await expect(
			fetchInventory('hyundai', 'ioniq-5', '90210', 25, {
				fetchImpl: slowFetch,
				timeoutMs: 15
			})
		).rejects.toMatchObject({
			status: 504,
			code: 'UPSTREAM_TIMEOUT',
			retryable: true
		});
	});

	it('loads VIN detail with explicit make in 1 call without touching WMI and caches for session', async () => {
		const urls: string[] = [];
		const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
			urls.push(String(input));
			return jsonResponse(SAMPLE_VIN_DETAIL);
		});

		const detail = await loadVinDetail('km8krddf0su123456', {
			make: 'hyundai',
			ref: 'opaque-ref-token',
			fetchImpl: fetchMock
		});
		expect(urls).toEqual(['/api/v1/vin/hyundai/KM8KRDDF0SU123456?ref=opaque-ref-token']);
		expect(detail).not.toBeNull();
		expect(detail?.extracted).toEqual({ rangeMiles: 260, horsepower: 320 });
		expect(detail?.sections.Pricing).toHaveLength(2);
		expect(detail?.sections['Specs & warranty']).toHaveLength(1);
		expect(cachedVinDetail('KM8KRDDF0SU123456')).toBe(detail);

		// Repeat call is served from per-session cache without fetching
		const again = await loadVinDetail('KM8KRDDF0SU123456', {
			make: 'hyundai',
			ref: 'opaque-ref-token',
			fetchImpl: fetchMock
		});
		expect(again).toBe(detail);
		expect(fetchMock).toHaveBeenCalledTimes(1);
	});

	it('resolves bare ?vin= links via WMI candidates in declared order, skipping 404 and MAKE_DISABLED', async () => {
		const urls: string[] = [];
		const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			urls.push(url);
			if (url.includes('/vin/kia/')) {
				return jsonResponse(
					{ error: { code: 'VIN_NOT_LISTED', message: 'Not listed', requestId: 'r1' } },
					404
				);
			}
			return jsonResponse({ ...SAMPLE_VIN_DETAIL, vin: '5XYKRDDF0SU123456' });
		});

		const detail = await loadVinDetail('5XYKRDDF0SU123456', { fetchImpl: fetchMock });
		expect(urls).toEqual([
			'/api/v1/vin/kia/5XYKRDDF0SU123456',
			'/api/v1/vin/hyundai/5XYKRDDF0SU123456'
		]);
		expect(detail?.vin).toBe('5XYKRDDF0SU123456');

		// 503 MAKE_DISABLED on first WMI candidate must skip cleanly to the next candidate
		clearVinDetailCache();
		const disabledUrls: string[] = [];
		const disabledFirstMock = vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			disabledUrls.push(url);
			if (url.includes('/vin/kia/')) {
				return jsonResponse(
					{ error: { code: 'MAKE_DISABLED', message: 'Kia disabled', requestId: 'r-dis' } },
					503
				);
			}
			return jsonResponse({ ...SAMPLE_VIN_DETAIL, vin: '5XYKRDDF0SU654321' });
		});
		const detailAfterDisabled = await loadVinDetail('5XYKRDDF0SU654321', {
			fetchImpl: disabledFirstMock
		});
		expect(disabledUrls).toEqual([
			'/api/v1/vin/kia/5XYKRDDF0SU654321',
			'/api/v1/vin/hyundai/5XYKRDDF0SU654321'
		]);
		expect(detailAfterDisabled?.vin).toBe('5XYKRDDF0SU654321');

		// MAKE_DISABLED + 404 yields null ("not listed"), never a transient error
		clearVinDetailCache();
		const disabledAnd404 = vi
			.fn()
			.mockResolvedValueOnce(
				jsonResponse(
					{ error: { code: 'MAKE_DISABLED', message: 'Kia disabled', requestId: 'r-dis2' } },
					503
				)
			)
			.mockResolvedValueOnce(
				jsonResponse(
					{ error: { code: 'VIN_NOT_LISTED', message: 'Not listed', requestId: 'r-404' } },
					404
				)
			);
		expect(await loadVinDetail('5XYKRDDF0SU111222', { fetchImpl: disabledAnd404 })).toBeNull();
	});

	it('distinguishes 404 not-listed from 503 retryable error on both explicit make and WMI fallback', async () => {
		// Unknown WMI makes 0 calls and returns null
		const zeroFetch = vi.fn(async () => jsonResponse({}, 200));
		expect(await loadVinDetail('9ZZKRDDF0SU123456', { fetchImpl: zeroFetch })).toBeNull();
		expect(zeroFetch).not.toHaveBeenCalled();

		// All candidates 404 -> null ("not listed")
		const all404 = vi.fn(async () =>
			jsonResponse({ error: { code: 'VIN_UNRESOLVABLE', message: 'nope', requestId: 'r2' } }, 404)
		);
		expect(await loadVinDetail('5XYKRDDF0SU123456', { fetchImpl: all404 })).toBeNull();
		expect(all404).toHaveBeenCalledTimes(2);

		// First candidate 503, second 404 -> rejects with retryable ApiError (never claims "not listed")
		const transient503 = vi
			.fn()
			.mockResolvedValueOnce(
				jsonResponse(
					{ error: { code: 'UPSTREAM_ERROR', message: 'Upstream down', requestId: 'r3' } },
					503
				)
			)
			.mockResolvedValueOnce(
				jsonResponse(
					{ error: { code: 'VIN_NOT_LISTED', message: 'Not listed', requestId: 'r4' } },
					404
				)
			);
		await expect(
			loadVinDetail('5XYKRDDF0SU123456', { fetchImpl: transient503 })
		).rejects.toBeInstanceOf(ApiError);
		expect(cachedVinDetail('5XYKRDDF0SU123456')).toBeNull();
	});

	it('reports client errors with 10s dedup and swallows failures', async () => {
		const fetchMock = vi.fn(async () => jsonResponse({ status: 'OK' }, 202));
		expect(await reportClientError('Boom', { nowMs: 1000, fetchImpl: fetchMock })).toBe(true);
		expect(await reportClientError('Boom', { nowMs: 5000, fetchImpl: fetchMock })).toBe(false);
		expect(await reportClientError('Boom', { nowMs: 12000, fetchImpl: fetchMock })).toBe(true);
		expect(fetchMock).toHaveBeenCalledTimes(2);

		// When opts.appVersion is omitted, VITE_APP_VERSION is used.
		vi.stubEnv('VITE_APP_VERSION', 'v2.0.0-rc1');
		try {
			const verBodies: string[] = [];
			const verFetch = vi.fn(async (_url: RequestInfo | URL, init?: RequestInit) => {
				verBodies.push(String(init?.body ?? ''));
				return jsonResponse({ status: 'OK' }, 202);
			});
			expect(await reportClientError('Versioned err', { nowMs: 15000, fetchImpl: verFetch })).toBe(
				true
			);
			expect(JSON.parse(verBodies[0])).toMatchObject({ appVersion: 'v2.0.0-rc1' });
		} finally {
			vi.unstubAllEnvs();
		}

		const failFetch = vi.fn(async () => {
			throw new Error('offline');
		});
		expect(await reportClientError('Other error', { nowMs: 20000, fetchImpl: failFetch })).toBe(
			false
		);
	});

	it('maps color families, missing dealers, and image priority tiers', () => {
		expect(mapColorFamily('ORANGE_YELLOW')).toBe('other');
		expect(mapColorFamily('BLUE')).toBe('blue');
		expect(mapColorFamily(null)).toBeNull();

		const missingDealer = mapDealer(null, null);
		expect(missingDealer.name).toBe('Dealer not listed');
		expect(missingDealer.geo).toBeNull();

		const v = {
			modelKey: 'hyundai/ioniq-5',
			trim: 'Limited',
			exteriorColor: 'Atlas White',
			media: {
				kind: 'RENDER' as const,
				render: 'https://img.example/render.png',
				profile: 'https://img.example/profile.png',
				renderVariants: [
					{ width: 480, url: 'https://img.example/render?wid=480' },
					{ width: 640, url: 'https://img.example/render?wid=640' },
					{ width: 960, url: 'https://img.example/render?wid=960' },
					{ width: 1280, url: 'https://img.example/render?wid=1280' },
					{ width: 1600, url: 'https://img.example/render?wid=1600' }
				],
				profileVariants: [{ width: 960, url: 'https://img.example/profile?wid=960' }],
				hotlinkOnly: true,
				attribution: null
			}
		};
		const photos = [{ file: '2023-ioniq5-2', focus: '42% 74%' }];

		expect(resolveVehicleImage(v, { photos })).toEqual({
			tier: 'upstream',
			url: 'https://img.example/render.png',
			variants: v.media.renderVariants,
			kind: 'RENDER'
		});
		expect(resolveVehicleImage(v, { angle: 'profile', photos })).toEqual({
			tier: 'upstream',
			url: 'https://img.example/profile.png',
			variants: v.media.profileVariants,
			kind: 'RENDER'
		});
		expect(resolveVehicleImage(v, { failedUrl: 'https://img.example/render.png', photos })).toEqual(
			{
				tier: 'catalog',
				photo: photos[0]
			}
		);
		expect(
			resolveVehicleImage(v, { failedUrl: 'https://img.example/render.png', photos: [] })
		).toEqual({ tier: 'fallback' });

		// Responsive 1x/2x srcset per display slot (thumb, card, hero) and fallback without variants.
		expect(pickMediaSrcset(v.media.render, v.media.renderVariants, 'thumb')).toEqual({
			src: 'https://img.example/render?wid=480',
			srcset: 'https://img.example/render?wid=480 1x, https://img.example/render?wid=960 2x'
		});
		expect(pickMediaSrcset(v.media.render, v.media.renderVariants, 'card')).toEqual({
			src: 'https://img.example/render?wid=640',
			srcset: 'https://img.example/render?wid=640 1x, https://img.example/render?wid=1280 2x'
		});
		expect(pickMediaSrcset(v.media.render, v.media.renderVariants, 'hero')).toEqual({
			src: 'https://img.example/render?wid=960',
			srcset: 'https://img.example/render?wid=960 1x, https://img.example/render?wid=1600 2x'
		});
		expect(pickMediaSrcset(v.media.profile, v.media.profileVariants, 'card')).toEqual({
			src: 'https://img.example/profile?wid=960',
			srcset: undefined
		});
		expect(pickMediaSrcset('https://img.example/raw.png', undefined, 'card')).toEqual({
			src: 'https://img.example/raw.png',
			srcset: undefined
		});
	});

	it('computes map fit target for pins+origin, origin-only radius, pins-only, and fallback', () => {
		const bh = { lat: 34.10052, lng: -118.41463 };

		// 1. Origin + dealer pins: bounds strictly enclose both origin and every pin.
		const withPins = computeMapFitTarget(
			bh,
			[
				{ lat: 34.1808, lon: -118.4489 },
				{ lat: 34.0195, lon: -118.4912 }
			],
			25
		);
		expect(withPins.kind).toBe('bounds');
		if (withPins.kind === 'bounds') {
			expect(withPins.sw).toEqual([-118.4912, 34.0195]);
			expect(withPins.ne).toEqual([-118.41463, 34.1808]);
			expect(withPins.maxZoom).toBe(12);
		}

		// 2. Origin with zero geolocated dealers: centered symmetrically on origin at radius span.
		const originOnly = computeMapFitTarget(bh, [], 25);
		expect(originOnly.kind).toBe('bounds');
		if (originOnly.kind === 'bounds') {
			expect((originOnly.sw[0] + originOnly.ne[0]) / 2).toBeCloseTo(bh.lng, 5);
			expect((originOnly.sw[1] + originOnly.ne[1]) / 2).toBeCloseTo(bh.lat, 5);
			expect(originOnly.ne[1] - originOnly.sw[1]).toBeCloseTo((2 * 25) / 69.05, 4);
		}

		// 3. Unknown origin with geolocated pins: fits pins.
		const pinsOnly = computeMapFitTarget(null, [{ lat: 40.75, lon: -73.99 }], 25);
		expect(pinsOnly).toEqual({
			kind: 'bounds',
			sw: [-73.99, 40.75],
			ne: [-73.99, 40.75],
			maxZoom: 12
		});

		// 4. Neither origin nor pins: US fallback.
		expect(computeMapFitTarget(null, [], 25)).toEqual({
			kind: 'center',
			center: [-98.5795, 39.8283],
			zoom: 4
		});
	});

	it('sanitizes outbound URLs, detects PDF stickers, and resolves meta disclaimers & scopeLabel', () => {
		expect(safeHttpUrl('https://dealer.example.com/vdp?id=1')).toBe(
			'https://dealer.example.com/vdp?id=1'
		);
		expect(safeHttpUrl('http://dealer.example.com/buy')).toBe('http://dealer.example.com/buy');
		expect(safeHttpUrl('javascript:alert(1)')).toBeNull();
		expect(safeHttpUrl('data:text/html,hi')).toBeNull();
		expect(safeHttpUrl('   ')).toBeNull();
		expect(safeHttpUrl(null)).toBeNull();

		expect(isPdfUrl('https://cdn.example.com/monroney/1234.pdf')).toBe(true);
		expect(isPdfUrl('https://cdn.example.com/monroney/1234.PDF?token=1')).toBe(true);
		expect(isPdfUrl('https://cdn.example.com/window-sticker?vin=1234')).toBe(false);
		expect(isPdfUrl(null)).toBe(false);

		expect(
			vehicleDisclaimer(
				{ attribution: null },
				{ disclaimers: ['Dealer sets actual price.', 'Excludes tax.'] }
			)
		).toBe('Dealer sets actual price. Excludes tax.');
		expect(
			vehicleDisclaimer(
				{ attribution: { disclaimer: 'Vehicle-specific note.' } },
				{ disclaimers: ['Meta note.'] }
			)
		).toBe('Vehicle-specific note.');
		expect(vehicleDisclaimer({ attribution: null }, { disclaimers: [] })).toBeUndefined();

		expect(
			vehicleDisclaimerSource({ attribution: null }, { scopeLabel: 'Participating dealers' })
		).toBe('Scope: Participating dealers');
		expect(
			vehicleDisclaimerSource(
				{ attribution: { sourceLabel: 'Online sales' } },
				{ scopeLabel: 'Participating dealers' }
			)
		).toBe('Source: Online sales');
		expect(vehicleDisclaimerSource({ attribution: null }, { scopeLabel: null })).toBeUndefined();
	});

	it('handles MANUFACTURER_DIRECT sellers, 32-hex configIds, and non-retryable MODEL_DISABLED', async () => {
		expect(isDirect({ seller: { type: 'MANUFACTURER_DIRECT' } })).toBe(true);
		expect(isDirect({ seller: { type: 'DEALER' } })).toBe(false);

		const directDealer = mapDealer(null, null, { directMakeName: 'Rivian' });
		expect(directDealer).toMatchObject({
			code: 'direct',
			name: 'Rivian Direct',
			address: null,
			geo: null
		});
		expect(mapDealer(null, null).name).toBe('Dealer not listed');

		const configId = '945da45599a047cbd4a0c7144fa2b497';
		const urls: string[] = [];
		const directDetail: ApiVinDetailResponse = {
			...SAMPLE_VIN_DETAIL,
			id: configId,
			vin: null,
			listing: {
				...SAMPLE_VIN_DETAIL.listing,
				id: configId,
				vin: null,
				make: 'Rivian',
				makeSlug: 'rivian',
				model: 'R1S',
				modelSlug: 'r1s',
				seller: { type: 'MANUFACTURER_DIRECT' },
				dealerCode: null,
				dealer: null
			}
		};
		const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
			urls.push(String(input));
			return jsonResponse(directDetail);
		});

		const detail = await loadVinDetail(configId.toUpperCase(), {
			make: 'rivian',
			fetchImpl: fetchMock
		});
		expect(urls).toEqual([`/api/v1/vin/rivian/${configId}`]);
		expect(detail?.id).toBe(configId);
		expect(detail?.vin).toBeNull();
		expect(detail?.listing.dealer.name).toBe('Rivian Direct');
		expect(cachedVinDetail(configId)).toBe(detail);

		// Bare 32-hex configId without make makes zero calls (cannot resolve via WMI)
		clearVinDetailCache();
		const zeroFetch = vi.fn(async () => jsonResponse({}, 200));
		expect(await loadVinDetail(configId, { fetchImpl: zeroFetch })).toBeNull();
		expect(zeroFetch).not.toHaveBeenCalled();

		// MODEL_DISABLED 503 is non-retryable
		const modelDisabledFetch = vi.fn(async () =>
			jsonResponse(
				{ error: { code: 'MODEL_DISABLED', message: 'Coming soon', requestId: 'r-md' } },
				503
			)
		);
		await expect(
			fetchInventory('rivian', 'r2', '90210', 25, { fetchImpl: modelDisabledFetch })
		).rejects.toMatchObject({
			status: 503,
			code: 'MODEL_DISABLED',
			retryable: false
		});
	});
});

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

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '#lib/api/client.ts';
import { mapCatalogResponse } from '#lib/api/mappers.ts';
import type {
	CatalogLookup,
	CatalogResponse,
	UiInventoryResponse,
	UiVehicle
} from '#lib/api/types.ts';
import {
	CatalogState,
	photoSrc,
	photoSrcset,
	pickRandomModelKey,
	searchModels
} from '#lib/state/catalog.svelte.ts';
import {
	ResultsState,
	buildKey,
	dealerKey,
	effectivePrice,
	priceDelta
} from '#lib/state/results.svelte.ts';
import {
	FacetCollapseState,
	FiltersPanelState,
	MapDealersPanelState,
	ShortlistState,
	copyText,
	readStoredGroup,
	readStoredView,
	theme,
	toasts,
	writeStoredGroup,
	writeStoredView
} from '#lib/state/ui.svelte.ts';

const CATALOG_RESPONSE: CatalogResponse = {
	modelYearWindow: { first: 2025, last: 2027 },
	makes: [
		{
			slug: 'ford',
			name: 'Ford',
			brandColor: '#003478',
			enabled: false,
			notice: { title: 'Ford Unavailable', body: 'Temporarily disabled.' },
			models: [
				{
					slug: 'mustang-mach-e',
					displayName: 'Mustang Mach-E®',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2026],
					aliases: ['mach e'],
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
				},
				{
					slug: 'ioniq-6',
					displayName: 'IONIQ 6',
					bodyStyle: 'Sedan',
					lifecycle: 'winding-down',
					commercial: false,
					supportedYears: [2025],
					aliases: ['ioniq6'],
					showcase: [],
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

const testCatalog = mapCatalogResponse(CATALOG_RESPONSE);

function makeVehicle(overrides: Partial<UiVehicle> = {}): UiVehicle {
	const vin = overrides.vin !== undefined ? overrides.vin : 'KM8KRDDF0SU000001';
	const id = overrides.id ?? vin ?? '945da45599a047cbd4a0c7144fa2b497';
	return {
		id,
		vin,
		make: 'Hyundai',
		makeSlug: 'hyundai',
		model: 'IONIQ 5',
		modelSlug: 'ioniq-5',
		modelKey: 'hyundai/ioniq-5',
		modelVariant: null,
		modelYear: 2026,
		trim: 'Limited',
		exteriorColor: 'Atlas White',
		exteriorFamily: 'white',
		exteriorSwatch: { hex: '#f2f2ef' },
		interiorColor: 'Black',
		interiorSwatch: null,
		drivetrain: 'AWD',
		drivetrainLabel: 'All Wheel Drive',
		msrp: 56000,
		pricing: { advertised: 54000 },
		availability: { status: 'IN_STOCK', label: 'Dealer Stock', date: null },
		seller: { type: 'DEALER' },
		dealerCode: 'hyundai:CA001',
		dealer: {
			code: 'CA001',
			name: 'Alpha Hyundai',
			address: '100 Main St',
			city: 'Beverly Hills',
			state: 'CA',
			zip: '90210',
			phone: '+13105550100',
			websiteUrl: 'https://alpha.example.com',
			geo: { lat: 34.07, lon: -118.4, precision: 'EXACT' }
		},
		distanceMiles: 5.0,
		upstreamDaysOnLot: 8,
		links: {},
		media: {
			kind: 'RENDER',
			render: 'https://img.example/1.png',
			profile: null,
			hotlinkOnly: true,
			attribution: null
		},
		attribution: null,
		detailRef: 'ref-1',
		...overrides
	};
}

function makeInventory(
	modelKey: string,
	vehicles: UiVehicle[],
	overrides: Partial<UiInventoryResponse['meta']> = {}
): UiInventoryResponse {
	const [make, model] = modelKey.split('/');
	return {
		modelKey,
		make,
		model,
		zip: '90210',
		radius: 25,
		origin: { zip: '90210', lat: 34.10052, lng: -118.41463 },
		center: { lat: 34.07, lon: -118.4 },
		fetchedAt: '2026-12-07T12:00:00Z',
		meta: {
			years: [2025, 2026, 2027],
			totalReported: vehicles.length,
			returned: vehicles.length,
			complete: true,
			warnings: [],
			unreportedFields: [],
			totalsAllowed: true,
			fetchedAt: '2026-12-07T12:00:00Z',
			source: make,
			...overrides
		},
		vehicles
	};
}

describe('CatalogState', () => {
	it('loads catalog, exposes selectable models and fuzzy search, and formats photo URLs', async () => {
		const state = new CatalogState();
		const fetchImpl = vi.fn(
			async () =>
				new Response(JSON.stringify(CATALOG_RESPONSE), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
		);

		await state.load({ fetchImpl, force: true });
		expect(state.ready).toBe(true);
		expect(state.modelYearWindow).toEqual({ first: 2025, last: 2027 });
		expect(state.makes).toHaveLength(2);
		expect(state.models).toHaveLength(3);
		expect(state.byKey['hyundai/ioniq-5']?.model).toBe('IONIQ 5');
		expect(state.makeSlugs.has('hyundai')).toBe(true);
		expect(state.hasMake('ford')).toBe(true);
		expect(state.defaultModelKey).toBe('hyundai/ioniq-5');
		expect(state.selectableModels).toHaveLength(2);
		expect(state.has('ford/mustang-mach-e')).toBe(true);
		expect(state.search('ioniq5').map((m) => m.key)).toEqual(['hyundai/ioniq-5']);
		expect(state.search('sedan').map((m) => m.key)).toEqual(['hyundai/ioniq-6']);
		expect(state.search('nomatch')).toEqual([]);
		expect(searchModels(state.selectableModels, '').length).toBe(2);

		// Cached load returns without refetching
		await state.load({ fetchImpl });
		expect(fetchImpl).toHaveBeenCalledTimes(1);

		const photo = { file: '2023-ioniq5-2', focus: '42% 74%' };
		expect(photoSrc(photo, 480)).toBe('/img/models/2023-ioniq5-2-480.webp');
		expect(photoSrc(photo, 960)).toBe('/img/models/2023-ioniq5-2-960.webp');
		expect(photoSrc(photo, 480, 'avif')).toBe('/img/models/2023-ioniq5-2-480.avif');
		expect(photoSrcset(photo)).toBe(
			'/img/models/2023-ioniq5-2-480.webp 480w, /img/models/2023-ioniq5-2-960.webp 960w, /img/models/2023-ioniq5-2-1600.webp 1600w'
		);
		expect(photoSrcset(photo, 'avif')).toBe(
			'/img/models/2023-ioniq5-2-480.avif 480w, /img/models/2023-ioniq5-2-960.avif 960w, /img/models/2023-ioniq5-2-1600.avif 1600w'
		);

		// Error handling
		const failing = new CatalogState();
		const errFetch = vi.fn(
			async () =>
				new Response(
					JSON.stringify({ error: { code: 'INTERNAL_ERROR', message: 'Boom', requestId: 'r1' } }),
					{ status: 500, headers: { 'content-type': 'application/json' } }
				)
		);
		expect(await failing.load({ fetchImpl: errFetch, force: true })).toBeNull();
		expect(failing.status).toBe('error');
		expect(failing.error?.code).toBe('INTERNAL_ERROR');

		state.setCatalog(testCatalog);
		expect(state.ready).toBe(true);
		state.reset();
		expect(state.ready).toBe(false);
		expect(state.defaultModelKey).toBeNull();
	});

	it('defaultModelKey prefers the configured default and falls back when it is not selectable', () => {
		const withDefault = (defaultModelKey?: string): CatalogLookup =>
			mapCatalogResponse({ ...CATALOG_RESPONSE, ...(defaultModelKey ? { defaultModelKey } : {}) });

		expect(withDefault('hyundai/ioniq-6').defaultModelKey).toBe('hyundai/ioniq-6');
		// A disabled or unknown configured default is never preselected.
		expect(withDefault('ford/mustang-mach-e').defaultModelKey).toBe('hyundai/ioniq-5');
		expect(withDefault('hyundai/nope').defaultModelKey).toBe('hyundai/ioniq-5');
		expect(withDefault().defaultModelKey).toBe('hyundai/ioniq-5');
	});

	it('pickRandomModelKey draws uniformly from selectable models with photos, with clean fallbacks', () => {
		type ModelRow = CatalogResponse['makes'][number]['models'][number];
		const photo = { file: 'p', focus: '50% 50%' };
		const model = (slug: string, showcase: ModelRow['showcase'], enabled = true): ModelRow => ({
			slug,
			displayName: slug.toUpperCase(),
			bodyStyle: 'SUV',
			lifecycle: 'active',
			commercial: false,
			supportedYears: [2026],
			aliases: [],
			showcase,
			capabilities: {
				hasDetail: true,
				hasWindowSticker: false,
				hasDealerVdp: true,
				needsGeo: false
			},
			enabled
		});
		const build = (models: ModelRow[]) =>
			mapCatalogResponse({
				modelYearWindow: { first: 2025, last: 2027 },
				makes: [{ slug: 'acme', name: 'Acme', brandColor: '#000', enabled: true, models }]
			});

		const state = new CatalogState();
		state.setCatalog(
			build([model('a', [photo]), model('b', []), model('c', [photo]), model('d', [photo], false)])
		);
		// Only enabled models with photos are drawn (a, c); the rng slot picks between them.
		expect(state.pickRandomModelKey(() => 0)).toBe('acme/a');
		expect(state.pickRandomModelKey(() => 0.49)).toBe('acme/a');
		expect(state.pickRandomModelKey(() => 0.5)).toBe('acme/c');
		expect(state.pickRandomModelKey(() => 0.999)).toBe('acme/c');
		const seen = new Set(
			Array.from({ length: 20 }, (_, i) => state.pickRandomModelKey(() => i / 20))
		);
		expect(seen).toEqual(new Set(['acme/a', 'acme/c']));

		// No model has photos: any selectable model, never a disabled one.
		const photoless = new CatalogState();
		photoless.setCatalog(build([model('b', []), model('e', []), model('d', [photo], false)]));
		expect(photoless.pickRandomModelKey(() => 0)).toBe('acme/b');
		expect(photoless.pickRandomModelKey(() => 0.9)).toBe('acme/e');

		// Out-of-range rng stays in bounds; an empty selectable set falls back to the default key (null).
		expect(state.pickRandomModelKey(() => 1)).toBe('acme/c');
		expect(new CatalogState().pickRandomModelKey()).toBeNull();
		expect(pickRandomModelKey([], 'x/y')).toBe('x/y');
	});
});

describe('ResultsState', () => {
	it('skips disabled models with zero fetch calls and sets allDisabled', async () => {
		const fetcher = vi.fn();
		const state = new ResultsState({ catalog: testCatalog, fetchInventory: fetcher });

		await state.load({
			models: ['ford/mustang-mach-e'],
			zip: '10001',
			radius: 50,
			view: 'table',
			year: null
		});

		expect(fetcher).not.toHaveBeenCalled();
		expect(state.allDisabled).toBe(true);
		expect(state.allFailed).toBe(false);
		expect(state.noInventory).toBe(false);
		expect(state.loads['ford/mustang-mach-e']?.state).toBe('disabled');
	});

	it('aborts stale searches and discards late responses', async () => {
		let resolveFirst!: (v: UiInventoryResponse) => void;
		let capturedFirstSignal: AbortSignal | undefined;

		const fetcher = vi.fn(
			(
				make: string,
				model: string,
				zip: string,
				_radius: number,
				opts?: { signal?: AbortSignal }
			) => {
				if (zip === '90210') {
					capturedFirstSignal = opts?.signal;
					return new Promise<UiInventoryResponse>((resolve) => {
						resolveFirst = resolve;
					});
				}
				return Promise.resolve(
					makeInventory(`${make}/${model}`, [
						makeVehicle({ vin: 'KM8KRDDF0SU999999', msrp: 48000 })
					])
				);
			}
		);

		const state = new ResultsState({ catalog: testCatalog, fetchInventory: fetcher });
		const firstLoad = state.load({
			models: ['hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: null
		});
		const secondLoad = state.load({
			models: ['hyundai/ioniq-5'],
			zip: '10036',
			radius: 25,
			view: 'table',
			year: null
		});

		await secondLoad;
		expect(capturedFirstSignal?.aborted).toBe(true);

		// Stale search resolves late — must be discarded
		resolveFirst(makeInventory('hyundai/ioniq-5', [makeVehicle({ vin: 'KM8KRDDF0SU111111' })]));
		await firstLoad;

		expect(state.all.map((v) => v.vin)).toEqual(['KM8KRDDF0SU999999']);
	});

	it('isolates per-model errors and supports single-model retry and retryAll', async () => {
		const reported: string[] = [];
		let failIoniq6 = true;
		const fetcher = vi.fn(async (make: string, model: string) => {
			const key = `${make}/${model}`;
			if (key === 'hyundai/ioniq-6' && failIoniq6) {
				throw new ApiError({
					status: 502,
					code: 'UPSTREAM_ERROR',
					message: 'Upstream 502',
					retryable: true
				});
			}
			return makeInventory(key, [
				makeVehicle({
					vin: key === 'hyundai/ioniq-5' ? 'KM8KRDDF0SU000001' : 'KM8KRDDF0SU000002',
					modelKey: key,
					modelSlug: model
				})
			]);
		});

		const state = new ResultsState({
			catalog: testCatalog,
			fetchInventory: fetcher,
			reportError: (m) => reported.push(m)
		});

		await state.load({
			models: ['hyundai/ioniq-5', 'hyundai/ioniq-6'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: null
		});

		expect(state.allFailed).toBe(false);
		expect(state.loads['hyundai/ioniq-5']?.state).toBe('ready');
		expect(state.loads['hyundai/ioniq-6']?.state).toBe('error');
		expect(state.partialFailedModels).toEqual([
			expect.objectContaining({
				key: 'hyundai/ioniq-6',
				error: expect.objectContaining({ code: 'UPSTREAM_ERROR', message: 'Upstream 502' })
			})
		]);
		expect(state.all).toHaveLength(1);
		expect(reported).toHaveLength(1);

		// Retry only the failed model
		failIoniq6 = false;
		fetcher.mockClear();
		await state.retry('hyundai/ioniq-6');
		expect(fetcher).toHaveBeenCalledTimes(1);
		expect(fetcher).toHaveBeenCalledWith('hyundai', 'ioniq-6', '90210', 25, expect.any(Object));
		expect(state.all).toHaveLength(2);
		expect(state.partialFailedModels).toEqual([]);
	});

	it('handles all-failed error state, retryAll, MAKE_DISABLED 503, and noInventory', async () => {
		const fetcher = vi
			.fn()
			.mockRejectedValueOnce(
				new ApiError({ status: 503, code: 'UPSTREAM_ERROR', message: 'Down', retryable: true })
			)
			.mockResolvedValueOnce(makeInventory('hyundai/ioniq-5', []));

		const state = new ResultsState({
			catalog: testCatalog,
			fetchInventory: fetcher,
			reportError: () => {}
		});

		await state.load({
			models: ['hyundai/ioniq-5'],
			zip: '00501',
			radius: 10,
			view: 'table',
			year: null
		});
		expect(state.allFailed).toBe(true);
		expect(state.noInventory).toBe(false);

		await state.retryAll();
		expect(state.allFailed).toBe(false);
		expect(state.noInventory).toBe(true);

		// Runtime 503 MAKE_DISABLED turns into disabled state
		const disabledFetcher = vi.fn().mockRejectedValue(
			new ApiError({
				status: 503,
				code: 'MAKE_DISABLED',
				message: 'Disabled now',
				retryable: false
			})
		);
		const s2 = new ResultsState({ catalog: testCatalog, fetchInventory: disabledFetcher });
		await s2.load({
			models: ['hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: null
		});
		expect(s2.allDisabled).toBe(true);

		// Mixed ready(0) + disabled sets noInventory=true (never filter EmptyState)
		const emptyFetcher = vi.fn(async () => makeInventory('hyundai/ioniq-5', []));
		const s3 = new ResultsState({ catalog: testCatalog, fetchInventory: emptyFetcher });
		await s3.load({
			models: ['hyundai/ioniq-5', 'ford/mustang-mach-e'],
			zip: '00501',
			radius: 10,
			view: 'table',
			year: null
		});
		expect(s3.noInventory).toBe(true);
		expect(s3.allDisabled).toBe(false);
		expect(s3.allFailed).toBe(false);

		// Mixed error + disabled sets allNonReadyFailed=true (never filter EmptyState)
		const errFetcher = vi
			.fn()
			.mockRejectedValue(
				new ApiError({ status: 502, code: 'UPSTREAM_ERROR', message: 'Boom', retryable: true })
			);
		const s4 = new ResultsState({
			catalog: testCatalog,
			fetchInventory: errFetcher,
			reportError: () => {}
		});
		await s4.load({
			models: ['hyundai/ioniq-5', 'ford/mustang-mach-e'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: null
		});
		expect(s4.allNonReadyFailed).toBe(true);
		expect(s4.noInventory).toBe(false);

		// Runtime 503 MODEL_DISABLED turns into disabled state
		const modelDisabledFetcher = vi.fn().mockRejectedValue(
			new ApiError({
				status: 503,
				code: 'MODEL_DISABLED',
				message: 'Coming soon',
				retryable: false
			})
		);
		const s5 = new ResultsState({ catalog: testCatalog, fetchInventory: modelDisabledFetcher });
		await s5.load({
			models: ['hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: null
		});
		expect(s5.allDisabled).toBe(true);
	});

	it('groups direct-sales listings alongside dealer listings with nulls-last distance and isDirect flags', async () => {
		const directV = makeVehicle({
			id: '945da45599a047cbd4a0c7144fa2b497',
			vin: null,
			make: 'Rivian',
			makeSlug: 'rivian',
			model: 'R1S',
			modelSlug: 'r1s',
			modelKey: 'rivian/r1s',
			seller: { type: 'MANUFACTURER_DIRECT' },
			dealerCode: null,
			dealer: {
				code: 'direct',
				name: 'Rivian Direct',
				address: null,
				city: null,
				state: null,
				zip: null,
				phone: null,
				websiteUrl: null,
				geo: null
			},
			distanceMiles: null,
			msrp: 81900,
			pricing: { advertised: null }
		});
		const dealerV = makeVehicle({
			id: 'KM8KRDDF0SU000001',
			vin: 'KM8KRDDF0SU000001',
			distanceMiles: 8.2
		});

		const mixedCatalog = mapCatalogResponse({
			...CATALOG_RESPONSE,
			makes: [
				...CATALOG_RESPONSE.makes,
				{
					slug: 'rivian',
					name: 'Rivian',
					brandColor: '#1d4d3e',
					enabled: true,
					models: [
						{
							slug: 'r1s',
							displayName: 'R1S',
							bodyStyle: 'SUV',
							lifecycle: 'active',
							commercial: false,
							supportedYears: [2026, 2027],
							aliases: [],
							showcase: [],
							capabilities: {
								hasDetail: true,
								hasWindowSticker: false,
								hasDealerVdp: false,
								needsGeo: false,
								directSales: true
							},
							enabled: true
						}
					]
				}
			]
		});

		const fetcher = vi.fn(async (make: string, model: string) =>
			make === 'rivian'
				? makeInventory('rivian/r1s', [directV])
				: makeInventory(`${make}/${model}`, [dealerV])
		);

		const state = new ResultsState({ catalog: mixedCatalog, fetchInventory: fetcher });
		await state.load({
			models: ['rivian/r1s', 'hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: null
		});

		expect(state.all).toHaveLength(2);
		// Distance sort puts geolocated dealer first, direct-sales nulls-last
		state.setSort('distance', 1);
		expect(state.sorted.map((v) => v.id)).toEqual([dealerV.id, directV.id]);

		// Dealers grouping keeps dealer and direct seller distinct and marks isDirect
		expect(state.dealers).toHaveLength(2);
		const directGroup = state.dealers.find((d) => d.isDirect);
		const dealerGroup = state.dealers.find((d) => !d.isDirect);
		expect(directGroup?.dealer.name).toBe('Rivian Direct');
		expect(directGroup?.distance).toBeNull();
		expect(dealerGroup?.dealer.name).toBe('Alpha Hyundai');
		// mapDealers keeps direct sellers for the Map side list (with geo: null) alongside geolocated pins
		expect(state.mapDealers.map((d) => d.dealer.name)).toEqual(['Rivian Direct', 'Alpha Hyundai']);
		expect(state.mapDealers.filter((d) => d.dealer.geo != null).map((d) => d.dealer.name)).toEqual([
			'Alpha Hyundai'
		]);

		// ShortlistState preserves lowercase configId in evf.pins.v1 alongside uppercase VIN
		localStorage.clear();
		const shortlist = new ShortlistState();
		shortlist.toggle(directV);
		shortlist.toggle(dealerV);
		expect(shortlist.has(directV.id)).toBe(true);
		expect(shortlist.has(directV.id.toUpperCase())).toBe(true);
		const persisted = JSON.parse(localStorage.getItem('evf.pins.v1')!) as { vin: string }[];
		expect(persisted.map((p) => p.vin)).toEqual([directV.id, dealerV.id]);
		const restored = new ShortlistState();
		restored.hydrateFromResults([directV, dealerV]);
		expect(restored.vehicles.map((v) => v.id)).toEqual([directV.id, dealerV.id]);

		// Backward compat: legacy sessionStorage vehicle entries without `id` backfill from `vin`
		const { id: _omitted, ...legacyVehicle } = dealerV;
		sessionStorage.setItem('evf.pins.vehicles.v1', JSON.stringify([legacyVehicle]));
		localStorage.setItem(
			'evf.pins.v1',
			JSON.stringify([
				{
					vin: dealerV.vin,
					makeSlug: dealerV.makeSlug,
					modelSlug: dealerV.modelSlug,
					savedAt: new Date().toISOString()
				}
			])
		);
		const migrated = new ShortlistState();
		expect(migrated.vehicles).toHaveLength(1);
		expect(migrated.vehicles[0].id).toBe(dealerV.vin);
		expect(migrated.has(dealerV.vin!)).toBe(true);
		localStorage.clear();
		sessionStorage.clear();
	});

	it('filters, cross-counts facets, sorts all keys, groups builds & dealers, and prunes empty legacy year', async () => {
		const v1 = makeVehicle({
			vin: 'KM8KRDDF0SU000001',
			modelYear: 2026,
			trim: 'Limited',
			exteriorColor: 'Atlas White',
			exteriorFamily: 'white',
			interiorColor: 'Black',
			drivetrain: 'AWD',
			msrp: 56000,
			pricing: { advertised: 53000 },
			availability: { status: 'IN_STOCK', label: 'Dealer Stock', date: null },
			distanceMiles: 4.5
		});
		const v2 = makeVehicle({
			vin: 'KM8KRDDF0SU000002',
			modelYear: 2026,
			trim: 'Limited',
			exteriorColor: 'Atlas White',
			exteriorFamily: 'white',
			interiorColor: 'Black',
			drivetrain: 'AWD',
			msrp: 56000,
			pricing: { advertised: 55000 },
			availability: { status: 'IN_TRANSIT', label: 'In Transit', date: '2026-12-20' },
			dealerCode: 'hyundai:CA002',
			dealer: {
				code: 'CA002',
				name: 'Beta Hyundai',
				address: '200 Oak Ave',
				city: 'Santa Monica',
				state: 'CA',
				zip: '90401',
				phone: null,
				websiteUrl: null,
				geo: { lat: 34.01, lon: -118.49, precision: 'ZIP' }
			},
			distanceMiles: 12.0
		});
		const v3 = makeVehicle({
			vin: 'KM8KRDDF0SU000003',
			modelYear: 2025,
			trim: 'SEL',
			exteriorColor: 'Lucid Blue',
			exteriorFamily: 'blue',
			interiorColor: null,
			drivetrain: 'RWD',
			msrp: 48000,
			pricing: { advertised: null },
			availability: { status: 'IN_PRODUCTION', label: 'In Production', date: '2027-01-10' },
			distanceMiles: 20.0
		});
		const outsideRadius = makeVehicle({
			vin: 'KM8KRDDF0SU000004',
			distanceMiles: 35.0
		});

		const fetcher = vi.fn(async () =>
			makeInventory('hyundai/ioniq-5', [v1, v2, v3, outsideRadius], {
				unreportedFields: ['interiorColor']
			})
		);

		const state = new ResultsState({ catalog: testCatalog, fetchInventory: fetcher });
		await state.load({
			models: ['hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: 2027 // Not in results -> pruned after settle with notice
		});

		expect(state.prunedYearNotice).toBe(2027);
		expect(state.filters.years).toEqual([]);
		expect(state.all).toHaveLength(3); // outsideRadius clipped
		expect(state.countFor('hyundai/ioniq-5')).toBe(3);
		expect(effectivePrice(v1)).toBe(53000);
		expect(priceDelta(v1)).toBe(-3000);
		expect(priceDelta(v3)).toBeNull();
		expect(buildKey(v1)).toBe(buildKey(v2));
		expect(dealerKey(v1)).toBe('hyundai:CA001');

		// Build groups collapse v1 & v2 into one build
		expect(state.groups).toHaveLength(2);
		expect(state.groups[0].vehicles).toHaveLength(2);
		expect(state.groups[0].minPrice).toBe(53000);
		expect(state.dealers).toHaveLength(2);
		expect(state.mapDealers).toHaveLength(2);
		expect(state.priceBounds).toEqual({ min: 48000, max: 55000 });

		// Unified On lot toggle
		state.toggleOnLot();
		expect(state.onLot).toBe(true);
		expect(state.filtered.map((v) => v.vin)).toEqual(['KM8KRDDF0SU000001']);
		expect(state.facetCounts.availability.get('IN_TRANSIT')).toBe(1); // own facet ignored in counts!

		// Clear filters resets everything
		state.clearFilters();
		expect(state.filtered).toHaveLength(3);

		// Missing-field interior guard
		state.toggle('interiors', 'hyundai/ioniq-5|Black');
		expect(state.interiorGuard).toEqual(['Hyundai']);
		expect(state.filtered).toHaveLength(2);
		state.filters = { ...state.filters, includeUnspecifiedInterior: true };
		expect(state.filtered).toHaveLength(3);
		state.clearFilters();

		// Price range and belowMsrp
		state.filters = { ...state.filters, minPrice: 50000, maxPrice: 54000, belowMsrp: true };
		expect(state.filtered.map((v) => v.vin)).toEqual(['KM8KRDDF0SU000001']);
		state.clearFilters();

		// Exercise every sort key in both directions
		for (const key of [
			'distance',
			'price',
			'savings',
			'stock',
			'year',
			'vehicle',
			'color',
			'drive',
			'dealer'
		] as const) {
			state.setSort(key, 1);
			expect(state.sorted).toHaveLength(3);
			state.setSort(key);
			expect(state.sortDir).toBe(-1);
			expect(state.sorted).toHaveLength(3);
		}

		// URL filter read/write round-trip via buildUrl + readFilters
		state.setView('builds');
		state.toggle('drivetrains', 'AWD');
		const built = state.buildUrl();
		expect(built).toContain('view=builds');
		expect(built).toContain('drive=AWD');
		const parsed = new URL(built, 'https://theevfinder.com');
		state.clearFilters();
		state.readFilters(parsed.search);
		expect(state.filters.drivetrains).toEqual(['AWD']);
	});

	it('prunes absent facet selections after all models settle cleanly and promotes legacy ext color names', async () => {
		const v1 = makeVehicle({
			vin: 'KM8KRDDF0SU000011',
			exteriorColor: 'Atlas White',
			exteriorFamily: 'white',
			drivetrain: 'AWD',
			trim: 'Limited'
		});
		const fetcher = vi.fn(async () => makeInventory('hyundai/ioniq-5', [v1]));
		const state = new ResultsState({ catalog: testCatalog, fetchInventory: fetcher });

		const loadPromise = state.load({
			models: ['hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			view: 'table',
			year: null
		});
		// Restore URL filters containing both valid and absent facet values plus exact legacy ext color
		state.readFilters(
			'?ext=Atlas+White&drive=AWD,FWD&trim=Limited,NonExistent&dealer=hyundai:CA001,hyundai:MISSING'
		);
		await loadPromise;

		expect(state.filters.families).toEqual(['white']);
		expect(state.filters.exteriorColors).toEqual([]);
		expect(state.filters.drivetrains).toEqual(['AWD']);
		expect(state.filters.trims).toEqual(['Limited']);
		expect(state.filters.dealers).toEqual(['hyundai:CA001']);
	});
});

describe('ShortlistState & localStorage privacy', () => {
	beforeEach(() => {
		localStorage.clear();
		sessionStorage.clear();
	});

	it('persists strictly the 4 pin metadata fields in localStorage and never stores ZIP or pricing', () => {
		const s = new ShortlistState();
		const v1 = makeVehicle({ vin: 'KM8KRDDF0SU000001' });
		const v2 = makeVehicle({ vin: 'KM8KRDDF0SU000002' });

		s.toggle(v1);
		s.toggle(v2);
		expect(s.has(v1.vin)).toBe(true);
		expect(s.vehicles).toHaveLength(2);

		const raw = localStorage.getItem('evf.pins.v1');
		expect(raw).not.toBeNull();
		const parsed = JSON.parse(raw!) as Record<string, unknown>[];
		expect(parsed).toHaveLength(2);
		for (const item of parsed) {
			expect(Object.keys(item).sort()).toEqual(['makeSlug', 'modelSlug', 'savedAt', 'vin']);
			expect(JSON.stringify(item)).not.toContain('90210');
			expect(JSON.stringify(item)).not.toContain('54000');
		}

		// Dismiss hides bar only — stars and localStorage remain untouched
		s.dismiss();
		expect(s.dismissed).toBe(true);
		expect(s.pins).toHaveLength(2);
		expect(localStorage.getItem('evf.pins.v1')).not.toBeNull();

		// Starring a 3rd vehicle brings bar back
		s.toggle(makeVehicle({ vin: 'KM8KRDDF0SU000003' }));
		expect(s.dismissed).toBe(false);

		// Cap at 5 vehicles
		s.toggle(makeVehicle({ vin: 'KM8KRDDF0SU000004' }));
		s.toggle(makeVehicle({ vin: 'KM8KRDDF0SU000005' }));
		s.toggle(makeVehicle({ vin: 'KM8KRDDF0SU000006' }));
		expect(s.pins).toHaveLength(5);
		expect(s.has('KM8KRDDF0SU000006')).toBe(false);

		// Reload restoration from localStorage + hydrateFromResults
		sessionStorage.clear();
		const reloaded = new ShortlistState();
		expect(reloaded.pins).toHaveLength(5);
		reloaded.hydrateFromResults([v1, v2]);
		expect(reloaded.vehicles.map((v) => v.vin)).toEqual([v1.vin, v2.vin]);

		// Clear empties stars and localStorage
		reloaded.clear();
		expect(reloaded.pins).toHaveLength(0);
		expect(reloaded.vehicles).toHaveLength(0);
		expect(localStorage.getItem('evf.pins.v1')).toBeNull();
	});

	it('prunes Comparator entries for models removed from a new search while keeping remaining models', () => {
		const s = new ShortlistState();
		const ioniq = makeVehicle({
			vin: 'KM8KRDDF0SU000011',
			makeSlug: 'hyundai',
			modelSlug: 'ioniq-5',
			modelKey: 'hyundai/ioniq-5'
		});
		const r1s = makeVehicle({
			vin: '7PDSGABA0SN000022',
			makeSlug: 'rivian',
			modelSlug: 'r1s',
			modelKey: 'rivian/r1s'
		});

		s.toggle(ioniq);
		s.toggle(r1s);
		s.open = true;
		expect(s.vehicles).toHaveLength(2);
		expect(s.pins).toHaveLength(2);

		// New search keeps Rivian R1S and drops Hyundai IONIQ 5 -> only R1S remains.
		expect(s.pruneToModels(['rivian/r1s', 'rivian/r1t'])).toBe(1);
		expect(s.vehicles.map((v) => v.id)).toEqual([r1s.id]);
		expect(s.pins.map((p) => p.vin)).toEqual([r1s.id]);
		expect(s.open).toBe(true);
		expect(JSON.parse(localStorage.getItem('evf.pins.v1')!)).toHaveLength(1);

		// New search with same kept model is a no-op -> R1S stays.
		expect(s.pruneToModels(['rivian/r1s'])).toBe(0);
		expect(s.vehicles.map((v) => v.id)).toEqual([r1s.id]);

		// Pre-hydration: if pins remain while vehicles is empty, dismissed state is preserved.
		s.dismiss();
		s.vehicles = [];
		s.toggle(ioniq);
		s.dismiss();
		s.vehicles = [];
		expect(s.pruneToModels(['rivian/r1s'])).toBe(1);
		expect(s.pins.map((p) => p.vin)).toEqual([r1s.id]);
		expect(s.dismissed).toBe(true);

		// New search removes Rivian R1S too -> Comparator empties, closes, and clears storage.
		expect(s.pruneToModels(['hyundai/ioniq-5'])).toBe(1);
		expect(s.vehicles).toHaveLength(0);
		expect(s.pins).toHaveLength(0);
		expect(s.open).toBe(false);
		expect(s.dismissed).toBe(false);
		expect(localStorage.getItem('evf.pins.v1')).toBeNull();
		expect(sessionStorage.getItem('evf.comparator.vehicles')).toBeNull();
	});

	it('stores view and group preferences without touching ZIP, and supports theme, set, showBar and copyText', async () => {
		expect(readStoredView()).toBe('table');
		writeStoredView('builds');
		expect(readStoredView()).toBe('builds');

		expect(readStoredGroup()).toBe(true);
		writeStoredGroup(false);
		expect(readStoredGroup()).toBe(false);

		const initialTheme = theme.current;
		theme.toggle();
		expect(theme.current).not.toBe(initialTheme);
		expect(localStorage.getItem('evf.theme')).toBe(theme.current);
		theme.toggle();
		expect(theme.current).toBe(initialTheme);

		const s = new ShortlistState();
		const v1 = makeVehicle({ vin: 'KM8KRDDF0SU000010' });
		s.set([v1]);
		expect(s.pins).toHaveLength(1);
		s.dismiss();
		expect(s.dismissed).toBe(true);
		s.showBar();
		expect(s.dismissed).toBe(false);
		s.clear();

		// copyText with Clipboard API
		const writeText = vi.fn(async () => {});
		Object.defineProperty(navigator, 'clipboard', {
			value: { writeText },
			configurable: true
		});
		await copyText('KM8KRDDF0SU000010', 'VIN copied');
		expect(writeText).toHaveBeenCalledWith('KM8KRDDF0SU000010');
		expect(toasts.items.some((t) => t.text === 'VIN copied')).toBe(true);
	});

	it('persists collapsed facet section IDs strictly in sessionStorage (evf.facets.collapsed.v1)', () => {
		const c = new FacetCollapseState();
		expect(c.ids).toEqual([]);
		expect(c.isCollapsed('color')).toBe(false);

		c.toggle('color');
		c.toggle('price');
		expect(c.isCollapsed('color')).toBe(true);
		expect(c.isCollapsed('price')).toBe(true);
		expect(sessionStorage.getItem('evf.facets.collapsed.v1')).toBe('["color","price"]');
		expect(localStorage.getItem('evf.facets.collapsed.v1')).toBeNull();

		// Reloading in the same tab session preserves collapsed sections.
		const reloaded = new FacetCollapseState();
		expect(reloaded.ids).toEqual(['color', 'price']);
		expect(reloaded.isCollapsed('color')).toBe(true);

		// Toggling off removes it; resetting clears sessionStorage.
		reloaded.toggle('color');
		expect(reloaded.ids).toEqual(['price']);
		reloaded.reset();
		expect(reloaded.ids).toEqual([]);
		expect(sessionStorage.getItem('evf.facets.collapsed.v1')).toBeNull();

		// Corrupt JSON fails open to all-expanded.
		sessionStorage.setItem('evf.facets.collapsed.v1', '{bad-json');
		reloaded.reload();
		expect(reloaded.ids).toEqual([]);
	});

	it('persists desktop/tablet Filters panel open state strictly in sessionStorage (evf.filters.open.v1)', () => {
		const f = new FiltersPanelState();
		expect(f.open).toBe(false);
		expect(sessionStorage.getItem('evf.filters.open.v1')).toBeNull();
		expect(localStorage.getItem('evf.filters.open.v1')).toBeNull();

		f.toggle();
		expect(f.open).toBe(true);
		expect(sessionStorage.getItem('evf.filters.open.v1')).toBe('1');
		expect(localStorage.getItem('evf.filters.open.v1')).toBeNull();

		// Reloading in the same tab session preserves the open state.
		const reloaded = new FiltersPanelState();
		expect(reloaded.open).toBe(true);

		// Closing removes the sessionStorage key; resetting also closes.
		reloaded.set(false);
		expect(reloaded.open).toBe(false);
		expect(sessionStorage.getItem('evf.filters.open.v1')).toBeNull();
		reloaded.set(true);
		reloaded.reset();
		expect(reloaded.open).toBe(false);
		expect(sessionStorage.getItem('evf.filters.open.v1')).toBeNull();

		// Unexpected values fail closed (default hidden).
		sessionStorage.setItem('evf.filters.open.v1', 'true');
		reloaded.reload();
		expect(reloaded.open).toBe(false);
	});

	it('persists Map view dealer list open state strictly in sessionStorage (evf.map.dealers.open.v1)', () => {
		const m = new MapDealersPanelState();
		expect(m.open).toBe(false);
		expect(sessionStorage.getItem('evf.map.dealers.open.v1')).toBeNull();
		expect(localStorage.getItem('evf.map.dealers.open.v1')).toBeNull();

		m.toggle();
		expect(m.open).toBe(true);
		expect(sessionStorage.getItem('evf.map.dealers.open.v1')).toBe('1');
		expect(localStorage.getItem('evf.map.dealers.open.v1')).toBeNull();

		// Reloading in the same tab session preserves the open state.
		const reloaded = new MapDealersPanelState();
		expect(reloaded.open).toBe(true);

		// Closing removes the sessionStorage key; resetting also closes.
		reloaded.set(false);
		expect(reloaded.open).toBe(false);
		expect(sessionStorage.getItem('evf.map.dealers.open.v1')).toBeNull();
		reloaded.set(true);
		reloaded.reset();
		expect(reloaded.open).toBe(false);
		expect(sessionStorage.getItem('evf.map.dealers.open.v1')).toBeNull();

		// Unexpected values fail closed (default OFF).
		sessionStorage.setItem('evf.map.dealers.open.v1', 'true');
		reloaded.reload();
		expect(reloaded.open).toBe(false);

		// Storage errors fail safely without throwing.
		const spy = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
			throw new Error('blocked');
		});
		try {
			reloaded.reload();
			expect(reloaded.open).toBe(false);
		} finally {
			spy.mockRestore();
		}
	});

	it('maps server-configured map styles into CatalogState without hardcoding URLs', () => {
		const cat = new CatalogState();
		expect(cat.mapStyles).toEqual({ light: null, dark: null });

		const mapped = mapCatalogResponse({
			...CATALOG_RESPONSE,
			map: {
				styleLight: 'https://tiles.example.org/light.json',
				styleDark: 'https://tiles.example.org/dark.json'
			}
		});
		cat.setCatalog(mapped);
		expect(cat.mapStyles).toEqual({
			light: 'https://tiles.example.org/light.json',
			dark: 'https://tiles.example.org/dark.json'
		});
	});
});

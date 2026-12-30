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

// Direct-sales channel vs. site role: predicates, grouping, radius handling, and map framing.
import { describe, expect, it } from 'vitest';
import {
	compactCityLabel,
	computeMapFitTarget,
	dealerKindLabel,
	hasVin,
	isDirect,
	isHub,
	isLocalVehicle,
	isPinnableDealer,
	isVisitableDealer,
	locatedCityLabel,
	mapCatalogResponse,
	mapDealer,
	mapInventoryResponse
} from '#lib/api/mappers.ts';
import type {
	ApiInventoryResponse,
	CatalogResponse,
	UiDealer,
	UiInventoryResponse,
	UiVehicle
} from '#lib/api/types.ts';
import { ResultsState, groupKey } from '#lib/state/results.svelte.ts';

const dealer = (overrides: Partial<UiDealer> = {}): UiDealer => ({
	code: 'D1',
	name: 'Some Dealer',
	address: '1 Main St',
	city: 'Los Angeles',
	state: 'CA',
	zip: '90001',
	phone: null,
	websiteUrl: null,
	geo: { lat: 34.05, lon: -118.25, precision: 'EXACT' },
	kind: null,
	isSynthetic: false,
	...overrides
});

const syntheticDealer = (make: string): UiDealer =>
	dealer({
		code: 'direct',
		name: `${make} Direct`,
		address: null,
		city: null,
		state: null,
		zip: null,
		geo: null,
		isSynthetic: true
	});

type VehicleOverrides = Partial<UiVehicle>;

function makeVehicle(overrides: VehicleOverrides = {}): UiVehicle {
	const vin = overrides.vin !== undefined ? overrides.vin : 'VIN00000000000001';
	return {
		id: overrides.id ?? vin ?? 'cfg-1',
		vin,
		make: 'Hyundai',
		makeSlug: 'hyundai',
		model: 'IONIQ 5',
		modelSlug: 'ioniq-5',
		modelKey: 'hyundai/ioniq-5',
		modelVariant: null,
		modelYear: 2026,
		trim: 'Limited',
		exteriorColor: 'White',
		exteriorFamily: 'white',
		exteriorSwatch: null,
		interiorColor: 'Black',
		interiorSwatch: null,
		drivetrain: 'AWD',
		drivetrainLabel: 'All Wheel Drive',
		msrp: 56000,
		pricing: { advertised: 54000 },
		availability: { status: 'IN_STOCK', label: 'In stock', date: null },
		seller: { type: 'DEALER' },
		dealerCode: 'hyundai:CA001',
		dealer: dealer({ code: 'CA001', name: 'Alpha Hyundai' }),
		distanceMiles: 5,
		upstreamDaysOnLot: null,
		links: {},
		media: {
			kind: 'RENDER',
			render: null,
			profile: null,
			hotlinkOnly: true,
			attribution: null
		},
		attribution: null,
		detailRef: null,
		...overrides
	};
}

const lucidCar = (id: string, overrides: VehicleOverrides = {}): UiVehicle =>
	makeVehicle({
		id,
		vin: id,
		make: 'Lucid',
		makeSlug: 'lucid',
		model: 'Air',
		modelSlug: 'air',
		modelKey: 'lucid/air',
		seller: { type: 'MANUFACTURER_DIRECT' },
		...overrides
	});

const rivianCar = (id: string, overrides: VehicleOverrides = {}): UiVehicle =>
	makeVehicle({
		id,
		vin: null,
		make: 'Rivian',
		makeSlug: 'rivian',
		model: 'R1S',
		modelSlug: 'r1s',
		modelKey: 'rivian/r1s',
		seller: { type: 'MANUFACTURER_DIRECT' },
		dealerCode: null,
		dealer: syntheticDealer('Rivian'),
		distanceMiles: null,
		...overrides
	});

const studio = dealer({
	code: 'LA-STUDIO',
	name: 'Lucid Studio Century City',
	kind: 'STUDIO',
	address: '10250 Santa Monica Blvd'
});
const farStudio = dealer({
	code: 'SF-STUDIO',
	name: 'Lucid Studio San Francisco',
	kind: 'STUDIO',
	city: 'San Francisco',
	geo: { lat: 37.77, lon: -122.42, precision: 'EXACT' }
});
const hub = dealer({
	code: 'HUB-BURL',
	name: 'Burlingame HUB',
	kind: 'HUB',
	address: null,
	city: 'Burlingame',
	geo: { lat: 37.58, lon: -122.34, precision: 'CITY' }
});

const studioCar = lucidCar('LUCIDSTUDIO0000001', {
	dealerCode: 'lucid:LA-STUDIO',
	dealer: studio,
	distanceMiles: 8
});
const farStudioCar = lucidCar('LUCIDFARSTUDIO00001', {
	dealerCode: 'lucid:SF-STUDIO',
	dealer: farStudio,
	distanceMiles: 347,
	trim: 'Touring'
});
const hubCar = lucidCar('LUCIDHUB0000000001', {
	dealerCode: 'lucid:HUB-BURL',
	dealer: hub,
	distanceMiles: 328,
	trim: 'Touring'
});
const noSiteLucid = lucidCar('LUCIDNOSITE00000001', {
	dealerCode: null,
	dealer: syntheticDealer('Lucid'),
	distanceMiles: null,
	trim: 'Pure'
});

describe('orthogonal direct-sales predicates', () => {
	it('isDirect keys only on the sales channel, never on the site', () => {
		expect(isDirect(studioCar)).toBe(true);
		expect(isDirect(hubCar)).toBe(true);
		expect(isDirect(makeVehicle())).toBe(false);
	});

	it('isHub flags only HUB sites', () => {
		expect(isHub(hub)).toBe(true);
		expect(isHub(studio)).toBe(false);
		expect(isHub({ kind: null })).toBe(false);
		expect(isHub({})).toBe(false);
	});

	it('isVisitableDealer: real, non-HUB, with an address, city, or geo', () => {
		expect(isVisitableDealer(studio)).toBe(true);
		expect(isVisitableDealer(dealer({ address: null, city: null }))).toBe(true); // geo only
		expect(isVisitableDealer(dealer({ address: null, city: 'Reno', geo: null }))).toBe(true);
		expect(isVisitableDealer(dealer({ address: null, city: null, geo: null }))).toBe(false);
		expect(isVisitableDealer(hub)).toBe(false);
		expect(isVisitableDealer(syntheticDealer('Rivian'))).toBe(false);
	});

	it('isPinnableDealer: real, non-HUB, geolocated', () => {
		expect(isPinnableDealer(studio)).toBe(true);
		expect(isPinnableDealer(dealer({ geo: null }))).toBe(false);
		expect(isPinnableDealer(hub)).toBe(false); // geo present, still never pinned
		expect(isPinnableDealer({ ...syntheticDealer('Rivian'), geo: studio.geo })).toBe(false);
	});

	it('isLocalVehicle: franchised always; direct only when pinnable and within the radius', () => {
		expect(isLocalVehicle(makeVehicle({ distanceMiles: 400 }), 25)).toBe(true);
		expect(isLocalVehicle(studioCar, 25)).toBe(true);
		expect(isLocalVehicle({ ...studioCar, distanceMiles: 25 }, 25)).toBe(true);
		expect(isLocalVehicle({ ...studioCar, distanceMiles: 25.1 }, 25)).toBe(false);
		expect(isLocalVehicle({ ...studioCar, distanceMiles: null }, 25)).toBe(true);
		expect(isLocalVehicle(farStudioCar, 25)).toBe(false);
		expect(isLocalVehicle({ ...hubCar, distanceMiles: 3 }, 25)).toBe(false);
		expect(isLocalVehicle(rivianCar('cfg'), 25)).toBe(false);
	});

	it('hasVin distinguishes configuration-only listings', () => {
		expect(hasVin({ vin: 'VIN1' })).toBe(true);
		expect(hasVin({ vin: null })).toBe(false);
		expect(hasVin({ vin: '' })).toBe(false);
	});

	it('locatedCityLabel and compactCityLabel format real cities and return null without one', () => {
		expect(compactCityLabel(hub)).toBe('Burlingame, CA');
		expect(compactCityLabel({ ...hub, state: null })).toBe('Burlingame');
		expect(compactCityLabel({ ...hub, city: null })).toBeNull();
		expect(compactCityLabel({ city: 'Reno', state: 'NV', isSynthetic: true })).toBeNull();
		expect(locatedCityLabel(hub)).toBe('Located in Burlingame, CA');
		expect(locatedCityLabel({ ...hub, state: null })).toBe('Located in Burlingame');
		expect(locatedCityLabel({ ...hub, city: null })).toBeNull();
		expect(locatedCityLabel({ city: 'Reno', state: 'NV', isSynthetic: true })).toBeNull();
		expect(locatedCityLabel(syntheticDealer('Rivian'))).toBeNull();
	});

	it('dealerKindLabel names each role and falls back by channel', () => {
		expect(dealerKindLabel({ kind: 'STUDIO' }, true)).toBe('Studio');
		expect(dealerKindLabel({ kind: 'DELIVERY_CENTER' }, true)).toBe('Delivery center');
		expect(dealerKindLabel({ kind: 'SERVICE_CENTER' }, true)).toBe('Service center');
		expect(dealerKindLabel({ kind: 'SHOWROOM' }, true)).toBe('Showroom');
		expect(dealerKindLabel({ kind: 'HUB' }, true)).toBe('Delivery hub');
		expect(dealerKindLabel({ kind: null, isSynthetic: true }, true)).toBe('Seller');
		expect(dealerKindLabel({ kind: null, isSynthetic: false }, true)).toBe('Delivery center');
		expect(dealerKindLabel({ kind: null }, false)).toBe('Dealer');
	});
});

describe('mappers carry site role and radius semantics', () => {
	it('mapDealer propagates kind and marks only synthesized sellers synthetic', () => {
		const real = mapDealer(
			{
				code: 'HUB1',
				name: 'Hub',
				address: null,
				city: 'Burlingame',
				state: 'CA',
				zip: null,
				phone: null,
				websiteUrl: null,
				geo: { lat: 37.58, lon: -122.34, precision: 'CITY' },
				kind: 'HUB'
			},
			'HUB1'
		);
		expect(real.kind).toBe('HUB');
		expect(real.isSynthetic).toBe(false);
		const synthetic = mapDealer(null, null, { directMakeName: 'Rivian' });
		expect(synthetic).toMatchObject({ name: 'Rivian Direct', kind: null, isSynthetic: true });
		expect(mapDealer(null, 'X').isSynthetic).toBe(false);
		expect(
			mapDealer({ ...real, kind: undefined } as unknown as Parameters<typeof mapDealer>[0], 'X')
				.kind
		).toBeNull();
	});

	it('mapInventoryResponse normalizes radiusApplied to a boolean (omitted/null = true)', () => {
		const build = (radiusApplied?: boolean | null) =>
			mapInventoryResponse({
				query: { make: 'lucid', model: 'air', zip: '90210', radius: 25 },
				meta: { fetchedAt: 'now', origin: null, radiusApplied },
				dealers: {},
				vehicles: []
			} as unknown as ApiInventoryResponse).meta.radiusApplied;
		expect(build()).toBe(true);
		expect(build(null)).toBe(true);
		expect(build(true)).toBe(true);
		expect(build(false)).toBe(false);
	});
});

const catalogResponse: CatalogResponse = {
	modelYearWindow: { first: 2025, last: 2027 },
	makes: [
		['hyundai', 'Hyundai', 'ioniq-5', 'IONIQ 5', false],
		['lucid', 'Lucid', 'air', 'Air', true],
		['rivian', 'Rivian', 'r1s', 'R1S', true]
	].map(([slug, name, model, displayName, directSales]) => ({
		slug: slug as string,
		name: name as string,
		brandColor: '#000000',
		enabled: true,
		models: [
			{
				slug: model as string,
				displayName: displayName as string,
				bodyStyle: 'SUV',
				lifecycle: 'active',
				commercial: false,
				supportedYears: [2026],
				aliases: [],
				showcase: [],
				capabilities: {
					hasDetail: true,
					hasWindowSticker: false,
					hasDealerVdp: false,
					needsGeo: false,
					directSales: directSales as boolean
				},
				enabled: true
			}
		]
	}))
} as CatalogResponse;

const testCatalog = mapCatalogResponse(catalogResponse);

function inventory(
	modelKey: string,
	vehicles: UiVehicle[],
	radiusApplied?: boolean
): UiInventoryResponse {
	const [make, model] = modelKey.split('/');
	return {
		modelKey,
		make,
		model,
		zip: '90210',
		radius: 25,
		origin: { zip: '90210', lat: 34.1, lng: -118.41 },
		center: { lat: 34.1, lon: -118.41 },
		fetchedAt: '2026-12-07T12:00:00Z',
		meta: {
			years: [2026],
			totalReported: vehicles.length,
			returned: vehicles.length,
			complete: true,
			warnings: [],
			unreportedFields: [],
			totalsAllowed: true,
			fetchedAt: '2026-12-07T12:00:00Z',
			source: make,
			...(radiusApplied === undefined ? {} : { radiusApplied })
		},
		vehicles
	};
}

async function search(
	responses: Record<string, UiInventoryResponse>,
	radius = 25
): Promise<ResultsState> {
	const state = new ResultsState({
		catalog: testCatalog,
		fetchInventory: async (make, model) => responses[`${make}/${model}`],
		reportError: () => {}
	});
	await state.load({
		models: Object.keys(responses),
		zip: '90210',
		radius,
		view: 'table',
		year: null
	});
	return state;
}

const dealerA = makeVehicle({ id: 'HYUNDAI000000000A', vin: 'HYUNDAI000000000A' });
const dealerB = makeVehicle({
	id: 'HYUNDAI000000000B',
	vin: 'HYUNDAI000000000B',
	dealerCode: 'hyundai:CA002',
	dealer: dealer({ code: 'CA002', name: 'Beta Hyundai' }),
	distanceMiles: 12
});

describe('ResultsState direct-sales grouping', () => {
	it('franchised only: one pinnable located group per dealer, unchanged keys', async () => {
		const s = await search({ 'hyundai/ioniq-5': inventory('hyundai/ioniq-5', [dealerA, dealerB]) });
		expect(s.anyRadiusApplied).toBe(true);
		expect(s.mapDealers.map((d) => d.key).sort()).toEqual(['hyundai:CA001', 'hyundai:CA002']);
		for (const d of s.mapDealers) {
			expect(d).toMatchObject({ pinnable: true, hasLocation: true, isDirect: false });
		}
		expect(s.dealers.map((d) => d.distance).sort((a, b) => a! - b!)).toEqual([5, 12]);
		expect(s.groups[0].nearest).toBe(5);
	});

	it('Rivian only (radiusApplied false): one unpinned bucket, far cars never clipped', async () => {
		const far = rivianCar('cfg-far', { distanceMiles: 900 });
		const s = await search({
			'rivian/r1s': inventory('rivian/r1s', [rivianCar('cfg-1'), far], false)
		});
		expect(s.anyRadiusApplied).toBe(false);
		expect(s.all).toHaveLength(2);
		expect(s.mapDealers).toHaveLength(1);
		expect(s.mapDealers[0]).toMatchObject({
			key: 'rivian:direct',
			pinnable: false,
			hasLocation: false,
			isDirect: true,
			distance: null
		});
		expect(s.mapDealers[0].dealer).toMatchObject({ name: 'Rivian Direct', isSynthetic: true });
		expect(s.dealers[0]).toMatchObject({ pinnable: false, hasLocation: false, distance: null });
		// 900 mi must not become "Nearest 900 mi"
		expect(s.groups.every((g) => g.nearest === null)).toBe(true);
	});

	it('Rivian with radiusApplied omitted keeps legacy radius clipping', async () => {
		const far = rivianCar('cfg-far', { distanceMiles: 900 });
		const s = await search({ 'rivian/r1s': inventory('rivian/r1s', [rivianCar('cfg-1'), far]) });
		expect(s.all.map((v) => v.id)).toEqual(['cfg-1']);
	});

	const lucidAll = [studioCar, farStudioCar, hubCar, noSiteLucid];

	it('Lucid only: local Studio pins; beyond-radius Studio, HUB, and no-site roll into lucid:direct', async () => {
		const s = await search({ 'lucid/air': inventory('lucid/air', lucidAll, false) });
		expect(s.all).toHaveLength(4);

		const local = s.mapDealers.find((d) => d.key === 'lucid:LA-STUDIO')!;
		expect(local).toMatchObject({
			pinnable: true,
			hasLocation: true,
			isDirect: true,
			distance: 8
		});
		expect(local.dealer.name).toBe('Lucid Studio Century City');

		const bucket = s.mapDealers.find((d) => d.key === 'lucid:direct')!;
		expect(bucket).toMatchObject({
			pinnable: false,
			hasLocation: false,
			isDirect: true,
			distance: null
		});
		expect(bucket.dealer).toMatchObject({ name: 'Lucid Direct', isSynthetic: true });
		expect(bucket.vehicles.map((v) => v.id).sort()).toEqual(
			[farStudioCar.id, hubCar.id, noSiteLucid.id].sort()
		);
		// Each delivered car keeps its own site so "Located in Burlingame, CA" survives grouping.
		expect(bucket.vehicles.find((v) => v.id === hubCar.id)!.dealer.city).toBe('Burlingame');
		expect(s.mapDealers).toHaveLength(2);

		// Only the in-radius Studio qualifies for the map.
		expect(s.mapDealers.filter((d) => d.pinnable).map((d) => d.key)).toEqual(['lucid:LA-STUDIO']);

		// A delivered car never becomes "Nearest 328 mi".
		const touring = s.groups.find((g) => g.lead.trim === 'Touring')!;
		expect(touring.vehicles).toHaveLength(2);
		expect(touring.nearest).toBeNull();
		expect(s.groups.find((g) => g.lead.trim === 'Limited')!.nearest).toBe(8);
	});

	it('framing only sees pinnable sites, so a 330 mi HUB cannot blow out a 25 mi map', async () => {
		const s = await search({ 'lucid/air': inventory('lucid/air', lucidAll, false) });
		const pins = s.mapDealers
			.filter((d) => d.pinnable)
			.map((d) => ({ lat: d.dealer.geo!.lat, lon: d.dealer.geo!.lon }));
		expect(pins).toEqual([{ lat: 34.05, lon: -118.25 }]);
		const target = computeMapFitTarget({ lat: 34.1, lng: -118.41 }, pins, 25);
		expect(target.kind).toBe('bounds');
		if (target.kind === 'bounds') {
			expect(target.ne[1]).toBeLessThan(35);
			expect(target.sw[0]).toBeGreaterThan(-119);
		}
		// Unfiltered, the HUB and far Studio would have stretched the box to the Bay Area.
		const everyGeo = s.mapDealers
			.filter((d) => d.dealer.geo)
			.map((d) => ({ lat: d.dealer.geo!.lat, lon: d.dealer.geo!.lon }));
		expect(everyGeo).toHaveLength(1);
		const all = [...s.all, farStudioCar, hubCar].filter((v) => v.dealer.geo);
		const stretched = computeMapFitTarget(
			{ lat: 34.1, lng: -118.41 },
			all.map((v) => ({ lat: v.dealer.geo!.lat, lon: v.dealer.geo!.lon })),
			25
		);
		if (stretched.kind === 'bounds') expect(stretched.ne[1]).toBeGreaterThan(37);
	});

	it('dealerFocus: a Studio pin isolates its cars; the delivery bucket isolates delivered cars', async () => {
		const s = await search({ 'lucid/air': inventory('lucid/air', lucidAll, false) });
		s.dealerFocus = ['lucid:LA-STUDIO'];
		expect(s.sorted.map((v) => v.id)).toEqual([studioCar.id]);
		s.dealerFocus = ['lucid:direct'];
		expect(s.sorted.map((v) => v.id).sort()).toEqual(
			[farStudioCar.id, hubCar.id, noSiteLucid.id].sort()
		);
		// Pins stay on the map while a bucket is focused.
		expect(s.mapDealers.map((d) => d.key).sort()).toEqual(['lucid:LA-STUDIO', 'lucid:direct']);
		s.dealerFocus = null;
		s.toggle('dealers', 'lucid:direct');
		expect(s.filtered).toHaveLength(3);
		expect(s.facetCounts.dealers.get('lucid:direct')).toBe(3);
		expect(s.facetCounts.dealers.get('lucid:LA-STUDIO')).toBe(1);
	});

	it('Lucid + Rivian: one delivery bucket per make; focusing both leaves the Studio out', async () => {
		const s = await search({
			'lucid/air': inventory('lucid/air', lucidAll, false),
			'rivian/r1s': inventory('rivian/r1s', [rivianCar('cfg-1'), rivianCar('cfg-2')], false)
		});
		const unpinnedDirect = s.mapDealers.filter((d) => d.isDirect && !d.pinnable);
		expect(unpinnedDirect.map((d) => d.key).sort()).toEqual(['lucid:direct', 'rivian:direct']);
		expect(unpinnedDirect.find((d) => d.key === 'rivian:direct')!.vehicles).toHaveLength(2);
		s.dealerFocus = unpinnedDirect.map((d) => d.key);
		expect(s.sorted).toHaveLength(5);
		expect(s.sorted.some((v) => v.id === studioCar.id)).toBe(false);
	});

	it('Lucid + Hyundai: radiusApplied false is never clipped while a radius-applied response is', async () => {
		const farHyundai = makeVehicle({
			id: 'HYUNDAI0000000FAR',
			vin: 'HYUNDAI0000000FAR',
			distanceMiles: 60
		});
		const s = await search({
			'lucid/air': inventory('lucid/air', lucidAll, false),
			'hyundai/ioniq-5': inventory('hyundai/ioniq-5', [dealerA, farHyundai], true)
		});
		expect(s.anyRadiusApplied).toBe(true);
		const ids = s.all.map((v) => v.id);
		expect(ids).toContain(hubCar.id);
		expect(ids).toContain(farStudioCar.id);
		expect(ids).toContain(dealerA.id);
		expect(ids).not.toContain(farHyundai.id);

		expect(
			s.mapDealers
				.filter((d) => d.pinnable)
				.map((d) => d.key)
				.sort()
		).toEqual(['hyundai:CA001', 'lucid:LA-STUDIO']);
		// Pinned Studio keeps direct price/stock wording; the dealer keeps franchise wording.
		expect(s.mapDealers.find((d) => d.key === 'lucid:LA-STUDIO')!.isDirect).toBe(true);
		expect(s.mapDealers.find((d) => d.key === 'hyundai:CA001')!.isDirect).toBe(false);
	});

	it('groupKey: franchised keep their code; far or HUB direct cars go to the make bucket', () => {
		expect(groupKey(dealerA, 25)).toBe('hyundai:CA001');
		expect(groupKey(studioCar, 25)).toBe('lucid:LA-STUDIO');
		expect(groupKey(studioCar, 5)).toBe('lucid:direct');
		expect(groupKey(hubCar, 1000)).toBe('lucid:direct');
		expect(groupKey(rivianCar('cfg'), 25)).toBe('rivian:direct');
	});
});

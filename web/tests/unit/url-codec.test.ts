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

import { describe, expect, it } from 'vitest';
import vectors from '../../../catalog/validation-vectors.json';
import { mapCatalogResponse } from '#lib/api/mappers.ts';
import type { CatalogResponse } from '#lib/api/types.ts';
import {
	BRAND_NAME,
	DEFAULT_DESCRIPTION,
	DEFAULT_TITLE,
	SITE_TITLE,
	buildResultsUrl,
	comparatorHref,
	decodeFilterParams,
	emptyFilters,
	fullName,
	isRadius,
	isZip,
	parseLegacyYear,
	parseRadius,
	parseSearch,
	parseView,
	plainName,
	resultsHref,
	searchDescription,
	searchTitle,
	sortLabel,
	vehicleHref
} from '#lib/url/codec.ts';

const SAMPLE_CATALOG_RESPONSE: CatalogResponse = {
	modelYearWindow: { first: 2025, last: 2027 },
	makes: [
		{
			slug: 'audi',
			name: 'Audi',
			brandColor: '#bb0a30',
			enabled: false,
			models: [
				{
					slug: 'q6-etron',
					displayName: 'Q6 e-tron®',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2025, 2026, 2027],
					aliases: [],
					showcase: [],
					capabilities: {
						hasDetail: true,
						hasWindowSticker: false,
						hasDealerVdp: true,
						needsGeo: true
					},
					enabled: false
				}
			]
		},
		{
			slug: 'bmw',
			name: 'BMW',
			brandColor: '#1c69d4',
			enabled: false,
			models: [
				{
					slug: 'ix',
					displayName: 'iX',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2025, 2026, 2027],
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
			slug: 'chevrolet',
			name: 'Chevrolet',
			brandColor: '#d1a33d',
			enabled: false,
			models: [
				{
					slug: 'equinox-ev',
					displayName: 'Equinox EV',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2025, 2026, 2027],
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
			slug: 'ford',
			name: 'Ford',
			brandColor: '#003478',
			enabled: false,
			models: [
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
				},
				{
					slug: 'e-transit',
					displayName: 'E-Transit™',
					bodyStyle: 'Van',
					lifecycle: 'active',
					commercial: true,
					supportedYears: [2026, 2027],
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
		},
		{
			slug: 'kia',
			name: 'Kia',
			brandColor: '#05141f',
			enabled: false,
			models: [
				{
					slug: 'ev6',
					displayName: 'EV6',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2025, 2026, 2027],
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
			slug: 'volkswagen',
			name: 'Volkswagen',
			brandColor: '#001e50',
			enabled: false,
			models: [
				{
					slug: 'id.4',
					displayName: 'ID.4',
					bodyStyle: 'SUV',
					lifecycle: 'active',
					commercial: false,
					supportedYears: [2025],
					aliases: [],
					showcase: [],
					capabilities: {
						hasDetail: true,
						hasWindowSticker: false,
						hasDealerVdp: true,
						needsGeo: true
					},
					enabled: false
				}
			]
		}
	]
};

const catalog = mapCatalogResponse(SAMPLE_CATALOG_RESPONSE);

describe('url/codec (shared vectors)', () => {
	it('matches every shared ZIP vector', () => {
		for (const vec of vectors.zip) {
			expect(isZip(vec.value), `zip=${JSON.stringify(vec.value)}`).toBe(vec.ui === 'valid');
		}
	});

	it('matches every shared radius vector', () => {
		for (const vec of vectors.radius) {
			const parsed = parseRadius(vec.value);
			expect(parsed.state, `radius=${JSON.stringify(vec.value)}`).toBe(vec.ui);
			if (vec.parsed != null) {
				expect(parsed.value).toBe(vec.parsed);
				expect(isRadius(parsed.value)).toBe(true);
			} else {
				expect(isRadius(parsed.value)).toBe(false);
			}
		}
	});

	it('matches every shared model vector', () => {
		for (const vec of vectors.model) {
			const key = `${vec.make}/${vec.model}`;
			expect(catalog.has(key), `model=${key}`).toBe(vec.ui === 'valid');
		}
	});

	it('matches every shared models list vector', () => {
		for (const vec of vectors.models) {
			const url = new URL(
				`https://theevfinder.com/search?models=${encodeURIComponent(vec.raw)}&zip=90210`
			);
			const q = parseSearch(url, {}, catalog);
			expect(q.models, `raw=${vec.raw}`).toEqual(vec.expected);
			expect(q.truncated, `raw=${vec.raw}`).toBe(vec.truncated);
		}
	});

	it('matches every shared zipParam vector (zip wins over zipcode)', () => {
		for (const vec of vectors.zipParam) {
			const url = new URL(`https://theevfinder.com/inventory/hyundai/ioniq-5?${vec.query}`);
			const q = parseSearch(url, { make: 'hyundai', model: 'ioniq-5' }, catalog);
			expect(q.zip).toBe(vec.expected);
		}
	});

	it('matches every shared legacyYearSegment vector and invalidates non-year 3-segment paths', () => {
		for (const vec of vectors.legacyYearSegment) {
			const res = parseLegacyYear(vec.value, catalog.modelYearWindow);
			expect(res.outcome, `year=${vec.value}`).toBe(vec.outcome);
			if (vec.outcome === 'serve' && res.outcome === 'serve') {
				expect(res.year).toBe(vec.year);
			}
		}

		// Non-year 3-segment path must yield empty models so it redirects to /
		const badPath = parseSearch(
			new URL('https://theevfinder.com/inventory/20x6/hyundai/ioniq-5?zip=90210&radius=25'),
			{ year: '20x6', make: 'hyundai', model: 'ioniq-5' },
			catalog
		);
		expect(badPath.models).toEqual([]);

		// Out-of-window legacy year marks legacyYearPath=true with year=null
		const oldPath = parseSearch(
			new URL('https://theevfinder.com/inventory/2023/hyundai/ioniq-5'),
			{ year: '2023', make: 'hyundai', model: 'ioniq-5' },
			catalog
		);
		expect(oldPath.models).toEqual(['hyundai/ioniq-5']);
		expect(oldPath.year).toBeNull();
		expect(oldPath.legacyYearPath).toBe(true);
	});

	it('matches every shared view vector and respects preferredView fallback', () => {
		for (const vec of vectors.view) {
			expect(parseView(vec.value)).toBe(vec.resolved);
		}
		expect(parseView('grid', 'builds')).toBe('builds');
		expect(parseView(null, 'map')).toBe('map');
		expect(parseView('dealers', 'builds')).toBe('dealers');
	});
});

describe('url/codec builders & titles', () => {
	it('builds canonical single-model and multi-model results URLs always emitting view and never emitting zipcode', () => {
		expect(resultsHref({ models: ['hyundai/ioniq-5'], zip: '00501', radius: 25 })).toBe(
			'/inventory/hyundai/ioniq-5?zip=00501&radius=25&view=table'
		);
		expect(
			resultsHref({
				models: ['hyundai/ioniq-5', 'kia/ev6'],
				zip: '90210',
				radius: 30,
				view: 'builds'
			})
		).toBe('/search?models=hyundai/ioniq-5,kia/ev6&zip=90210&radius=30&view=builds');
		expect(
			resultsHref({ models: ['hyundai/ioniq-5'], zip: '90210', radius: 25, view: 'table' })
		).toContain('view=table');
	});

	it('builds vehicle-only Share Window Sticker links carrying zero search or filter keys', () => {
		const matrix = [
			{
				vin: 'km8krddf0su123456',
				modelKey: 'hyundai/ioniq-5',
				makeSlug: 'hyundai',
				detailRef: 'opaque-ref-1'
			},
			{
				vin: '7YAKR4DA8VY083865',
				modelKey: 'hyundai/ioniq-5',
				makeSlug: 'hyundai',
				detailRef: null
			},
			{ vin: '3FMTK3R77TMA11633', modelKey: 'ford/mustang-mach-e', detailRef: 'a/b+c=d' },
			{
				vin: 'WA1L2BGE0TA012345',
				modelKey: 'audi/q6-etron',
				makeSlug: 'audi',
				detailRef: 'q6-etron~2027~USA08B14'
			}
		];

		const forbiddenParams = [
			'models',
			'zip',
			'zipcode',
			'radius',
			'view',
			'years',
			'only',
			'price',
			'color',
			'interior',
			'avail',
			'below',
			'drive',
			'trim',
			'dealer',
			'unspec',
			'sort',
			'group',
			'pins',
			'compare'
		];

		for (const item of matrix) {
			const href = vehicleHref(item);
			const parsed = new URL(href, 'https://theevfinder.com');
			expect(parsed.pathname).toBe('/search');
			expect(parsed.searchParams.get('vin')).toBe(item.vin.toUpperCase());
			expect(parsed.searchParams.get('make')).toBe(item.modelKey.split('/')[0]);
			if (item.detailRef) {
				expect(parsed.searchParams.get('ref')).toBe(item.detailRef);
			} else {
				expect(parsed.searchParams.has('ref')).toBe(false);
			}
			for (const forbidden of forbiddenParams) {
				expect(parsed.searchParams.has(forbidden), `${forbidden} leaked in ${href}`).toBe(false);
			}
		}

		// Compact ~-delimited detailRef stays literal in the serialized URL (never %7E).
		const compactHref = vehicleHref({
			vin: 'WA1L2BGE0TA012345',
			modelKey: 'audi/q6-etron',
			makeSlug: 'audi',
			detailRef: 'q6-etron~2027~USA08B14'
		});
		expect(compactHref).toContain('ref=q6-etron~2027~USA08B14');
		expect(compactHref).not.toContain('%7E');
		expect(new URL(compactHref, 'https://theevfinder.com').searchParams.get('ref')).toBe(
			'q6-etron~2027~USA08B14'
		);
	});

	it('builds Share Comparator links with models, zip, radius, view, pins and compare=1', () => {
		const href = comparatorHref({
			models: ['hyundai/ioniq-5', 'kia/ev6', 'hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			pins: ['km8krddf0su123456', '7YAKR4DA8VY083865']
		});
		expect(href).toBe(
			'/search?models=hyundai/ioniq-5,kia/ev6&zip=90210&radius=25&view=table&pins=KM8KRDDF0SU123456,7YAKR4DA8VY083865&compare=1'
		);
	});

	it('produces exact titles (SITE_TITLE) and descriptions (BRAND_NAME) for 0, 1, 2, and 3-5 models', () => {
		expect(SITE_TITLE).toBe('The EV Finder');
		expect(BRAND_NAME).toBe('The EVFinder');
		expect(DEFAULT_TITLE).toBe('The EV Finder | Find Your New Electric Vehicle');
		expect(searchTitle([], catalog)).toBe(DEFAULT_TITLE);
		expect(searchDescription([], catalog)).toBe(DEFAULT_DESCRIPTION);

		expect(searchTitle(['bmw/ix'], catalog)).toBe('BMW iX Inventory | The EV Finder');
		expect(searchDescription(['bmw/ix'], catalog)).toBe(
			'Easily search hundreds of car dealers in your area to find your perfect new BMW iX with the EVFinder.'
		);

		expect(searchTitle(['bmw/ix', 'kia/ev6'], catalog)).toBe(
			'BMW iX + Kia EV6 Inventory | The EV Finder'
		);
		expect(searchDescription(['bmw/ix', 'kia/ev6'], catalog)).toBe(
			'Easily search hundreds of car dealers in your area to compare new BMW iX and Kia EV6 with the EVFinder.'
		);

		expect(
			searchTitle(['bmw/ix', 'kia/ev6', 'hyundai/ioniq-5', 'ford/mustang-mach-e'], catalog)
		).toBe('BMW iX, Kia EV6 + 2 More Inventory | The EV Finder');
		expect(searchDescription(['bmw/ix', 'kia/ev6', 'hyundai/ioniq-5'], catalog)).toBe(
			'Easily search hundreds of car dealers in your area to compare new BMW iX, Kia EV6 and Hyundai IONIQ 5 with the EVFinder.'
		);
	});

	it('round-trips filter values containing commas, ampersands, and percent signs using single %2C', () => {
		const filters = {
			...emptyFilters(),
			years: [2026, 2027],
			families: ['blue', 'white'],
			interiors: ['hyundai/ioniq-5|Dark Gray, Slate & Black'],
			drivetrains: ['AWD'],
			availability: ['IN_STOCK' as const],
			trims: ['hyundai/ioniq-5|Limited 100% EV, AWD & Tech'],
			dealers: ['hyundai:CA123', 'Smith, Jones & Co'],
			minPrice: 35000,
			maxPrice: 55000,
			belowMsrp: true,
			includeUnspecifiedInterior: true
		};

		const built = buildResultsUrl({
			models: ['hyundai/ioniq-5', 'kia/ev6'],
			zip: '90210',
			radius: 25,
			view: 'builds',
			filters,
			sort: 'price',
			sortDir: -1,
			groupBuilds: false,
			focusModel: 'hyundai/ioniq-5'
		});

		// Must emit single %2C (never double-encoded %252C) for embedded commas
		expect(built).toContain('Smith%2C%20Jones%20%26%20Co');
		expect(built).not.toContain('%252C');
		expect(built).toContain('view=builds');

		const url = new URL(built, 'https://theevfinder.com');
		const decoded = decodeFilterParams(url.search, ['hyundai/ioniq-5', 'kia/ev6']);
		expect(decoded.filters).toEqual(filters);
		expect(decoded.sort).toBe('price');
		expect(decoded.sortDir).toBe(-1);
		expect(decoded.groupBuilds).toBe(false);
		expect(decoded.focusModel).toBe('hyundai/ioniq-5');
	});

	it('decodes legacy filter aliases, ORANGE_YELLOW, and exact ext color names into canonical keys', () => {
		const raw =
			'?ext=Blue,Atlas+White&color=ORANGE_YELLOW&pri=55000&instock=1&dri=awd&tri=Limited&dea=Smith%2C+Jones&veh=hyundai/ioniq-5&blw=1&intu=1&grp=0&sort=savings';
		const decoded = decodeFilterParams(raw, ['hyundai/ioniq-5'], 2026);
		expect(decoded.filters.years).toEqual([2026]);
		expect(decoded.filters.families).toEqual(['other', 'blue']);
		expect(decoded.filters.exteriorColors).toEqual(['Atlas White']);
		expect(decoded.filters.maxPrice).toBe(55000);
		expect(decoded.filters.availability).toEqual(['IN_STOCK']);
		expect(decoded.filters.drivetrains).toEqual(['AWD']);
		expect(decoded.filters.trims).toEqual(['Limited']);
		expect(decoded.filters.dealers).toEqual(['Smith, Jones']);
		expect(decoded.filters.belowMsrp).toBe(true);
		expect(decoded.filters.includeUnspecifiedInterior).toBe(true);
		expect(decoded.groupBuilds).toBe(false);
		expect(decoded.focusModel).toBe('hyundai/ioniq-5');
		expect(decoded.sort).toBe('savings');
		expect(decoded.sortDir).toBe(1);

		const canonical = buildResultsUrl({
			models: ['hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			view: 'table',
			...decoded
		});
		expect(canonical).not.toContain('ext=');
		expect(canonical).not.toContain('pri=');
		expect(canonical).not.toContain('instock=');
		expect(canonical).toContain('color=OTHER,BLUE');
		expect(canonical).toContain('price=-55000');
		expect(canonical).toContain('avail=IN_STOCK');
		expect(canonical).toContain('below=1');
		expect(canonical).toContain('unspec=interior');
		expect(canonical).toContain('group=0');
		expect(canonical).toContain('dealer=Smith%2C%20Jones');

		// Also handles a URLSearchParams instance directly without breaking comma-separated lists
		const fromSp = decodeFilterParams(new URLSearchParams('color=BLUE,WHITE&drive=AWD,RWD'), [
			'hyundai/ioniq-5'
		]);
		expect(fromSp.filters.families).toEqual(['blue', 'white']);
		expect(fromSp.filters.drivetrains).toEqual(['AWD', 'RWD']);
	});

	it('exposes name and sortLabel helpers', () => {
		expect(plainName('Mustang Mach-E®')).toBe('Mustang Mach-E');
		expect(plainName('E-Transit™')).toBe('E-Transit');
		expect(fullName({ make: 'Hyundai', model: 'IONIQ 5' })).toBe('Hyundai IONIQ 5');
		expect(sortLabel('price', 1)).toBe('Lowest price');
		expect(sortLabel('price', -1)).toBe('Highest price');
	});

	it('preserves lowercase 32-hex listing IDs in vehicleHref/comparatorHref and uses direct-sales description', () => {
		const configId = '945da45599a047cbd4a0c7144fa2b497';
		const href = vehicleHref({
			id: configId.toUpperCase(),
			vin: null,
			modelKey: 'rivian/r1s',
			makeSlug: 'rivian',
			detailRef: null
		});
		expect(href).toBe(`/search?vin=${configId}&make=rivian`);

		const cmp = comparatorHref({
			models: ['rivian/r1s', 'hyundai/ioniq-5'],
			zip: '90210',
			radius: 25,
			pins: [configId.toUpperCase(), 'km8krddf0su123456']
		});
		expect(cmp).toBe(
			`/search?models=rivian/r1s,hyundai/ioniq-5&zip=90210&radius=25&view=table&pins=${configId},KM8KRDDF0SU123456&compare=1`
		);

		const directCatalog = mapCatalogResponse({
			...SAMPLE_CATALOG_RESPONSE,
			makes: [
				...SAMPLE_CATALOG_RESPONSE.makes,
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
		expect(searchDescription(['rivian/r1s'], directCatalog)).toContain('direct delivery');
		expect(searchDescription(['rivian/r1s'], directCatalog)).not.toContain('car dealers');
		// Mixed direct + dealer search keeps the dealer comparison wording
		expect(searchDescription(['rivian/r1s', 'hyundai/ioniq-5'], directCatalog)).toContain(
			'car dealers'
		);
	});
});

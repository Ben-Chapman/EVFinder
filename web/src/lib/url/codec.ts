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

// Pure URL codec.
// Zero Svelte or $app imports so unit tests can exercise it directly against shared test vectors.
import type {
	AvailabilityStatus,
	CatalogLookup,
	CatalogModel,
	SortDir,
	SortKey,
	UiVehicle,
	View,
	YearWindow
} from '../api/types.ts';
import { normalizeListingId } from '../vin/wmi.ts';

export const DEFAULT_RADIUS = 25;
export const MAX_RADIUS = 250;
export const RADII = [10, 25, 50, 100, MAX_RADIUS] as const;
export const MAX_MODELS = 5;
export const SHORTLIST_MAX = 5;

/** Browser tab / OpenGraph / manifest title text; intentionally split from in-page BRAND_NAME. */
export const SITE_TITLE = 'The EV Finder';
/** Visible logo, wordmark, footer, and in-page brand copy. */
export const BRAND_NAME = 'The EVFinder';
export const DEFAULT_TITLE = `${SITE_TITLE} | Find Your New Electric Vehicle`;
export const DEFAULT_DESCRIPTION =
	'Search new electric vehicle inventory from every major manufacturer near you. Compare up to five EVs at once.';

/** Validation guidance beside controls. */
export const ZIP_MESSAGE = 'Please enter a valid US ZIP Code.';
export const RADIUS_MESSAGE = 'Choose a search radius.';
export const MODELS_EMPTY_MESSAGE = 'Choose 1 to 5 vehicles to search.';
export const MODELS_MAX_MESSAGE = 'You can search up to 5 vehicles. Remove one to add another.';

const VALID_VIEWS: Readonly<Record<string, View>> = {
	table: 'table',
	builds: 'builds',
	map: 'map',
	dealers: 'dealers'
};

const KNOWN_COLOR_FAMILIES = new Set<string>([
	'black',
	'white',
	'gray',
	'silver',
	'blue',
	'red',
	'green',
	'brown',
	'other'
]);

export const SORTS: Record<SortKey, readonly [ascending: string, descending: string]> = {
	distance: ['Distance', 'Farthest first'],
	price: ['Lowest price', 'Highest price'],
	savings: ['Biggest savings', 'Smallest savings'],
	stock: ['Availability', 'Latest availability first'],
	year: ['Model year', 'Oldest model year first'],
	vehicle: ['Vehicle', 'Vehicle, Z–A'],
	color: ['Exterior color', 'Exterior color, Z–A'],
	drive: ['Drivetrain', 'Drivetrain, Z–A'],
	dealer: ['Dealer', 'Dealer, Z–A']
};

export const sortLabel = (key: SortKey, dir: SortDir): string => SORTS[key][dir === 1 ? 0 : 1];

/** Strip trademark symbols for compact display. */
export const plainName = (name: string): string => name.replace(/[®™]/g, '');

export const fullName = (m: Pick<CatalogModel, 'make' | 'model'>): string => `${m.make} ${m.model}`;

/** Five digits from 00501 to 99950 (USPS range), leading zeros preserved. */
export const isZip = (z: string): boolean =>
	/^\d{5}$/.test(z) && Number(z) >= 501 && Number(z) <= 99950;

/** Whole miles from 1 to 250. */
export const isRadius = (r: number): boolean => Number.isInteger(r) && r >= 1 && r <= MAX_RADIUS;

export interface ParsedRadius {
	state: 'default' | 'valid' | 'invalid';
	value: number;
}

/** Parse radius query value without clamping invalid numbers. */
export function parseRadius(raw: string | null | undefined): ParsedRadius {
	const trimmed = (raw ?? '').trim();
	if (trimmed === '') return { state: 'default', value: DEFAULT_RADIUS };
	if (!/^\d+$/.test(trimmed)) return { state: 'invalid', value: NaN };
	const n = Number(trimmed);
	return isRadius(n) ? { state: 'valid', value: n } : { state: 'invalid', value: n };
}

export type LegacyYearOutcome =
	| { outcome: 'serve'; year: number }
	| { outcome: 'redirect'; year: number }
	| { outcome: 'not_year' };

/** Evaluate legacy /inventory/{year}/... segment against the configured model-year window. */
export function parseLegacyYear(
	raw: string | null | undefined,
	window: YearWindow = { first: 2025, last: 2027 }
): LegacyYearOutcome {
	const trimmed = (raw ?? '').trim();
	if (!/^\d{4}$/.test(trimmed)) return { outcome: 'not_year' };
	const year = Number(trimmed);
	if (year >= window.first && year <= window.last) return { outcome: 'serve', year };
	return { outcome: 'redirect', year };
}

/** Parse view query param with fallback to stored preference, else 'table'. */
export function parseView(raw: string | null | undefined, fallback: View = 'table'): View {
	if (!raw) return fallback;
	return VALID_VIEWS[raw.trim().toLowerCase()] ?? fallback;
}

export interface SearchQuery {
	models: string[];
	zip: string;
	/** Miles as the link supplies them; may be NaN or out-of-range when invalid. */
	radius: number;
	view: View;
	/** Legacy /inventory/{year}/... path year in window; preselects that year filter. */
	year: number | null;
	/** True when incoming URL came from a legacy 3-segment year path needing URL normalization. */
	legacyYearPath?: boolean;
	/** True when incoming URL supplied more than MAX_MODELS valid entries. */
	truncated?: boolean;
	/** Any unrecognized/mismatched model slugs dropped from the incoming URL. */
	droppedModels?: string[];
}

export function parseSearch(
	url: URL,
	params: Record<string, string | undefined>,
	catalog: Pick<CatalogLookup, 'has' | 'modelYearWindow'>,
	opts: { preferredView?: View } = {}
): SearchQuery {
	const q = url.searchParams;
	const zip = (q.get('zip') ?? q.get('zipcode') ?? '').trim();
	const parsedRadius = parseRadius(q.get('radius'));
	const view = parseView(q.get('view'), opts.preferredView ?? 'table');

	// A 3-segment /inventory/{year}/{make}/{model} with a non-year segment (e.g. `20x6`) is invalid.
	let year: number | null = null;
	let legacyYearPath = false;
	if (params.year !== undefined) {
		const legacyYear = parseLegacyYear(params.year, catalog.modelYearWindow);
		if (legacyYear.outcome === 'not_year') {
			return {
				models: [],
				zip,
				radius: parsedRadius.value,
				view,
				year: null,
				legacyYearPath: false,
				truncated: false,
				droppedModels: []
			};
		}
		legacyYearPath = true;
		if (legacyYear.outcome === 'serve') year = legacyYear.year;
	}

	let rawModels: string[];
	if (params.make && params.model) {
		rawModels = [`${params.make.trim().toLowerCase()}/${params.model.trim().toLowerCase()}`];
	} else {
		rawModels = (q.get('models') ?? '')
			.split(',')
			.map((s) => s.trim().toLowerCase())
			.filter(Boolean);
	}

	const seen = new Set<string>();
	const valid: string[] = [];
	const droppedModels: string[] = [];
	for (const key of rawModels) {
		if (seen.has(key)) continue;
		seen.add(key);
		if (catalog.has(key)) valid.push(key);
		else droppedModels.push(key);
	}

	const truncated = valid.length > MAX_MODELS;
	const models = valid.slice(0, MAX_MODELS);

	return {
		models,
		zip,
		radius: parsedRadius.value,
		view,
		year,
		legacyYearPath,
		truncated,
		droppedModels
	};
}

/** Page title for 0, 1, 2, or 3–5 models. */
export function searchTitle(
	models: readonly string[],
	catalog: Pick<CatalogLookup, 'get'>
): string {
	const names = models
		.map((k) => catalog.get(k))
		.filter((m): m is CatalogModel => m != null)
		.map((m) => `${m.make} ${m.model}`);

	if (names.length === 0) return DEFAULT_TITLE;
	if (names.length === 1) return `${names[0]} Inventory | ${SITE_TITLE}`;
	if (names.length === 2) return `${names[0]} + ${names[1]} Inventory | ${SITE_TITLE}`;
	return `${names[0]}, ${names[1]} + ${names.length - 2} More Inventory | ${SITE_TITLE}`;
}

/** Meta description for 0, 1, or 2–5 models. */
export function searchDescription(
	models: readonly string[],
	catalog: Pick<CatalogLookup, 'get'>
): string {
	const resolved = models.map((k) => catalog.get(k)).filter((m): m is CatalogModel => m != null);
	const names = resolved.map((m) => `${m.make} ${m.model}`);

	if (names.length === 0) return DEFAULT_DESCRIPTION;
	const allDirect = resolved.every((m) => m.capabilities.directSales === true);
	if (names.length === 1) {
		if (allDirect) {
			return `Browse available new ${names[0]} inventory for direct delivery to your ZIP with the EVFinder.`;
		}
		return `Easily search hundreds of car dealers in your area to find your perfect new ${names[0]} with the EVFinder.`;
	}
	const list =
		names.length === 2
			? `${names[0]} and ${names[1]}`
			: `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
	if (allDirect) {
		return `Browse available new ${list} inventory for direct delivery to your ZIP with the EVFinder.`;
	}
	return `Easily search hundreds of car dealers in your area to compare new ${list} with the EVFinder.`;
}

/**
 * Canonical search URL:
 * 1 model → /inventory/{make}/{model}?zip=…&radius=…&view=…
 * 2–5 models → /search?models=…&zip=…&radius=…&view=…
 * Always emits `view` so shared links show the sender's view rather than the recipient's preference.
 */
export function resultsHref(
	q: Pick<SearchQuery, 'models' | 'zip' | 'radius'> & { view?: View }
): string {
	const parts: string[] = [];
	let path: string;
	if (q.models.length === 1) {
		path = `/inventory/${q.models[0]}`;
	} else {
		path = '/search';
		parts.push(`models=${q.models.join(',')}`);
	}
	parts.push(`zip=${encodeURIComponent(q.zip)}`);
	parts.push(`radius=${encodeURIComponent(String(q.radius))}`);
	parts.push(`view=${encodeURIComponent(q.view ?? 'table')}`);
	return `${path}?${parts.join('&')}`;
}

/** Make slug from a vehicle record or modelKey (`hyundai/ioniq-5` → `hyundai`). */
export const makeSlugOf = (v: Pick<UiVehicle, 'modelKey'> & { makeSlug?: string }): string =>
	v.makeSlug || v.modelKey.split('/')[0];

/**
 * Vehicle-only share link: `/search?vin={VIN}&make={makeSlug}[&ref={detailRef}]`.
 * Built strictly from the record — never carries models, zip, radius, view, filters, sort or pins.
 */
export function vehicleHref(v: {
	id?: string;
	vin?: string | null;
	modelKey: string;
	detailRef?: string | null;
	makeSlug?: string;
}): string {
	const rawId = v.id ?? v.vin ?? '';
	const parts = [
		`vin=${encodeURIComponent(normalizeListingId(rawId))}`,
		`make=${encodeURIComponent(makeSlugOf(v))}`
	];
	if (v.detailRef) parts.push(`ref=${encodeURIComponent(v.detailRef)}`);
	return `/search?${parts.join('&')}`;
}

/** Share Comparator link: models of compared vehicles + zip + radius + view + pins + compare=1. */
export function comparatorHref(opts: {
	models: readonly string[];
	zip: string;
	radius: number;
	pins: readonly string[];
	view?: View;
}): string {
	const models = [...new Set(opts.models)].slice(0, MAX_MODELS);
	const base = resultsHref({
		models,
		zip: opts.zip,
		radius: opts.radius,
		view: opts.view ?? 'table'
	});
	const pins = opts.pins.slice(0, SHORTLIST_MAX).map(normalizeListingId);
	return `${base}&pins=${pins.join(',')}&compare=1`;
}

// ---------- Filter URL encoding & decoding ----------

export interface Filters {
	years: number[];
	families: string[];
	/** Legacy `ext` exact exterior color names (e.g. "Atlas White"); normalized to families once loaded. */
	exteriorColors: string[];
	interiors: string[];
	drivetrains: string[];
	availability: AvailabilityStatus[];
	trims: string[];
	dealers: string[];
	minPrice: number | null;
	maxPrice: number | null;
	belowMsrp: boolean;
	includeUnspecifiedInterior: boolean;
}

export type FacetKey =
	'years' | 'families' | 'interiors' | 'drivetrains' | 'availability' | 'trims' | 'dealers';

export const emptyFilters = (): Filters => ({
	years: [],
	families: [],
	exteriorColors: [],
	interiors: [],
	drivetrains: [],
	availability: [],
	trims: [],
	dealers: [],
	minPrice: null,
	maxPrice: null,
	belowMsrp: false,
	includeUnspecifiedInterior: false
});

/** Encode a single filter item for a comma-delimited query value (single `%2C` for commas). */
function encodeFilterItem(value: string): string {
	return encodeURIComponent(value)
		.replace(/%2F/gi, '/')
		.replace(/%7E/gi, '~')
		.replace(/%3A/gi, ':');
}

/** Encode a list of filter values joined by literal `,`, with internal commas as `%2C`. */
export function encodeFilterList(values: readonly string[]): string {
	return values.map(encodeFilterItem).join(',');
}

/** Extract raw (still percent-encoded) values for `key` from a query string so `%2C` stays distinct from `,`. */
function getRawParamValues(rawSearch: string, key: string): string[] {
	const query = rawSearch.startsWith('?') ? rawSearch.slice(1) : rawSearch;
	if (!query) return [];
	const out: string[] = [];
	for (const pair of query.split('&')) {
		if (!pair) continue;
		const eq = pair.indexOf('=');
		const rawKey = eq === -1 ? pair : pair.slice(0, eq);
		let decodedKey: string;
		try {
			decodedKey = decodeURIComponent(rawKey.replace(/\+/g, ' '));
		} catch {
			decodedKey = rawKey;
		}
		if (decodedKey === key) {
			out.push(eq === -1 ? '' : pair.slice(eq + 1));
		}
	}
	return out;
}

/** Decode a comma-separated list of raw percent-encoded values (`,` splits, `%2C` is literal comma). */
export function decodeRawFilterList(rawValues: readonly string[]): string[] {
	const out: string[] = [];
	const seen = new Set<string>();
	for (const raw of rawValues) {
		if (!raw) continue;
		for (const part of raw.split(',')) {
			if (!part) continue;
			let decoded: string;
			try {
				decoded = decodeURIComponent(part.replace(/\+/g, ' '));
			} catch {
				decoded = part;
			}
			if (decoded && !seen.has(decoded)) {
				seen.add(decoded);
				out.push(decoded);
			}
		}
	}
	return out;
}

const VALID_AVAIL = new Set<string>(['IN_STOCK', 'IN_TRANSIT', 'IN_PRODUCTION', 'UNKNOWN']);
const LEGACY_AVAIL_MAP: Readonly<Record<string, AvailabilityStatus>> = {
	IN_STOCK: 'IN_STOCK',
	'ON LOT': 'IN_STOCK',
	'DEALER STOCK': 'IN_STOCK',
	'IN STOCK': 'IN_STOCK',
	IN_TRANSIT: 'IN_TRANSIT',
	'IN TRANSIT': 'IN_TRANSIT',
	IN_PRODUCTION: 'IN_PRODUCTION',
	'IN PRODUCTION': 'IN_PRODUCTION',
	UNKNOWN: 'UNKNOWN'
};

export interface DecodedFilterState {
	filters: Filters;
	sort: SortKey;
	sortDir: SortDir;
	groupBuilds: boolean;
	focusModel: string | null;
}

function normalizeColorFamilyToken(token: string): string | null {
	const lower = token.trim().toLowerCase();
	if (lower === 'orange_yellow') return 'other';
	if (KNOWN_COLOR_FAMILIES.has(lower)) return lower;
	return null;
}

/** Parse canonical filter/view params plus legacy aliases from a raw search string or URLSearchParams. */
export function decodeFilterParams(
	input: URLSearchParams | string,
	validModels: readonly string[],
	preselectYear: number | null = null
): DecodedFilterState {
	const sp = typeof input === 'string' ? new URLSearchParams(input) : input;
	const listOf =
		typeof input === 'string'
			? (...keys: string[]) => decodeRawFilterList(keys.flatMap((k) => getRawParamValues(input, k)))
			: (...keys: string[]) => {
					const out: string[] = [];
					const seen = new Set<string>();
					for (const k of keys) {
						for (const raw of input.getAll(k)) {
							for (const part of raw.split(',')) {
								if (part && !seen.has(part)) {
									seen.add(part);
									out.push(part);
								}
							}
						}
					}
					return out;
				};

	const f = emptyFilters();

	// Years: canonical `years`, short alias `yr`
	const rawYears = listOf('years', 'yr');
	f.years = rawYears.map(Number).filter((y) => Number.isInteger(y) && y >= 2000 && y <= 2100);
	if (!f.years.length && preselectYear != null) f.years = [preselectYear];

	// Exterior color family (`color`) + legacy `ext` (accepts both family names and exact color names)
	const familySet = new Set<string>();
	const exactColors: string[] = [];
	for (const c of listOf('color')) {
		const fam = normalizeColorFamilyToken(c);
		if (fam) familySet.add(fam);
	}
	for (const ext of listOf('ext')) {
		const fam = normalizeColorFamilyToken(ext);
		if (fam) familySet.add(fam);
		else exactColors.push(ext);
	}
	f.families = [...familySet];
	f.exteriorColors = exactColors;

	// Interior color: canonical `interior`, legacy `int`
	f.interiors = listOf('interior', 'int');

	// Drivetrain: canonical `drive`, legacy `dri`, plus legacy `awd=1`
	f.drivetrains = listOf('drive', 'dri').map((d) => d.toUpperCase());
	if (sp.get('awd') === '1' && !f.drivetrains.includes('AWD')) f.drivetrains.push('AWD');

	// Availability: canonical `avail`, legacy `inv`, `instock=1`, short alias `lot=1`
	const rawAvail = listOf('avail', 'inv');
	const availSet = new Set<AvailabilityStatus>();
	for (const a of rawAvail) {
		const upper = a.trim().toUpperCase();
		if (VALID_AVAIL.has(upper)) availSet.add(upper as AvailabilityStatus);
		else if (upper in LEGACY_AVAIL_MAP) availSet.add(LEGACY_AVAIL_MAP[upper]);
	}
	if (sp.get('lot') === '1' || sp.get('instock') === '1') availSet.add('IN_STOCK');
	f.availability = [...availSet];

	// Trim: canonical `trim` (`make/model~trim`), legacy `tri` (normalizes `~` → `|`)
	f.trims = listOf('trim', 'tri').map((t) => t.replace('~', '|'));

	// Dealer: canonical `dealer`, legacy `dea`
	f.dealers = listOf('dealer', 'dea');

	// Price: canonical `price=min-max` (e.g. `30000-55000`, `-55000`, `30000-`), legacy `pri=55000`
	const priceParam = sp.get('price');
	if (priceParam) {
		const parts = priceParam.split('-');
		if (parts.length === 2) {
			const min = Number(parts[0]);
			const max = Number(parts[1]);
			if (parts[0] && Number.isFinite(min) && min > 0) f.minPrice = min;
			if (parts[1] && Number.isFinite(max) && max > 0) f.maxPrice = max;
		} else {
			const max = Number(priceParam);
			if (Number.isFinite(max) && max > 0) f.maxPrice = max;
		}
	} else {
		const pri = Number(sp.get('pri'));
		if (Number.isFinite(pri) && pri > 0) f.maxPrice = pri;
	}

	// Below MSRP: canonical `below=1`, short alias `blw=1`
	f.belowMsrp = sp.get('below') === '1' || sp.get('blw') === '1';

	// Include unspecified: canonical `unspec=interior`, short alias `intu=1`
	const unspec = listOf('unspec').map((s) => s.toLowerCase());
	f.includeUnspecifiedInterior = unspec.includes('interior') || sp.get('intu') === '1';

	// Sort: `sort=price` ascending, `sort=-price` descending
	let sort: SortKey = 'distance';
	let sortDir: SortDir = 1;
	const sortRaw = sp.get('sort');
	if (sortRaw) {
		const key = sortRaw.replace(/^-/, '') as SortKey;
		if (key in SORTS) {
			sort = key;
			sortDir = sortRaw.startsWith('-') ? -1 : 1;
		}
	}

	// Group builds: canonical `group=0`, short alias `grp=0`
	const groupBuilds = sp.get('group') !== '0' && sp.get('grp') !== '0';

	// Model isolation: canonical `only`, legacy `veh`
	const only = (sp.get('only') ?? sp.get('veh'))?.trim().toLowerCase() ?? null;
	const focusModel = only && validModels.includes(only) ? only : null;

	return { filters: f, sort, sortDir, groupBuilds, focusModel };
}

/** Build the canonical query-string fragment for filter, sort, group, only, vin, pins, compare. */
export function buildResultsUrl(opts: {
	models: readonly string[];
	zip: string;
	radius: number;
	view: View;
	filters: Filters;
	sort: SortKey;
	sortDir: SortDir;
	groupBuilds: boolean;
	focusModel: string | null;
	vin?: string | null;
	pins?: readonly string[] | null;
	compare?: boolean;
}): string {
	const base = resultsHref({
		models: [...opts.models],
		zip: opts.zip,
		radius: opts.radius,
		view: opts.view
	});
	const extras: [string, string][] = [];
	const f = opts.filters;

	// Remaining keys sorted alphabetically
	if (f.availability.length) extras.push(['avail', encodeFilterList(f.availability)]);
	if (f.belowMsrp) extras.push(['below', '1']);
	if (f.families.length) {
		extras.push(['color', encodeFilterList(f.families.map((c) => c.toUpperCase()))]);
	}
	if (opts.compare) extras.push(['compare', '1']);
	if (f.dealers.length) extras.push(['dealer', encodeFilterList(f.dealers)]);
	if (f.drivetrains.length) extras.push(['drive', encodeFilterList(f.drivetrains)]);
	if (!opts.groupBuilds) extras.push(['group', '0']);
	if (f.interiors.length) extras.push(['interior', encodeFilterList(f.interiors)]);
	if (opts.focusModel) extras.push(['only', encodeFilterItem(opts.focusModel)]);
	if (opts.pins?.length) extras.push(['pins', opts.pins.map(normalizeListingId).join(',')]);
	if (f.minPrice != null || f.maxPrice != null) {
		extras.push(['price', `${f.minPrice ?? ''}-${f.maxPrice ?? ''}`]);
	}
	if (opts.sort !== 'distance' || opts.sortDir !== 1) {
		extras.push(['sort', `${opts.sortDir === -1 ? '-' : ''}${opts.sort}`]);
	}
	if (f.trims.length) {
		extras.push(['trim', encodeFilterList(f.trims.map((t) => t.replace('|', '~')))]);
	}
	if (f.includeUnspecifiedInterior) extras.push(['unspec', 'interior']);
	if (opts.vin) extras.push(['vin', normalizeListingId(opts.vin)]);
	if (f.years.length) extras.push(['years', encodeFilterList(f.years.map(String))]);

	if (extras.length === 0) return base;
	return `${base}&${extras.map(([k, v]) => `${k}=${v}`).join('&')}`;
}

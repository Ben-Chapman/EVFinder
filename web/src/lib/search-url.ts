// URL contract for searches (URL-001/002/005) and vehicle-only links (URL-008). The URL is the source of
// truth for the search; filter changes are written with replaceState so they never add history entries.
import { BY_KEY, DEFAULT_RADIUS, MAX_MODELS, MAX_RADIUS, plainName } from './catalog';
import type { SortDir, SortKey, Vehicle, View } from './types';

export interface SearchQuery {
	models: string[];
	zip: string;
	/** Miles as the link gives them; a link may carry anything, so `isRadius` decides whether it can search. */
	radius: number;
	view: View;
	/** Legacy /inventory/{year}/... paths preselect that model year. */
	year: number | null;
}

const VIEWS: Record<string, View> = { table: 'table', builds: 'builds', map: 'map', dealers: 'dealers' };
/** Sort names for both directions, so the rail's menu and the table headers always show a real name. */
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
export const sortLabel = (key: SortKey, dir: SortDir) => SORTS[key][dir === 1 ? 0 : 1];

/** SRCH-002: five digits from 00501 to 99950 (the USPS range), leading zeros kept. */
export const isZip = (z: string) => /^\d{5}$/.test(z) && +z >= 501 && +z <= 99950;
/** SRCH-003: whole miles from 1 to 250. */
export const isRadius = (r: number) => Number.isInteger(r) && r >= 1 && r <= MAX_RADIUS;
/** SRCH-004 guidance beside the ZIP field and the radius control. */
export const ZIP_MESSAGE = 'Please enter a valid US ZIP Code.';
export const RADIUS_MESSAGE = 'Choose a search radius.';

/** Page title of a search (SEO-002). */
export const searchTitle = (models: string[]) =>
	`${models.map((k) => `${BY_KEY[k].make} ${plainName(BY_KEY[k].model)}`).join(' vs ')} Inventory | The EVFinder`;

export function parseSearch(url: URL, params: Record<string, string | undefined>): SearchQuery {
	const q = url.searchParams;
	let models: string[];
	if (params.make && params.model) {
		models = [`${params.make.toLowerCase()}/${params.model.toLowerCase()}`];
	} else {
		models = (q.get('models') ?? '')
			.split(',')
			.map((s) => s.trim().toLowerCase())
			.filter(Boolean);
	}
	models = [...new Set(models.filter((k) => BY_KEY[k]))].slice(0, MAX_MODELS);
	const zip = (q.get('zip') ?? q.get('zipcode') ?? '').trim();
	// Digits become a number and anything else NaN, never clamped or defaulted: 0, 300 or "abc" must show the
	// radius message and run no search (SRCH-003/004). Absent or empty is neutral: the default preset.
	const radiusRaw = (q.get('radius') ?? '').trim();
	const radius = radiusRaw === '' ? DEFAULT_RADIUS : /^\d+$/.test(radiusRaw) ? Number(radiusRaw) : NaN;
	const year = params.year && /^\d{4}$/.test(params.year) ? Number(params.year) : null;
	return { models, zip, radius, view: VIEWS[q.get('view') ?? ''] ?? 'table', year };
}

/** Canonical results URL: one model → /inventory/{make}/{model}; 2–5 → /search?models=… */
export function resultsHref(q: Pick<SearchQuery, 'models' | 'zip' | 'radius'> & { view?: View }): string {
	const sp = new URLSearchParams();
	let path: string;
	if (q.models.length === 1) {
		path = `/inventory/${q.models[0]}`;
	} else {
		path = '/search';
		sp.set('models', q.models.join(','));
	}
	sp.set('zip', q.zip);
	sp.set('radius', String(q.radius));
	if (q.view && q.view !== 'table') sp.set('view', q.view);
	return `${path}?${sp.toString().replace(/%2F/g, '/').replace(/%2C/g, ',')}`;
}

/** Make slug as in model keys and VIN endpoints: `hyundai/ioniq-5` → `hyundai`. */
export const makeSlug = (v: Pick<Vehicle, 'modelKey'>) => v.modelKey.split('/')[0];

/** Vehicle-only share link (URL-008): the VIN, its make and any detail reference; no search, no filters. */
export function vehicleHref(v: Pick<Vehicle, 'vin' | 'modelKey' | 'detailRef'>): string {
	const sp = new URLSearchParams({ vin: v.vin, make: makeSlug(v) });
	if (v.detailRef) sp.set('ref', v.detailRef);
	return `/search?${sp}`;
}

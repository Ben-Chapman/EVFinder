// Results state for one search: per-model loads, client-side filters/sort (<50 ms), build groups,
// dealer aggregates and the URL encoding of filters (URL-005, legacy 3-letter keys).
import { getContext, setContext } from 'svelte';
import { BY_KEY } from './catalog';
import { loadInventory, SNAPSHOTS } from './inventory';
import type { SearchQuery } from './search-url';
import type { AvailabilityStatus, InventoryMeta, ModelLoad, SortDir, SortKey, Vehicle, View } from './types';

export interface Filters {
	years: number[];
	families: string[];
	interiors: string[];
	drivetrains: string[];
	availability: AvailabilityStatus[];
	trims: string[];
	dealers: string[];
	maxPrice: number | null;
	onLot: boolean;
	belowMsrp: boolean;
	includeUnspecifiedInterior: boolean;
}

export type FacetKey = 'years' | 'families' | 'interiors' | 'drivetrains' | 'availability' | 'trims' | 'dealers';

export const emptyFilters = (): Filters => ({
	years: [],
	families: [],
	interiors: [],
	drivetrains: [],
	availability: [],
	trims: [],
	dealers: [],
	maxPrice: null,
	onLot: false,
	belowMsrp: false,
	includeUnspecifiedInterior: false
});

export const STATUS_LABEL: Record<AvailabilityStatus, string> = {
	IN_STOCK: 'On lot',
	IN_TRANSIT: 'In transit',
	IN_PRODUCTION: 'In production',
	UNKNOWN: 'Unknown'
};
const STATUS_ORDER: Record<AvailabilityStatus, number> = { IN_STOCK: 0, IN_TRANSIT: 1, IN_PRODUCTION: 2, UNKNOWN: 3 };

export const FAMILY_ORDER = ['black', 'white', 'gray', 'silver', 'blue', 'red', 'green', 'brown', 'other'];
/** Representative paint chips for the exterior color-family facet. */
export const FAMILY_SWATCH: Record<string, { hex: string; label: string }> = {
	black: { hex: '#121417', label: 'Black' },
	white: { hex: '#eceeea', label: 'White' },
	gray: { hex: '#6b7076', label: 'Gray' },
	silver: { hex: '#b3b8bd', label: 'Silver' },
	blue: { hex: '#24508a', label: 'Blue' },
	red: { hex: '#9a1622', label: 'Red' },
	green: { hex: '#2f5a3c', label: 'Green' },
	brown: { hex: '#6a4b35', label: 'Brown' },
	other: { hex: '#c98a2c', label: 'Other' }
};

export const effectivePrice = (v: Vehicle) => v.pricing.advertised ?? v.msrp;
/** Advertised minus MSRP: negative = savings, positive = markup, null = not comparable. */
export const priceDelta = (v: Vehicle) =>
	v.pricing.advertised != null && v.msrp != null ? v.pricing.advertised - v.msrp : null;
export const dealerKey = (v: Vehicle) => `${v.make}:${v.dealer.code}`;
export const buildKey = (v: Vehicle) =>
	`${v.modelYear}|${v.modelKey}|${v.trim}|${v.drivetrain}|${v.exteriorColor}`;

export interface BuildGroup {
	key: string;
	lead: Vehicle;
	vehicles: Vehicle[];
	minPrice: number | null;
	onLot: number;
	nearest: number | null;
	totalsAllowed: boolean;
}

export interface DealerGroup {
	key: string;
	dealer: Vehicle['dealer'];
	make: string;
	distance: number | null;
	vehicles: Vehicle[];
	onLot: number;
	inTransit: number;
	inProduction: number;
	avgDiscount: number | null;
	models: string[];
	totalsAllowed: boolean;
}

type Cmp = (a: Vehicle, b: Vehicle) => number;
/** Nulls sort last in both directions. */
const nullsLast = (a: number | null, b: number | null, dir = 1) =>
	a == null && b == null ? 0 : a == null ? 1 : b == null ? -1 : (a - b) * dir;
const str = (a: string | null, b: string | null, dir: number) =>
	a == null && b == null ? 0 : a == null ? 1 : b == null ? -1 : a.localeCompare(b) * dir;
const byDistance: Cmp = (a, b) => nullsLast(a.distanceMiles, b.distanceMiles);
/** One sorter per SortKey and direction (RES-005); the rail menu and table headers both drive these. */
export const SORTERS: Record<SortKey, (dir: SortDir) => Cmp> = {
	distance: (d) => (a, b) => nullsLast(a.distanceMiles, b.distanceMiles, d) || nullsLast(effectivePrice(a), effectivePrice(b)),
	price: (d) => (a, b) => nullsLast(effectivePrice(a), effectivePrice(b), d) || byDistance(a, b),
	savings: (d) => (a, b) => nullsLast(priceDelta(a), priceDelta(b), d) || byDistance(a, b),
	stock: (d) => (a, b) =>
		(STATUS_ORDER[a.availability.status] - STATUS_ORDER[b.availability.status]) * d ||
		str(a.availability.date, b.availability.date, 1) ||
		byDistance(a, b),
	year: (d) => (a, b) => (b.modelYear - a.modelYear) * d || nullsLast(effectivePrice(a), effectivePrice(b)),
	vehicle: (d) => (a, b) => str(`${a.modelKey} ${a.modelYear} ${a.trim}`, `${b.modelKey} ${b.modelYear} ${b.trim}`, d),
	color: (d) => (a, b) => str(a.exteriorColor, b.exteriorColor, d),
	drive: (d) => (a, b) => str(a.drivetrain === 'UNKNOWN' ? null : a.drivetrain, b.drivetrain === 'UNKNOWN' ? null : b.drivetrain, d),
	dealer: (d) => (a, b) => str(a.dealer.name, b.dealer.name, d) || byDistance(a, b)
};

const FILTER_KEYS: Record<FacetKey, string> = {
	years: 'yr',
	families: 'ext',
	interiors: 'int',
	drivetrains: 'dri',
	availability: 'inv',
	trims: 'tri',
	dealers: 'dea'
};

export class ResultsState {
	query = $state<SearchQuery>({ models: [], zip: '', radius: 25, view: 'table', year: null });
	loads = $state<Record<string, ModelLoad>>({});
	filters = $state<Filters>(emptyFilters());
	sort = $state<SortKey>('distance');
	sortDir = $state<SortDir>(1);
	groupBuilds = $state(true);
	focusModel = $state<string | null>(null);
	dealerFocus = $state<string[] | null>(null);
	selected = $state<Vehicle | null>(null);
	/** Edit search sheet: closed, or open with focus on the sheet itself or on its radius field. */
	editSearch = $state<'sheet' | 'radius' | null>(null);
	#token = 0;

	/** Snapshot coverage for the current ZIP/radius. */
	get coverage(): 'exact' | 'subset' | 'superset' | 'none' {
		const snapshot = SNAPSHOTS.get(this.query.zip);
		if (snapshot == null) return 'none';
		if (this.query.radius === snapshot) return 'exact';
		return this.query.radius < snapshot ? 'subset' : 'superset';
	}

	metaFor = (key: string): InventoryMeta | null => {
		const l = this.loads[key];
		return l?.state === 'ready' ? l.response.meta : null;
	};

	loading = $derived(Object.values(this.loads).some((l) => l.state === 'loading'));

	/** Every vehicle from loaded models, clipped to the search radius. */
	all = $derived.by(() => {
		const out: Vehicle[] = [];
		for (const key of this.query.models) {
			const l = this.loads[key];
			if (l?.state !== 'ready') continue;
			for (const v of l.response.vehicles) {
				if (v.distanceMiles != null && v.distanceMiles > this.query.radius) continue;
				out.push(v);
			}
		}
		return out;
	});

	/** RES-007 state 1: every selected model answered and none has a vehicle within the radius. */
	noInventory = $derived(
		this.query.models.length > 0 && this.query.models.every((k) => this.loads[k]?.state === 'ready') && this.all.length === 0
	);

	#passes(v: Vehicle, f: Filters, skip: FacetKey | null, ignoreDealerFocus = false): boolean {
		if (this.focusModel && v.modelKey !== this.focusModel) return false;
		if (!ignoreDealerFocus && this.dealerFocus && !this.dealerFocus.includes(dealerKey(v))) return false;
		if (f.onLot && v.availability.status !== 'IN_STOCK') return false;
		if (f.belowMsrp && !((priceDelta(v) ?? 0) < 0)) return false;
		if (f.maxPrice != null) {
			const p = effectivePrice(v);
			if (p == null || p > f.maxPrice) return false;
		}
		if (skip !== 'years' && f.years.length && !f.years.includes(v.modelYear)) return false;
		if (skip !== 'families' && f.families.length && !f.families.includes(v.exteriorFamily ?? 'other')) return false;
		if (skip !== 'interiors' && f.interiors.length) {
			if (v.interiorColor == null) {
				if (!f.includeUnspecifiedInterior) return false;
			} else if (!f.interiors.includes(`${v.modelKey}|${v.interiorColor}`)) return false;
		}
		if (skip !== 'drivetrains' && f.drivetrains.length && !f.drivetrains.includes(v.drivetrain)) return false;
		if (skip !== 'availability' && f.availability.length && !f.availability.includes(v.availability.status)) return false;
		if (skip !== 'trims' && f.trims.length && !f.trims.includes(`${v.modelKey}|${v.trim}`)) return false;
		if (skip !== 'dealers' && f.dealers.length && !f.dealers.includes(dealerKey(v))) return false;
		return true;
	}

	filtered = $derived.by(() => this.all.filter((v) => this.#passes(v, this.filters, null)));

	sorted = $derived.by(() => {
		const cmp = SORTERS[this.sort](this.sortDir);
		return [...this.filtered].sort((a, b) => cmp(a, b) || byDistance(a, b) || a.vin.localeCompare(b.vin));
	});

	/** Option counts per facet, computed against every other active filter. */
	facetCounts = $derived.by(() => {
		const f = this.filters;
		const counts = {} as Record<FacetKey, Map<string, number>>;
		const keyOf: Record<FacetKey, (v: Vehicle) => string | null> = {
			years: (v) => String(v.modelYear),
			families: (v) => v.exteriorFamily ?? 'other',
			interiors: (v) => (v.interiorColor == null ? null : `${v.modelKey}|${v.interiorColor}`),
			drivetrains: (v) => v.drivetrain,
			availability: (v) => v.availability.status,
			trims: (v) => `${v.modelKey}|${v.trim}`,
			dealers: (v) => dealerKey(v)
		};
		for (const facet of Object.keys(keyOf) as FacetKey[]) {
			const m = new Map<string, number>();
			for (const v of this.all) {
				if (!this.#passes(v, f, facet)) continue;
				const k = keyOf[facet](v);
				if (k != null) m.set(k, (m.get(k) ?? 0) + 1);
			}
			counts[facet] = m;
		}
		return counts;
	});

	priceBounds = $derived.by(() => {
		let min = Infinity;
		let max = -Infinity;
		for (const v of this.all) {
			const p = effectivePrice(v);
			if (p == null) continue;
			if (p < min) min = p;
			if (p > max) max = p;
		}
		return Number.isFinite(min) ? { min: Math.floor(min / 500) * 500, max: Math.ceil(max / 500) * 500 } : null;
	});

	activeFilterCount = $derived.by(() => {
		const f = this.filters;
		return (
			f.years.length +
			f.families.length +
			f.interiors.length +
			f.drivetrains.length +
			f.availability.length +
			f.trims.length +
			f.dealers.length +
			(f.maxPrice != null ? 1 : 0)
		);
	});

	quickCount = $derived(Number(this.filters.onLot) + Number(this.filters.belowMsrp));

	/** Missing-field guard: an interior filter is active while a selected make omits interior color. */
	interiorGuard = $derived.by(() => {
		if (!this.filters.interiors.length) return null;
		const makes = this.query.models
			.map((k) => ({ k, meta: this.metaFor(k) }))
			.filter((x) => x.meta?.missingFields.includes('interiorColor'))
			.map((x) => BY_KEY[x.k].make);
		return makes.length ? makes : null;
	});

	groups = $derived.by(() => {
		const map = new Map<string, Vehicle[]>();
		for (const v of this.sorted) {
			const k = buildKey(v);
			const arr = map.get(k);
			if (arr) arr.push(v);
			else map.set(k, [v]);
		}
		const out: BuildGroup[] = [];
		for (const [key, vehicles] of map) {
			const prices = vehicles.map(effectivePrice).filter((p): p is number => p != null);
			const dists = vehicles.map((v) => v.distanceMiles).filter((d): d is number => d != null);
			out.push({
				key,
				lead: vehicles.find((v) => v.media.render) ?? vehicles[0],
				vehicles,
				minPrice: prices.length ? Math.min(...prices) : null,
				onLot: vehicles.filter((v) => v.availability.status === 'IN_STOCK').length,
				nearest: dists.length ? Math.min(...dists) : null,
				totalsAllowed: this.metaFor(vehicles[0].modelKey)?.totalsAllowed ?? true
			});
		}
		return out;
	});

	dealers = $derived.by(() => {
		const map = new Map<string, Vehicle[]>();
		for (const v of this.sorted) {
			const k = dealerKey(v);
			const arr = map.get(k);
			if (arr) arr.push(v);
			else map.set(k, [v]);
		}
		const out: DealerGroup[] = [];
		for (const [key, vehicles] of map) {
			const deltas = vehicles.map(priceDelta).filter((d): d is number => d != null);
			const first = vehicles[0];
			out.push({
				key,
				dealer: first.dealer,
				make: first.make,
				distance: Math.min(...vehicles.map((v) => v.distanceMiles ?? Infinity)),
				vehicles,
				onLot: vehicles.filter((v) => v.availability.status === 'IN_STOCK').length,
				inTransit: vehicles.filter((v) => v.availability.status === 'IN_TRANSIT').length,
				inProduction: vehicles.filter((v) => v.availability.status === 'IN_PRODUCTION').length,
				avgDiscount: deltas.length ? deltas.reduce((s, d) => s + d, 0) / deltas.length : null,
				models: [...new Set(vehicles.map((v) => v.modelKey))],
				totalsAllowed: this.metaFor(first.modelKey)?.totalsAllowed ?? true
			});
		}
		return out;
	});

	/** All dealers (ignoring dealerFocus) for the map, so pins stay put while one is focused. */
	mapDealers = $derived.by(() => {
		const map = new Map<string, { key: string; dealer: Vehicle['dealer']; make: string; vehicles: Vehicle[] }>();
		for (const v of this.all) {
			if (!this.#passes(v, this.filters, null, true)) continue;
			const k = dealerKey(v);
			const e = map.get(k);
			if (e) e.vehicles.push(v);
			else map.set(k, { key: k, dealer: v.dealer, make: v.make, vehicles: [v] });
		}
		return [...map.values()];
	});

	countFor = (key: string) => this.all.filter((v) => v.modelKey === key).length;

	// ---------- lifecycle ----------
	async load(query: SearchQuery) {
		const sameSearch =
			query.models.join() === this.query.models.join() && query.zip === this.query.zip && query.radius === this.query.radius;
		this.query = query;
		if (sameSearch) return;
		// Only a new search invalidates in-flight loads; URL rewrites of the same search must not.
		const token = ++this.#token;
		// New search: filters reset (FLT-006), except a legacy /inventory/{year} path preselects its year.
		this.filters = { ...emptyFilters(), years: query.year ? [query.year] : [] };
		this.focusModel = null;
		this.dealerFocus = null;
		const snapshot = SNAPSHOTS.get(query.zip);
		const loads: Record<string, ModelLoad> = {};
		for (const key of query.models)
			loads[key] = !BY_KEY[key]?.fixture
				? { state: 'unavailable', reason: 'no-fixture' }
				: snapshot == null
					? { state: 'unavailable', reason: 'no-snapshot' }
					: { state: 'loading' };
		this.loads = loads;
		if (snapshot == null) return;
		await Promise.all(
			query.models
				.filter((k) => BY_KEY[k]?.fixture)
				.map(async (key) => {
					const response = await loadInventory(key, query.zip, snapshot);
					if (token !== this.#token) return;
					this.loads[key] = { state: 'ready', response };
				})
		);
	}

	toggle<K extends FacetKey>(facet: K, value: Filters[K][number]) {
		const list = this.filters[facet] as unknown[];
		const next = list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
		(this.filters[facet] as unknown[]) = next;
	}

	/** Every "Clear filters" / "Clear all": facets, quick toggles, dealer focus and the "Only" model. */
	clearFilters() {
		this.filters = emptyFilters();
		this.dealerFocus = null;
		this.focusModel = null;
	}

	// ---------- URL (URL-005) ----------
	readFilters(sp: URLSearchParams) {
		const f = emptyFilters();
		f.years = sp.getAll(FILTER_KEYS.years).map(Number).filter(Boolean);
		if (!f.years.length && this.query.year) f.years = [this.query.year];
		f.families = sp.getAll(FILTER_KEYS.families);
		f.interiors = sp.getAll(FILTER_KEYS.interiors);
		f.drivetrains = sp.getAll(FILTER_KEYS.drivetrains);
		f.availability = sp.getAll(FILTER_KEYS.availability) as AvailabilityStatus[];
		f.trims = sp.getAll(FILTER_KEYS.trims);
		f.dealers = sp.getAll(FILTER_KEYS.dealers);
		const pri = Number(sp.get('pri'));
		f.maxPrice = pri > 0 ? pri : null;
		f.onLot = sp.get('lot') === '1';
		// Legacy `awd=1` quick toggle now means the AWD drivetrain facet.
		if (sp.get('awd') === '1' && !f.drivetrains.includes('AWD')) f.drivetrains.push('AWD');
		f.belowMsrp = sp.get('blw') === '1';
		f.includeUnspecifiedInterior = sp.get('intu') === '1';
		this.filters = f;
		// `sort=price` ascending, `sort=-price` descending.
		const sort = sp.get('sort');
		const key = sort?.replace(/^-/, '') as SortKey | undefined;
		if (key && key in SORTERS) {
			this.sort = key;
			this.sortDir = sort!.startsWith('-') ? -1 : 1;
		}
		this.groupBuilds = sp.get('grp') !== '0';
		// `only=kia/ev6`: the model strip's "Only" isolation, when that model is part of the search.
		const only = sp.get('only');
		this.focusModel = only && this.query.models.includes(only) ? only : null;
	}

	writeFilters(sp: URLSearchParams) {
		for (const key of [...Object.values(FILTER_KEYS), 'pri', 'lot', 'awd', 'blw', 'intu', 'sort', 'grp', 'only']) sp.delete(key);
		const f = this.filters;
		for (const facet of Object.keys(FILTER_KEYS) as FacetKey[]) {
			for (const v of f[facet]) sp.append(FILTER_KEYS[facet], String(v));
		}
		if (f.maxPrice != null) sp.set('pri', String(f.maxPrice));
		if (f.onLot) sp.set('lot', '1');
		if (f.belowMsrp) sp.set('blw', '1');
		if (f.includeUnspecifiedInterior) sp.set('intu', '1');
		// `sort=price` ascending, `sort=-price` descending; the default (nearest first) stays implicit.
		if (this.sort !== 'distance' || this.sortDir !== 1) sp.set('sort', `${this.sortDir === -1 ? '-' : ''}${this.sort}`);
		if (!this.groupBuilds) sp.set('grp', '0');
		if (this.focusModel) sp.set('only', this.focusModel);
	}

	setView(view: View) {
		this.query.view = view;
	}

	/** Sort by `key`; picking the active key again reverses it. `dir` sets the direction outright. */
	setSort(key: SortKey, dir?: SortDir) {
		this.sortDir = dir ?? (this.sort === key ? (this.sortDir === 1 ? -1 : 1) : 1);
		this.sort = key;
	}
}

const KEY = Symbol('results');
export const provideResults = (s: ResultsState) => setContext(KEY, s);
export const useResults = () => getContext<ResultsState>(KEY);

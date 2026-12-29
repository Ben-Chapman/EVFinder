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

// Results state for one search.
import { getContext, setContext } from 'svelte';
import { ApiError, fetchInventory, isAbortError, reportClientError } from '../api/client.ts';
import { isDirect, isLocalVehicle, isPinnableDealer, isVisitableDealer } from '../api/mappers.ts';
import type {
	ApiErrorInfo,
	AvailabilityStatus,
	CatalogLookup,
	CatalogNotice,
	InventoryMeta,
	ModelLoad,
	SortDir,
	SortKey,
	UiDealer,
	UiInventoryResponse,
	UiVehicle,
	View
} from '../api/types.ts';
import {
	DEFAULT_RADIUS,
	buildResultsUrl,
	decodeFilterParams,
	emptyFilters,
	type FacetKey,
	type Filters,
	type SearchQuery
} from '../url/codec.ts';
import { catalog as defaultCatalog } from './catalog.svelte.ts';

export type { FacetKey, Filters };
export { emptyFilters };

export const STATUS_LABEL: Record<AvailabilityStatus, string> = {
	IN_STOCK: 'On lot',
	IN_TRANSIT: 'In transit',
	IN_PRODUCTION: 'In production',
	UNKNOWN: 'Unknown'
};

const STATUS_ORDER: Record<AvailabilityStatus, number> = {
	IN_STOCK: 0,
	IN_TRANSIT: 1,
	IN_PRODUCTION: 2,
	UNKNOWN: 3
};

export const FAMILY_ORDER = [
	'black',
	'white',
	'gray',
	'silver',
	'blue',
	'red',
	'green',
	'brown',
	'other'
] as const;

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

export const effectivePrice = (v: UiVehicle): number | null => v.pricing.advertised ?? v.msrp;

/** Advertised minus MSRP: negative = savings, positive = markup, null = not comparable. */
export const priceDelta = (v: UiVehicle): number | null =>
	v.pricing.advertised != null && v.msrp != null ? v.pricing.advertised - v.msrp : null;

/** The vehicle's own site key (franchised dealer, Studio, or Delivery Center). */
export const dealerKey = (v: UiVehicle): string => v.dealerCode ?? `${v.makeSlug}:${v.dealer.code}`;

/** Per-make bucket for direct vehicles that are not at a pinnable in-radius site. */
export const directBucketKey = (v: Pick<UiVehicle, 'makeSlug'>): string => `${v.makeSlug}:direct`;

/**
 * Map/list/facet group: the vehicle's own site, except direct vehicles that are delivered
 * (HUB, beyond-radius Studio/DC, or no site at all), which share one unpinned bucket per make.
 */
export const groupKey = (v: UiVehicle, radius: number): string =>
	isLocalVehicle(v, radius) ? dealerKey(v) : directBucketKey(v);

/** Placeholder site shown for a make's delivery bucket. */
const directBucketDealer = (v: Pick<UiVehicle, 'make' | 'makeSlug'>): UiDealer => ({
	code: 'direct',
	name: `${v.make} Direct`,
	address: null,
	city: null,
	state: null,
	zip: null,
	phone: null,
	websiteUrl: null,
	geo: null,
	kind: null,
	isSynthetic: true
});

export const buildKey = (v: UiVehicle): string =>
	`${v.modelYear}|${v.modelKey}|${v.trim ?? ''}|${v.drivetrain}|${v.exteriorColor ?? ''}`;

export interface BuildGroup {
	key: string;
	lead: UiVehicle;
	vehicles: UiVehicle[];
	minPrice: number | null;
	onLot: number;
	nearest: number | null;
	totalsAllowed: boolean;
}

export interface DealerGroup {
	key: string;
	dealer: UiVehicle['dealer'];
	make: string;
	/** Sold by the manufacturer (a pinned Studio/DC or the unpinned delivery bucket). */
	isDirect: boolean;
	/** Drawn as a map pin. */
	pinnable: boolean;
	/** A customer-visitable site with an address or location to show. */
	hasLocation: boolean;
	/** Nearest vehicle distance; null for the delivery bucket. */
	distance: number | null;
	vehicles: UiVehicle[];
	onLot: number;
	inTransit: number;
	inProduction: number;
	avgDiscount: number | null;
	models: string[];
	totalsAllowed: boolean;
}

type Cmp = (a: UiVehicle, b: UiVehicle) => number;

/** Nulls sort last in both directions. */
const nullsLast = (a: number | null, b: number | null, dir = 1): number =>
	a == null && b == null ? 0 : a == null ? 1 : b == null ? -1 : (a - b) * dir;

const str = (a: string | null, b: string | null, dir: number): number =>
	a == null && b == null ? 0 : a == null ? 1 : b == null ? -1 : a.localeCompare(b) * dir;

const byDistance: Cmp = (a, b) => nullsLast(a.distanceMiles, b.distanceMiles);

/** One sorter per SortKey and direction. */
export const SORTERS: Record<SortKey, (dir: SortDir) => Cmp> = {
	distance: (d) => (a, b) =>
		nullsLast(a.distanceMiles, b.distanceMiles, d) ||
		nullsLast(effectivePrice(a), effectivePrice(b)),
	price: (d) => (a, b) => nullsLast(effectivePrice(a), effectivePrice(b), d) || byDistance(a, b),
	savings: (d) => (a, b) => nullsLast(priceDelta(a), priceDelta(b), d) || byDistance(a, b),
	stock: (d) => (a, b) =>
		(STATUS_ORDER[a.availability.status] - STATUS_ORDER[b.availability.status]) * d ||
		str(a.availability.date, b.availability.date, 1) ||
		byDistance(a, b),
	year: (d) => (a, b) =>
		(b.modelYear - a.modelYear) * d || nullsLast(effectivePrice(a), effectivePrice(b)),
	vehicle: (d) => (a, b) =>
		str(
			`${a.modelKey} ${a.modelYear} ${a.trim ?? ''}`,
			`${b.modelKey} ${b.modelYear} ${b.trim ?? ''}`,
			d
		),
	color: (d) => (a, b) => str(a.exteriorColor, b.exteriorColor, d),
	drive: (d) => (a, b) =>
		str(
			a.drivetrain === 'UNKNOWN' ? null : a.drivetrain,
			b.drivetrain === 'UNKNOWN' ? null : b.drivetrain,
			d
		),
	dealer: (d) => (a, b) => str(a.dealer.name, b.dealer.name, d) || byDistance(a, b)
};

export type InventoryFetcher = (
	makeSlug: string,
	modelSlug: string,
	zip: string,
	radius: number,
	opts?: { signal?: AbortSignal }
) => Promise<UiInventoryResponse>;

export interface ResultsStateOptions {
	catalog?: Pick<CatalogLookup, 'get' | 'has'>;
	fetchInventory?: InventoryFetcher;
	reportError?: (message: string) => void;
}

export class ResultsState {
	query = $state<SearchQuery>({
		models: [],
		zip: '',
		radius: DEFAULT_RADIUS,
		view: 'table',
		year: null
	});
	loads = $state<Record<string, ModelLoad>>({});
	filters = $state<Filters>(emptyFilters());
	sort = $state<SortKey>('distance');
	sortDir = $state<SortDir>(1);
	groupBuilds = $state(true);
	focusModel = $state<string | null>(null);
	dealerFocus = $state<string[] | null>(null);
	selected = $state.raw<UiVehicle | null>(null);
	editSearch = $state<'sheet' | 'radius' | null>(null);
	prunedYearNotice = $state<number | null>(null);

	#token = 0;
	#controller: AbortController | null = null;
	#catalog: Pick<CatalogLookup, 'get' | 'has'>;
	#fetcher: InventoryFetcher;
	#reportError: (message: string) => void;

	constructor(opts: ResultsStateOptions = {}) {
		this.#catalog = opts.catalog ?? defaultCatalog;
		this.#fetcher = opts.fetchInventory ?? ((m, mod, z, r, o) => fetchInventory(m, mod, z, r, o));
		this.#reportError = opts.reportError ?? ((msg) => void reportClientError(msg));
	}

	metaFor = (key: string): InventoryMeta | null => {
		const l = this.loads[key];
		return l?.state === 'ready' ? l.response.meta : null;
	};

	loading = $derived(Object.values(this.loads).some((l) => l.state === 'loading'));

	settled = $derived(
		this.query.models.length > 0 &&
			this.query.models.every((k) => {
				const l = this.loads[k];
				return l != null && l.state !== 'loading';
			})
	);

	/**
	 * Every vehicle from loaded models, clipped to the requested search radius. A response with
	 * `radiusApplied === false` (regional direct delivery) is never clipped.
	 */
	all = $derived.by(() => {
		const out: UiVehicle[] = [];
		for (const key of this.query.models) {
			const l = this.loads[key];
			if (l?.state !== 'ready') continue;
			const clip = l.response.meta.radiusApplied !== false;
			for (const v of l.response.vehicles) {
				if (clip && v.distanceMiles != null && v.distanceMiles > this.query.radius) continue;
				out.push(v);
			}
		}
		return out;
	});

	/** At least one ready response honoured the search radius (omitted `radiusApplied` counts as yes). */
	anyRadiusApplied = $derived(
		this.query.models.some((k) => {
			const l = this.loads[k];
			return l?.state === 'ready' && l.response.meta.radiusApplied !== false;
		})
	);

	/** Every selected model is disabled via catalog switch. */
	allDisabled = $derived(
		this.query.models.length > 0 &&
			this.query.models.every((k) => this.loads[k]?.state === 'disabled')
	);

	/** Every selected model failed to fetch. */
	allFailed = $derived(
		this.query.models.length > 0 && this.query.models.every((k) => this.loads[k]?.state === 'error')
	);

	/** Mixed disabled + failed outcome where zero models succeeded (never renders filter EmptyState). */
	allNonReadyFailed = $derived(
		this.settled &&
			this.all.length === 0 &&
			!this.allDisabled &&
			!this.allFailed &&
			this.query.models.some((k) => this.loads[k]?.state === 'error') &&
			!this.query.models.some((k) => this.loads[k]?.state === 'ready')
	);

	/** Settled with zero vehicles and at least one model answered ready. */
	noInventory = $derived(
		this.settled &&
			this.all.length === 0 &&
			this.query.models.some((k) => this.loads[k]?.state === 'ready')
	);

	/** Multi-make partial failure: models that failed while the overall search is not all-failed. */
	partialFailedModels = $derived.by(() => {
		if (this.allFailed || this.allNonReadyFailed)
			return [] as { key: string; error: ApiErrorInfo }[];
		const out: { key: string; error: ApiErrorInfo }[] = [];
		for (const key of this.query.models) {
			const load = this.loads[key];
			if (load?.state === 'error') out.push({ key, error: load.error });
		}
		return out;
	});

	/** On lot quick chip reflects Availability containing IN_STOCK. */
	get onLot(): boolean {
		return this.filters.availability.includes('IN_STOCK');
	}

	toggleOnLot(): void {
		this.toggle('availability', 'IN_STOCK');
	}

	#passes(v: UiVehicle, f: Filters, skip: FacetKey | null, ignoreDealerFocus = false): boolean {
		if (this.focusModel && v.modelKey !== this.focusModel) return false;
		if (
			!ignoreDealerFocus &&
			this.dealerFocus &&
			!this.dealerFocus.includes(groupKey(v, this.query.radius))
		) {
			return false;
		}
		if (f.belowMsrp && !((priceDelta(v) ?? 0) < 0)) return false;
		if (f.minPrice != null || f.maxPrice != null) {
			const p = effectivePrice(v);
			if (p == null) return false;
			if (f.minPrice != null && p < f.minPrice) return false;
			if (f.maxPrice != null && p > f.maxPrice) return false;
		}
		if (skip !== 'years' && f.years.length && !f.years.includes(v.modelYear)) return false;
		if (skip !== 'families' && (f.families.length || f.exteriorColors.length)) {
			const familyHit = f.families.includes(v.exteriorFamily ?? 'other');
			const exactHit =
				v.exteriorColor != null &&
				f.exteriorColors.some((c) => c.toLowerCase() === v.exteriorColor!.toLowerCase());
			if (!familyHit && !exactHit) return false;
		}
		if (skip !== 'interiors' && f.interiors.length) {
			if (v.interiorColor == null) {
				if (!f.includeUnspecifiedInterior) return false;
			} else if (
				!f.interiors.includes(`${v.modelKey}|${v.interiorColor}`) &&
				!f.interiors.includes(v.interiorColor)
			) {
				return false;
			}
		}
		if (skip !== 'drivetrains' && f.drivetrains.length && !f.drivetrains.includes(v.drivetrain)) {
			return false;
		}
		if (
			skip !== 'availability' &&
			f.availability.length &&
			!f.availability.includes(v.availability.status)
		) {
			return false;
		}
		if (skip !== 'trims' && f.trims.length) {
			const trim = v.trim ?? '';
			if (!f.trims.includes(`${v.modelKey}|${trim}`) && !f.trims.includes(trim)) return false;
		}
		if (skip !== 'dealers' && f.dealers.length) {
			const dk = groupKey(v, this.query.radius);
			if (!f.dealers.includes(dk) && !f.dealers.includes(v.dealer.name)) return false;
		}
		return true;
	}

	filtered = $derived.by(() => this.all.filter((v) => this.#passes(v, this.filters, null)));

	sorted = $derived.by(() => {
		const cmp = SORTERS[this.sort](this.sortDir);
		return [...this.filtered].sort(
			(a, b) => cmp(a, b) || byDistance(a, b) || a.id.localeCompare(b.id)
		);
	});

	/** Option counts per facet, computed against every other active filter. */
	facetCounts = $derived.by(() => {
		const f = this.filters;
		const counts = {} as Record<FacetKey, Map<string, number>>;
		const keyOf: Record<FacetKey, (v: UiVehicle) => string | null> = {
			years: (v) => String(v.modelYear),
			families: (v) => v.exteriorFamily ?? 'other',
			interiors: (v) => (v.interiorColor == null ? null : `${v.modelKey}|${v.interiorColor}`),
			drivetrains: (v) => v.drivetrain,
			availability: (v) => v.availability.status,
			trims: (v) => (v.trim == null ? null : `${v.modelKey}|${v.trim}`),
			dealers: (v) => groupKey(v, this.query.radius)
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
		return Number.isFinite(min)
			? { min: Math.floor(min / 500) * 500, max: Math.ceil(max / 500) * 500 }
			: null;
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
			(f.minPrice != null || f.maxPrice != null ? 1 : 0)
		);
	});

	quickCount = $derived(Number(this.onLot) + Number(this.filters.belowMsrp));

	/** Missing-field guard: interior filter active while a selected make omits interiorColor. */
	interiorGuard = $derived.by(() => {
		if (!this.filters.interiors.length) return null;
		const makes = this.query.models
			.map((k) => ({ k, meta: this.metaFor(k) }))
			.filter((x) => x.meta?.unreportedFields.includes('interiorColor'))
			.map((x) => this.#catalog.get(x.k)?.make ?? x.k.split('/')[0]);
		return makes.length ? [...new Set(makes)] : null;
	});

	groups = $derived.by(() => {
		const map = new Map<string, UiVehicle[]>();
		for (const v of this.sorted) {
			const k = buildKey(v);
			const arr = map.get(k);
			if (arr) arr.push(v);
			else map.set(k, [v]);
		}
		const out: BuildGroup[] = [];
		for (const [key, vehicles] of map) {
			const prices = vehicles.map(effectivePrice).filter((p): p is number => p != null);
			const dists = vehicles
				.filter((v) => isLocalVehicle(v, this.query.radius))
				.map((v) => v.distanceMiles)
				.filter((d): d is number => d != null);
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

	/** Display site for a group: the delivery bucket gets a synthetic dealer, everything else its own. */
	#site(key: string, first: UiVehicle) {
		const delivered = isDirect(first) && key === directBucketKey(first);
		const dealer = delivered ? directBucketDealer(first) : first.dealer;
		return {
			delivered,
			dealer,
			pinnable: !delivered && isPinnableDealer(dealer),
			hasLocation: !delivered && isVisitableDealer(dealer)
		};
	}

	dealers = $derived.by(() => {
		const map = new Map<string, UiVehicle[]>();
		for (const v of this.sorted) {
			const k = groupKey(v, this.query.radius);
			const arr = map.get(k);
			if (arr) arr.push(v);
			else map.set(k, [v]);
		}
		const out: DealerGroup[] = [];
		for (const [key, vehicles] of map) {
			const deltas = vehicles.map(priceDelta).filter((d): d is number => d != null);
			const first = vehicles[0];
			const site = this.#site(key, first);
			const dists = site.delivered
				? []
				: vehicles.map((v) => v.distanceMiles).filter((d): d is number => d != null);
			out.push({
				key,
				dealer: site.dealer,
				make: first.make,
				isDirect: isDirect(first),
				pinnable: site.pinnable,
				hasLocation: site.hasLocation,
				distance: dists.length ? Math.min(...dists) : null,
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

	/** All dealers (ignoring dealerFocus) for the map so pins remain visible while one is focused. */
	mapDealers = $derived.by(() => {
		const map = new Map<
			string,
			{
				key: string;
				dealer: UiVehicle['dealer'];
				make: string;
				isDirect: boolean;
				pinnable: boolean;
				hasLocation: boolean;
				distance: number | null;
				vehicles: UiVehicle[];
			}
		>();
		for (const v of this.all) {
			if (!this.#passes(v, this.filters, null, true)) continue;
			const k = groupKey(v, this.query.radius);
			const e = map.get(k);
			if (e) e.vehicles.push(v);
			else {
				const site = this.#site(k, v);
				map.set(k, {
					key: k,
					dealer: site.dealer,
					make: v.make,
					isDirect: isDirect(v),
					pinnable: site.pinnable,
					hasLocation: site.hasLocation,
					distance: null,
					vehicles: [v]
				});
			}
		}
		for (const e of map.values()) {
			if (e.isDirect && !e.pinnable) continue; // delivery bucket: no single distance
			const dists = e.vehicles.map((v) => v.distanceMiles).filter((d): d is number => d != null);
			e.distance = dists.length ? Math.min(...dists) : null;
		}
		return [...map.values()];
	});

	countFor = (key: string): number => this.all.filter((v) => v.modelKey === key).length;

	// ---------- Lifecycle ----------

	async #fetchOne(key: string, token: number, signal: AbortSignal): Promise<void> {
		const [makeSlug, modelSlug] = key.split('/');
		try {
			const response = await this.#fetcher(makeSlug, modelSlug, this.query.zip, this.query.radius, {
				signal
			});
			if (token !== this.#token || signal.aborted) return;
			this.loads = { ...this.loads, [key]: { state: 'ready', response } };
		} catch (err) {
			if (token !== this.#token || signal.aborted || isAbortError(err)) return;
			if (
				err instanceof ApiError &&
				(err.code === 'MAKE_DISABLED' || err.code === 'MODEL_DISABLED')
			) {
				const entry = this.#catalog.get(key);
				const notice: CatalogNotice = entry?.notice ?? {
					title: 'Inventory Not Available',
					body: err.message
				};
				this.loads = { ...this.loads, [key]: { state: 'disabled', notice } };
				return;
			}
			const info =
				err instanceof ApiError
					? {
							status: err.status,
							code: err.code,
							message: err.message,
							detail: err.detail,
							requestId: err.requestId,
							retryable: err.retryable
						}
					: {
							status: 0,
							code: 'UNEXPECTED_ERROR',
							message: 'An unexpected error occurred while loading inventory.',
							retryable: true
						};
			this.loads = { ...this.loads, [key]: { state: 'error', error: info } };
			this.#reportError(
				`Inventory error (${key}, zip3=${this.query.zip.slice(0, 3)}, r=${this.query.radius}): ${info.code} ${info.message}`
			);
		}
	}

	#pruneIfComplete(): void {
		// Prune absent URL-restored filter values only once every model settles with zero errors.
		if (
			!this.query.models.length ||
			!this.query.models.every((k) => {
				const l = this.loads[k];
				return l?.state === 'ready' || l?.state === 'disabled';
			})
		) {
			return;
		}
		if (this.all.length === 0) return;

		const availableYears = new Set<number>();
		const availableFamilies = new Set<string>();
		const availableInteriors = new Set<string>();
		const availableInteriorNames = new Set<string>();
		const availableDrives = new Set<string>();
		const availableAvail = new Set<AvailabilityStatus>();
		const availableTrims = new Set<string>();
		const availableTrimNames = new Set<string>();
		const availableDealers = new Set<string>();
		const availableDealerNames = new Set<string>();
		const colorNameToFamily = new Map<string, string>();

		for (const v of this.all) {
			availableYears.add(v.modelYear);
			const fam = v.exteriorFamily ?? 'other';
			availableFamilies.add(fam);
			if (v.exteriorColor) colorNameToFamily.set(v.exteriorColor.toLowerCase(), fam);
			if (v.interiorColor) {
				availableInteriors.add(`${v.modelKey}|${v.interiorColor}`);
				availableInteriorNames.add(v.interiorColor);
			}
			availableDrives.add(v.drivetrain);
			availableAvail.add(v.availability.status);
			if (v.trim != null) {
				availableTrims.add(`${v.modelKey}|${v.trim}`);
				availableTrimNames.add(v.trim);
			}
			availableDealers.add(dealerKey(v));
			availableDealerNames.add(v.dealer.name);
		}

		const f = this.filters;
		const years = f.years.filter((y) => availableYears.has(y));
		if (
			years.length === 0 &&
			f.years.length > 0 &&
			this.query.year != null &&
			f.years.includes(this.query.year)
		) {
			this.prunedYearNotice = this.query.year;
		}

		// Promote legacy exact `ext` color names to their matching color family so URLs normalize cleanly.
		const familySet = new Set(f.families.filter((fam) => availableFamilies.has(fam)));
		for (const exact of f.exteriorColors) {
			const mapped = colorNameToFamily.get(exact.toLowerCase());
			if (mapped) familySet.add(mapped);
		}

		const next: Filters = {
			...f,
			years,
			families: [...familySet],
			exteriorColors: [],
			interiors: f.interiors.filter(
				(x) => availableInteriors.has(x) || availableInteriorNames.has(x)
			),
			drivetrains: f.drivetrains.filter((d) => availableDrives.has(d)),
			availability: f.availability.filter((a) => availableAvail.has(a)),
			trims: f.trims.filter((t) => availableTrims.has(t) || availableTrimNames.has(t)),
			dealers: f.dealers.filter((d) => availableDealers.has(d) || availableDealerNames.has(d))
		};
		this.filters = next;
	}

	async load(query: SearchQuery): Promise<void> {
		const sameSearch =
			query.models.join() === this.query.models.join() &&
			query.zip === this.query.zip &&
			query.radius === this.query.radius;
		this.query = query;
		if (sameSearch) return;

		this.#controller?.abort();
		const controller = new AbortController();
		this.#controller = controller;
		const token = ++this.#token;

		// New search resets filters, except legacy /inventory/{year} preselects that year.
		this.filters = { ...emptyFilters(), years: query.year ? [query.year] : [] };
		this.focusModel = null;
		this.dealerFocus = null;
		this.prunedYearNotice = null;

		const loads: Record<string, ModelLoad> = {};
		const toFetch: string[] = [];

		for (const key of query.models) {
			const entry = this.#catalog.get(key);
			if (entry && !entry.enabled) {
				// Disabled makes/models make zero inventory requests.
				loads[key] = { state: 'disabled', notice: entry.notice };
			} else {
				loads[key] = { state: 'loading' };
				toFetch.push(key);
			}
		}
		this.loads = loads;

		if (toFetch.length === 0) return;
		await Promise.all(toFetch.map((key) => this.#fetchOne(key, token, controller.signal)));
		if (token === this.#token) this.#pruneIfComplete();
	}

	/** Retry a single failed model without disturbing other models. */
	async retry(key: string): Promise<void> {
		if (!this.query.models.includes(key)) return;
		const token = this.#token;
		const signal = this.#controller?.signal ?? new AbortController().signal;
		this.loads = { ...this.loads, [key]: { state: 'loading' } };
		await this.#fetchOne(key, token, signal);
		if (token === this.#token) this.#pruneIfComplete();
	}

	/** Retry all failed models in parallel. */
	async retryAll(): Promise<void> {
		const failed = this.query.models.filter((k) => this.loads[k]?.state === 'error');
		if (!failed.length) return;
		const token = this.#token;
		const signal = this.#controller?.signal ?? new AbortController().signal;
		const nextLoads = { ...this.loads };
		for (const key of failed) nextLoads[key] = { state: 'loading' };
		this.loads = nextLoads;
		await Promise.all(failed.map((key) => this.#fetchOne(key, token, signal)));
		if (token === this.#token) this.#pruneIfComplete();
	}

	abort(): void {
		this.#controller?.abort();
	}

	toggle<K extends FacetKey>(facet: K, value: Filters[K][number]): void {
		const list = this.filters[facet] as unknown[];
		const next = list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
		this.filters = { ...this.filters, [facet]: next };
	}

	/** Shared clear-all action (facets, quick toggles, price, unspec, dealer focus, Only). */
	clearFilters(): void {
		this.filters = emptyFilters();
		this.dealerFocus = null;
		this.focusModel = null;
		this.prunedYearNotice = null;
	}

	// ---------- URL sync ----------

	readFilters(input: URLSearchParams | string): void {
		const decoded = decodeFilterParams(input, this.query.models, this.query.year);
		this.filters = decoded.filters;
		this.sort = decoded.sort;
		this.sortDir = decoded.sortDir;
		this.groupBuilds = decoded.groupBuilds;
		this.focusModel = decoded.focusModel;
	}

	buildUrl(
		extras: { vin?: string | null; pins?: readonly string[] | null; compare?: boolean } = {}
	): string {
		return buildResultsUrl({
			models: this.query.models,
			zip: this.query.zip,
			radius: this.query.radius,
			view: this.query.view,
			filters: this.filters,
			sort: this.sort,
			sortDir: this.sortDir,
			groupBuilds: this.groupBuilds,
			focusModel: this.focusModel,
			vin: extras.vin,
			pins: extras.pins,
			compare: extras.compare
		});
	}

	setView(view: View): void {
		this.query = { ...this.query, view };
	}

	/** Sort by `key`; picking the active key again flips direction. */
	setSort(key: SortKey, dir?: SortDir): void {
		this.sortDir = dir ?? (this.sort === key ? (this.sortDir === 1 ? -1 : 1) : 1);
		this.sort = key;
	}
}

const KEY = Symbol('results');
export const provideResults = (s: ResultsState): ResultsState => setContext(KEY, s);
export const useResults = (): ResultsState => getContext<ResultsState>(KEY);

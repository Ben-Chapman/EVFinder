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

// App-wide client UI state: theme, viewport class, view preference, toasts, and Comparator.
// localStorage holds only evf.theme, evf.view, evf.group, evf.pins.v1 — NEVER ZIP or inventory data.
import { MediaQuery } from 'svelte/reactivity';
import type { UiVehicle, View } from '../api/types.ts';
import { SHORTLIST_MAX } from '../url/codec.ts';
import { normalizeListingId } from '../vin/wmi.ts';

export { SHORTLIST_MAX };
export type Theme = 'light' | 'dark';

const IS_BROWSER = typeof window !== 'undefined' && typeof document !== 'undefined';

const THEME_KEY = 'evf.theme';
const LEGACY_THEME_KEY = 'evf-theme-override';
const VIEW_KEY = 'evf.view';
const GROUP_KEY = 'evf.group';
const PINS_KEY = 'evf.pins.v1';
const FACETS_COLLAPSED_KEY = 'evf.facets.collapsed.v1';
const FILTERS_OPEN_KEY = 'evf.filters.open.v1';
const MAP_DEALERS_OPEN_KEY = 'evf.map.dealers.open.v1';
const SESSION_VEHICLES_KEY = 'evf.comparator.vehicles';
const SESSION_HIDDEN_KEY = 'evf.comparator.hidden';

const THEME_COLOR: Record<Theme, string> = { light: '#f4f6f8', dark: '#3d3d3d' };

export interface PersistedPin {
	vin: string;
	makeSlug: string;
	modelSlug: string;
	savedAt: string;
}

export function readStoredView(): View {
	if (!IS_BROWSER) return 'table';
	try {
		const raw = localStorage.getItem(VIEW_KEY);
		if (raw === 'table' || raw === 'builds' || raw === 'map' || raw === 'dealers') return raw;
	} catch {}
	return 'table';
}

export function writeStoredView(view: View): void {
	if (!IS_BROWSER) return;
	try {
		localStorage.setItem(VIEW_KEY, view);
	} catch {}
}

export function readStoredGroup(): boolean {
	if (!IS_BROWSER) return true;
	try {
		return localStorage.getItem(GROUP_KEY) !== '0';
	} catch {
		return true;
	}
}

export function writeStoredGroup(group: boolean): void {
	if (!IS_BROWSER) return;
	try {
		localStorage.setItem(GROUP_KEY, group ? '1' : '0');
	} catch {}
}

class ThemeState {
	current = $state<Theme>('light');
	#system: MediaQueryList | undefined;

	constructor() {
		if (!IS_BROWSER) return;
		this.current = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
		this.#system = window.matchMedia?.('(prefers-color-scheme: dark)');
		this.#system?.addEventListener('change', (e) => {
			this.#store(null);
			this.#apply(e.matches ? 'dark' : 'light');
		});
	}

	toggle() {
		const next: Theme = this.current === 'dark' ? 'light' : 'dark';
		this.#store(next === (this.#system?.matches ? 'dark' : 'light') ? null : next);
		this.#apply(next);
	}

	#store(value: Theme | null) {
		try {
			localStorage.removeItem(LEGACY_THEME_KEY);
			if (value) localStorage.setItem(THEME_KEY, value);
			else localStorage.removeItem(THEME_KEY);
		} catch {}
	}

	#apply(t: Theme) {
		this.current = t;
		document.documentElement.dataset.theme = t;
		for (const meta of document.querySelectorAll<HTMLMetaElement>('meta[name=theme-color]')) {
			meta.content = THEME_COLOR[t];
		}
	}
}
export const theme = new ThemeState();

/** md breakpoint (768px): bottom sheets below, popovers/drawers at and above. */
export const desktop = new MediaQuery('min-width: 768px', false);
export const wide = new MediaQuery('min-width: 1024px', false);
/** Landscape (width > height) vs portrait (height >= width): orients the multi-vehicle landing mosaic. */
export const landscape = new MediaQuery('(orientation: landscape)', false);
/** Phone landscape (667x375, 844x390, 932x430): short landscape viewport. */
export const phoneLandscape = new MediaQuery(
	'(orientation: landscape) and (max-height: 500px)',
	false
);
/** Compact horizontal-scrolling CompareTable with sticky Vehicle column: phone landscape or tablet portrait (768–1023px). */
export const compactTable = new MediaQuery(
	'(orientation: landscape) and (max-height: 500px), (min-width: 768px) and (max-width: 1023px)',
	false
);

interface Toast {
	id: number;
	text: string;
}

class ToastState {
	items = $state<Toast[]>([]);
	#id = 0;

	show(text: string) {
		const id = ++this.#id;
		this.items = [...this.items, { id, text }];
		setTimeout(() => (this.items = this.items.filter((t) => t.id !== id)), 2400);
	}
}
export const toasts = new ToastState();

/**
 * The Comparator: up to 5 starred VINs.
 * Persists strictly `{vin, makeSlug, modelSlug, savedAt}` in localStorage (`evf.pins.v1`),
 * and keeps hydrated session vehicles in sessionStorage so reloading restores cleanly.
 */
export class ShortlistState {
	pins = $state<PersistedPin[]>([]);
	vehicles = $state<UiVehicle[]>([]);
	open = $state(false);
	/** Floating bar hidden with its X; stars and evf.pins.v1 stay intact. */
	dismissed = $state(false);

	constructor() {
		if (!IS_BROWSER) return;
		try {
			const rawPins = JSON.parse(localStorage.getItem(PINS_KEY) ?? '[]');
			if (Array.isArray(rawPins)) {
				this.pins = rawPins
					.filter(
						(p): p is PersistedPin =>
							p &&
							typeof p.vin === 'string' &&
							typeof p.makeSlug === 'string' &&
							typeof p.modelSlug === 'string' &&
							typeof p.savedAt === 'string'
					)
					.map((p) => ({ ...p, vin: normalizeListingId(p.vin) }))
					.slice(0, SHORTLIST_MAX);
			}
		} catch {}
		try {
			const rawVehicles = JSON.parse(sessionStorage.getItem(SESSION_VEHICLES_KEY) ?? '[]');
			if (Array.isArray(rawVehicles)) {
				const normalized = rawVehicles
					.filter((v): v is UiVehicle => Boolean(v && typeof v === 'object'))
					.map((v) => {
						const rawId =
							typeof v.id === 'string' && v.id ? v.id : typeof v.vin === 'string' ? v.vin : '';
						return rawId ? { ...v, id: normalizeListingId(rawId) } : null;
					})
					.filter((v): v is UiVehicle => v !== null);
				const pinSet = new Set(this.pins.map((p) => p.vin));
				this.vehicles = pinSet.size
					? normalized.filter((v) => pinSet.has(v.id)).slice(0, SHORTLIST_MAX)
					: normalized.slice(0, SHORTLIST_MAX);
			}
			this.dismissed = sessionStorage.getItem(SESSION_HIDDEN_KEY) === '1';
		} catch {}
	}

	has = (id: string): boolean => {
		const norm = normalizeListingId(id);
		return (
			this.vehicles.some((v) => normalizeListingId(v.id) === norm) ||
			this.pins.some((p) => normalizeListingId(p.vin) === norm)
		);
	};

	toggle(v: UiVehicle): void {
		const id = normalizeListingId(v.id);
		if (this.has(id)) {
			this.vehicles = this.vehicles.filter((x) => normalizeListingId(x.id) !== id);
			this.pins = this.pins.filter((p) => normalizeListingId(p.vin) !== id);
		} else if (this.pins.length >= SHORTLIST_MAX) {
			toasts.show('You can compare up to 5 vehicles. Unstar one to add another.');
			return;
		} else {
			const pin: PersistedPin = {
				vin: id,
				makeSlug: v.makeSlug,
				modelSlug: v.modelSlug,
				savedAt: new Date().toISOString()
			};
			this.pins = [...this.pins, pin];
			this.vehicles = [...this.vehicles.filter((x) => normalizeListingId(x.id) !== id), v];
			this.dismissed = false;
			toasts.show(`Added · ${this.pins.length} of ${SHORTLIST_MAX} in Comparator`);
		}
		this.#persist();
	}

	/** Replace the list, e.g. from a shared `?pins=` link. */
	set(list: UiVehicle[]): void {
		const trimmed = list.slice(0, SHORTLIST_MAX);
		const now = new Date().toISOString();
		this.vehicles = trimmed;
		this.pins = trimmed.map((v) => ({
			vin: normalizeListingId(v.id),
			makeSlug: v.makeSlug,
			modelSlug: v.modelSlug,
			savedAt: now
		}));
		this.dismissed = false;
		this.#persist();
	}

	/**
	 * Keep only Comparator entries belonging to the active search's model keys (`"make/model"`).
	 * Called when a search starts or its selected models change so removed models leave the
	 * Comparator, while models still in the new search retain their previously starred vehicles.
	 * Returns the number of removed pins so callers can notify the user when entries are pruned.
	 */
	pruneToModels(modelKeys: readonly string[]): number {
		const allowed = new Set(modelKeys.map((k) => k.toLowerCase()));
		const nextPins = this.pins.filter((p) =>
			allowed.has(`${p.makeSlug}/${p.modelSlug}`.toLowerCase())
		);
		const nextVehicles = this.vehicles.filter((v) =>
			allowed.has((v.modelKey || `${v.makeSlug}/${v.modelSlug}`).toLowerCase())
		);
		const removedCount = Math.max(
			this.pins.length - nextPins.length,
			this.vehicles.length - nextVehicles.length
		);
		if (removedCount === 0) return 0;
		this.pins = nextPins;
		this.vehicles = nextVehicles;
		if (this.pins.length === 0) {
			this.open = false;
			this.dismissed = false;
		}
		this.#persist();
		return removedCount;
	}

	/** Hydrate persisted pins from freshly loaded search results. */
	hydrateFromResults(available: readonly UiVehicle[]): void {
		if (!this.pins.length) return;
		const byId = new Map(available.map((v) => [normalizeListingId(v.id), v]));
		const existingById = new Map(this.vehicles.map((v) => [normalizeListingId(v.id), v]));
		const hydrated: UiVehicle[] = [];
		for (const p of this.pins) {
			const key = normalizeListingId(p.vin);
			const found = byId.get(key) ?? existingById.get(key);
			if (found) hydrated.push(found);
		}
		this.vehicles = hydrated;
		this.#persistSession();
	}

	dismiss(): void {
		this.dismissed = true;
		this.#persistSession();
	}

	showBar(): void {
		this.dismissed = false;
		this.#persistSession();
	}

	clear(): void {
		this.vehicles = [];
		this.pins = [];
		this.open = false;
		this.dismissed = false;
		this.#persist();
	}

	#persist(): void {
		if (!IS_BROWSER) return;
		try {
			// Store strictly the 4 pin metadata fields in localStorage.
			const clean: PersistedPin[] = this.pins.map(({ vin, makeSlug, modelSlug, savedAt }) => ({
				vin,
				makeSlug,
				modelSlug,
				savedAt
			}));
			if (clean.length) localStorage.setItem(PINS_KEY, JSON.stringify(clean));
			else localStorage.removeItem(PINS_KEY);
		} catch {}
		this.#persistSession();
	}

	#persistSession(): void {
		if (!IS_BROWSER) return;
		try {
			if (this.vehicles.length) {
				sessionStorage.setItem(SESSION_VEHICLES_KEY, JSON.stringify(this.vehicles));
			} else {
				sessionStorage.removeItem(SESSION_VEHICLES_KEY);
			}
			if (this.dismissed) sessionStorage.setItem(SESSION_HIDDEN_KEY, '1');
			else sessionStorage.removeItem(SESSION_HIDDEN_KEY);
		} catch {}
	}
}

export const shortlist = new ShortlistState();

export type FacetSectionId =
	'years' | 'price' | 'color' | 'interior' | 'drivetrain' | 'availability' | 'trim' | 'dealer';

/**
 * Session-scoped collapsed facet sections.
 * Persisted strictly in sessionStorage (`evf.facets.collapsed.v1`) as a list of section IDs so
 * new tab sessions always start fully expanded and collapsing survives searches & reloads.
 */
export class FacetCollapseState {
	ids = $state<string[]>([]);

	constructor() {
		if (!IS_BROWSER) return;
		this.reload();
	}

	reload(): void {
		if (!IS_BROWSER) {
			this.ids = [];
			return;
		}
		try {
			const raw = JSON.parse(sessionStorage.getItem(FACETS_COLLAPSED_KEY) ?? '[]');
			if (Array.isArray(raw)) {
				const unique: string[] = [];
				for (const item of raw) {
					if (typeof item === 'string' && item && !unique.includes(item)) unique.push(item);
				}
				this.ids = unique;
				return;
			}
		} catch {}
		this.ids = [];
	}

	isCollapsed = (id: string): boolean => this.ids.includes(id);

	toggle(id: string): void {
		this.ids = this.ids.includes(id) ? this.ids.filter((x) => x !== id) : [...this.ids, id];
		this.#persist();
	}

	reset(): void {
		this.ids = [];
		this.#persist();
	}

	#persist(): void {
		if (!IS_BROWSER) return;
		try {
			if (this.ids.length) sessionStorage.setItem(FACETS_COLLAPSED_KEY, JSON.stringify(this.ids));
			else sessionStorage.removeItem(FACETS_COLLAPSED_KEY);
		} catch {}
	}
}

export const collapsedFacets = new FacetCollapseState();

/**
 * Session-scoped open/closed state for the Filters sidebar/panel at >= 768px.
 * Starts closed in every new tab session so results take the full width; persisted strictly in
 * sessionStorage (`evf.filters.open.v1`), never localStorage. Phone (< 768px) does not use this state.
 */
export class FiltersPanelState {
	open = $state(false);

	constructor() {
		if (!IS_BROWSER) return;
		this.reload();
	}

	reload(): void {
		if (!IS_BROWSER) {
			this.open = false;
			return;
		}
		try {
			this.open = sessionStorage.getItem(FILTERS_OPEN_KEY) === '1';
		} catch {
			this.open = false;
		}
	}

	set(value: boolean): void {
		this.open = value;
		this.#persist();
	}

	toggle(): void {
		this.set(!this.open);
	}

	reset(): void {
		this.set(false);
	}

	#persist(): void {
		if (!IS_BROWSER) return;
		try {
			if (this.open) sessionStorage.setItem(FILTERS_OPEN_KEY, '1');
			else sessionStorage.removeItem(FILTERS_OPEN_KEY);
		} catch {}
	}
}

export const filtersPanel = new FiltersPanelState();

/**
 * Session-scoped open/closed state for the Map view dealer list panel.
 * Starts closed (OFF) in every new tab session so the map fills the container; persisted strictly
 * in sessionStorage (`evf.map.dealers.open.v1`), never localStorage.
 */
export class MapDealersPanelState {
	open = $state(false);

	constructor() {
		if (!IS_BROWSER) return;
		this.reload();
	}

	reload(): void {
		if (!IS_BROWSER) {
			this.open = false;
			return;
		}
		try {
			this.open = sessionStorage.getItem(MAP_DEALERS_OPEN_KEY) === '1';
		} catch {
			this.open = false;
		}
	}

	set(value: boolean): void {
		this.open = value;
		this.#persist();
	}

	toggle(): void {
		this.set(!this.open);
	}

	reset(): void {
		this.set(false);
	}

	#persist(): void {
		if (!IS_BROWSER) return;
		try {
			if (this.open) sessionStorage.setItem(MAP_DEALERS_OPEN_KEY, '1');
			else sessionStorage.removeItem(MAP_DEALERS_OPEN_KEY);
		} catch {}
	}
}

export const mapDealersPanel = new MapDealersPanelState();

/**
 * Copy and confirm with a toast. Falls back to a selected textarea where the async Clipboard API
 * is unavailable or refused; places it inside an active dialog so focus traps keep selection.
 */
export async function copyText(text: string, message: string): Promise<void> {
	try {
		await navigator.clipboard.writeText(text);
	} catch {
		const ta = document.createElement('textarea');
		ta.value = text;
		ta.setAttribute('readonly', '');
		ta.style.cssText = 'position:fixed;inset:0 auto auto 0;opacity:0;pointer-events:none';
		(document.activeElement?.closest('[role="dialog"]') ?? document.body).append(ta);
		ta.select();
		const ok = document.execCommand('copy');
		ta.remove();
		if (!ok) {
			toasts.show('Copy failed. Your browser blocked clipboard access.');
			return;
		}
	}
	toasts.show(message);
}

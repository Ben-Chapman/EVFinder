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

// Reactive catalog state hydrated from GET /api/v1/catalog (API-001, CAT-001, CAT-004, CAT-005).
import { ApiError, fetchCatalog, reportClientError } from '../api/client.ts';
import type {
	ApiErrorInfo,
	CatalogLookup,
	CatalogModel,
	CatalogPhoto,
	MapStyleUrls,
	YearWindow
} from '../api/types.ts';
import { plainName } from '../url/codec.ts';

const EMPTY_CATALOG: CatalogLookup = {
	modelYearWindow: { first: 2025, last: 2027 },
	mapStyles: { light: null, dark: null },
	makes: [],
	models: [],
	selectableModels: [],
	defaultModelKey: null,
	byKey: {},
	makeSlugs: new Set<string>(),
	get: () => undefined,
	has: () => false,
	hasMake: () => false
};

export type PhotoFormat = 'webp' | 'avif';

/** Responsive rendition of a model photo produced by scripts/build-images.ts (webp default, avif optional). */
export const photoSrc = (
	photo: CatalogPhoto,
	width: 480 | 960 | 1600,
	format: PhotoFormat = 'webp'
): string => `/img/models/${photo.file}-${width}.${format}`;

export const photoSrcset = (photo: CatalogPhoto, format: PhotoFormat = 'webp'): string =>
	`${photoSrc(photo, 480, format)} 480w, ${photoSrc(photo, 960, format)} 960w, ${photoSrc(photo, 1600, format)} 1600w`;

/** Fuzzy match over selectable catalog models: every query token must prefix-match or substring-match. */
export function searchModels(models: readonly CatalogModel[], query: string): CatalogModel[] {
	const q = query.toLowerCase().replace(/[®™]/g, '').trim();
	if (!q) return [...models];
	const tokens = q.split(/\s+/);
	const scored: [number, CatalogModel][] = [];
	for (const m of models) {
		const hay =
			`${m.make} ${plainName(m.model)} ${m.modelSlug.replace(/[-.]/g, ' ')} ${m.aliases.join(' ')} ${m.body}`.toLowerCase();
		const compact = hay.replace(/[\s.-]/g, '');
		let score = 0;
		let ok = true;
		for (const t of tokens) {
			const tc = t.replace(/[\s.-]/g, '');
			if (hay.split(/\s+/).some((w) => w.startsWith(t))) score += 3;
			else if (hay.includes(t)) score += 2;
			else if (compact.includes(tc)) score += 1;
			else {
				ok = false;
				break;
			}
		}
		if (ok) scored.push([score, m]);
	}
	return scored.sort((a, b) => b[0] - a[0]).map(([, m]) => m);
}

/**
 * Uniform random pick among `models`, preferring those with showcase photos (the landing hero needs one).
 * Falls back to any model, then to `fallbackKey`. `rng` is Math.random-shaped: [0, 1).
 */
export function pickRandomModelKey(
	models: readonly CatalogModel[],
	fallbackKey: string | null,
	rng: () => number = Math.random
): string | null {
	const withPhotos = models.filter((m) => m.photos.length > 0);
	const pool = withPhotos.length ? withPhotos : models;
	if (!pool.length) return fallbackKey;
	const idx = Math.min(pool.length - 1, Math.max(0, Math.floor(rng() * pool.length)));
	return pool[idx].key;
}

export class CatalogState implements CatalogLookup {
	status = $state<'idle' | 'loading' | 'ready' | 'error'>('idle');
	error = $state<ApiErrorInfo | null>(null);
	#data = $state.raw<CatalogLookup>(EMPTY_CATALOG);

	get modelYearWindow(): YearWindow {
		return this.#data.modelYearWindow;
	}
	get mapStyles(): MapStyleUrls {
		return this.#data.mapStyles;
	}
	get makes() {
		return this.#data.makes;
	}
	get models(): CatalogModel[] {
		return this.#data.models;
	}
	get selectableModels(): CatalogModel[] {
		return this.#data.selectableModels;
	}
	get byKey(): Readonly<Record<string, CatalogModel>> {
		return this.#data.byKey;
	}
	get makeSlugs(): ReadonlySet<string> {
		return this.#data.makeSlugs;
	}
	get ready(): boolean {
		return this.status === 'ready';
	}
	get defaultModelKey(): string | null {
		return this.#data.defaultModelKey;
	}

	/** A random selectable model for the landing hero; see {@link pickRandomModelKey}. */
	pickRandomModelKey(rng: () => number = Math.random): string | null {
		return pickRandomModelKey(this.#data.selectableModels, this.#data.defaultModelKey, rng);
	}

	get = (key: string): CatalogModel | undefined => this.#data.get(key);
	has = (key: string): boolean => this.#data.has(key);
	hasMake = (slug: string): boolean => this.#data.hasMake(slug);

	search(query: string): CatalogModel[] {
		return searchModels(this.#data.selectableModels, query);
	}

	setCatalog(lookup: CatalogLookup): void {
		this.#data = lookup;
		this.status = 'ready';
		this.error = null;
	}

	reset(): void {
		this.#data = EMPTY_CATALOG;
		this.status = 'idle';
		this.error = null;
	}

	async load(opts: { fetchImpl?: typeof fetch; force?: boolean } = {}): Promise<CatalogLookup | null> {
		if (!opts.force && this.status === 'ready') return this.#data;
		this.status = 'loading';
		this.error = null;
		try {
			const lookup = await fetchCatalog(opts);
			this.#data = lookup;
			this.status = 'ready';
			return lookup;
		} catch (err) {
			this.status = 'error';
			this.error =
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
							code: 'CATALOG_LOAD_FAILED',
							message: 'Could not load the vehicle catalog.',
							retryable: true
						};
			void reportClientError(`Catalog load failed: ${this.error.code} ${this.error.message}`);
			return null;
		}
	}
}

export const catalog = new CatalogState();

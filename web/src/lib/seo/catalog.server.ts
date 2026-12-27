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

// Build-time catalog for prerendered pages. Reads the same YAML the API serves (../catalog), so the
// crawlable HTML never drifts from /api/v1/catalog and needs no running API during `vite build`.
import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { parse } from 'yaml';
import type { SeoCatalog, SeoMake } from './types.ts';

// `vite build` runs with cwd = web/, in the repo and in the Dockerfile (/src/web, catalog at /src/catalog).
const CATALOG_DIR = resolve(process.cwd(), '../catalog');

type RawModel = {
	slug: string;
	displayName: string;
	bodyStyle: string;
	lifecycle: 'active' | 'winding-down' | 'retired';
	commercial?: boolean;
	supportedYears: number[];
	availability?: { enabled: boolean };
};
type RawMake = {
	slug: string;
	name: string;
	availability: { enabled: boolean };
	models: RawModel[];
};

let rawMakes: RawMake[] | undefined;
let cached: SeoCatalog | undefined;

function readMakes(): RawMake[] {
	rawMakes ??= readdirSync(`${CATALOG_DIR}/makes`)
		.filter((f) => f.endsWith('.yaml'))
		.sort()
		.map((file) => parse(readFileSync(`${CATALOG_DIR}/makes/${file}`, 'utf8')) as RawMake);
	return rawMakes;
}

/** Every catalog model, including retired and disabled ones the API still answers for. */
export function catalogModelPaths(): { make: string; model: string }[] {
	return readMakes().flatMap((make) =>
		make.models.map((model) => ({ make: make.slug, model: model.slug }))
	);
}

/** Enabled makes and non-retired, searchable models, ordered like the picker (makes A–Z, passenger before commercial). */
export function loadSeoCatalog(): SeoCatalog {
	if (cached) return cached;
	const config = parse(readFileSync(`${CATALOG_DIR}/config.yaml`, 'utf8')) as {
		modelYearWindow: { first: number; last: number };
	};
	const { first: yearFirst, last: yearLast } = config.modelYearWindow;
	const makes: SeoMake[] = [];
	for (const raw of readMakes()) {
		if (!raw.availability.enabled) continue;
		const models = raw.models
			.filter((m) => m.lifecycle !== 'retired' && (m.availability?.enabled ?? true))
			.sort((a, b) => Number(Boolean(a.commercial)) - Number(Boolean(b.commercial)))
			.map((m) => ({
				slug: m.slug,
				name: m.displayName,
				body: m.bodyStyle,
				years: m.supportedYears.filter((y) => y >= yearFirst && y <= yearLast).sort((a, b) => a - b)
			}));
		if (models.length) makes.push({ slug: raw.slug, name: raw.name, models });
	}
	cached = { makes, yearFirst, yearLast };
	return cached;
}

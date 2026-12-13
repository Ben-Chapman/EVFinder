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

import { error } from '@sveltejs/kit';
import { loadSeoCatalog } from '#lib/seo/catalog.server.ts';
import type { EntryGenerator, PageServerLoad } from './$types';

export const entries: EntryGenerator = () =>
	loadSeoCatalog().makes.flatMap((make) => make.models.map((model) => ({ make: make.slug, model: model.slug })));

export const load: PageServerLoad = ({ params }) => {
	const catalog = loadSeoCatalog();
	const make = catalog.makes.find((m) => m.slug === params.make);
	const model = make?.models.find((m) => m.slug === params.model);
	if (!make || !model) error(404, 'Unknown model');
	return { seo: { catalog, focus: { make, model } } };
};

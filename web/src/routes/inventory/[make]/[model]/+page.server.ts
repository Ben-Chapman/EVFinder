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

import { catalogModelPaths, loadSeoCatalog } from '#lib/seo/catalog.server.ts';
import type { EntryGenerator, PageServerLoad } from './$types';

// Every catalog model gets a `__data.json`, because the client fetches it on every visit to this route.
// Without one, the API's redirect to `/` reaches the client as HTML, which fails to parse and shows a 500.
export const entries: EntryGenerator = catalogModelPaths;

// Only searchable models get the crawlable shell; retired and disabled ones render client-side.
export const load: PageServerLoad = ({ params }) => {
	const catalog = loadSeoCatalog();
	const make = catalog.makes.find((m) => m.slug === params.make);
	const model = make?.models.find((m) => m.slug === params.model);
	return { seo: make && model ? { catalog, focus: { make, model } } : undefined };
};

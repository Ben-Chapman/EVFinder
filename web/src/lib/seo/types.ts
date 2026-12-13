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

/** Crawlable catalog summary embedded in prerendered pages (see catalog.server.ts). */
export interface SeoModel {
	slug: string;
	name: string;
	body: string;
	years: number[];
}
export interface SeoMake {
	slug: string;
	name: string;
	models: SeoModel[];
}
export interface SeoCatalog {
	makes: SeoMake[];
	yearFirst: number;
	yearLast: number;
}
/** Page data for prerendered routes: the catalog plus the model the page is about, if any. */
export interface SeoPageData {
	catalog: SeoCatalog;
	focus?: { make: SeoMake; model: SeoModel };
}

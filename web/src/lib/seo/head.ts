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

/**
 * Update the single `<meta name="description">` element in place instead of letting Svelte
 * append duplicates alongside the tag FastAPI injects server-side.
 */
export function setMetaDescription(content: string): void {
	if (typeof document === 'undefined') return;
	const existing = document.head.querySelectorAll<HTMLMetaElement>('meta[name="description"]');
	if (existing.length > 0) {
		existing[0].content = content;
		for (let i = 1; i < existing.length; i++) existing[i].remove();
		return;
	}
	const meta = document.createElement('meta');
	meta.name = 'description';
	meta.content = content;
	document.head.appendChild(meta);
}

/** Set `document.title` client-side (prerendered pages that render their body skip `<svelte:head><title>` so SSR never duplicates FastAPI's injected `<title>`). */
export function setPageTitle(title: string): void {
	if (typeof document !== 'undefined') document.title = title;
}

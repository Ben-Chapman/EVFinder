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

const CAP_WARNING_CODES = new Set(['UPSTREAM_WINDOW_CAP', 'PAGE_CAP']);

/** Warnings that explain upstream result limits and belong in the collapsible cap toast. */
export function isCapWarningCode(code: string): boolean {
	return CAP_WARNING_CODES.has(code);
}

export interface CapWarningInput {
	key: string;
	make: string | null;
	model: string;
	code: string;
	message: string;
}

export interface GroupedCapWarning {
	id: string;
	code: string;
	label: string;
	message: string;
}

/**
 * Group identical result-cap notices across models so multi-model searches of the same make
 * read concisely (e.g. "Make Model A, Model B: Showing the first 30 vehicles...").
 */
export function groupCapWarnings(entries: CapWarningInput[]): GroupedCapWarning[] {
	const groups = new Map<
		string,
		{ code: string; message: string; byMake: Map<string, string[]> }
	>();

	for (const entry of entries) {
		const groupKey = `${entry.code}\0${entry.message}`;
		let group = groups.get(groupKey);
		if (!group) {
			group = { code: entry.code, message: entry.message, byMake: new Map() };
			groups.set(groupKey, group);
		}
		const makeKey = entry.make ?? '';
		let models = group.byMake.get(makeKey);
		if (!models) {
			models = [];
			group.byMake.set(makeKey, models);
		}
		if (!models.includes(entry.model)) {
			models.push(entry.model);
		}
	}

	const out: GroupedCapWarning[] = [];
	for (const [groupKey, group] of groups) {
		const parts: string[] = [];
		for (const [make, models] of group.byMake) {
			parts.push(make ? `${make} ${models.join(', ')}` : models.join(', '));
		}
		out.push({
			id: groupKey,
			code: group.code,
			label: parts.join(' · '),
			message: group.message
		});
	}
	return out;
}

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

import { describe, expect, it } from 'vitest';
import {
	buildCountTier,
	count,
	date,
	delta,
	formatPriceRange,
	miles,
	money,
	phone,
	plural,
	shortDate,
	timestamp,
	updatedAgo
} from '#lib/format/format.ts';
import { groupCapWarnings, isCapWarningCode } from '#lib/format/warnings.ts';

describe('format', () => {
	it('formats money and handles missing/non-finite numbers', () => {
		expect(money(57245)).toBe('$57,245');
		expect(money(57245.6)).toBe('$57,246');
		expect(money(0)).toBe('$0');
		expect(money(null)).toBe('N/A');
		expect(money(undefined)).toBe('N/A');
		expect(money(Number.NaN)).toBe('N/A');
		expect(money(Number.POSITIVE_INFINITY)).toBe('N/A');
	});

	it('formats compact Price filter range summaries', () => {
		expect(formatPriceRange(null, null)).toBeNull();
		expect(formatPriceRange(undefined, undefined)).toBeNull();
		expect(formatPriceRange(null, 55000)).toBe('≤ $55,000');
		expect(formatPriceRange(40000, null)).toBe('≥ $40,000');
		expect(formatPriceRange(40000, 55000)).toBe('$40,000–$55,000');
		expect(formatPriceRange(Number.NaN, 50000)).toBe('≤ $50,000');
	});

	it('formats signed price deltas', () => {
		expect(delta(-3200)).toBe('−$3,200');
		expect(delta(1500)).toBe('+$1,500');
		expect(delta(0)).toBe('$0');
	});

	it('formats counts, plurals and miles', () => {
		expect(count(1234)).toBe('1,234');
		expect(plural(1, 'vehicle')).toBe('1 vehicle');
		expect(plural(0, 'vehicle')).toBe('0 vehicles');
		expect(plural(1024, 'dealer')).toBe('1,024 dealers');
		expect(plural(2, 'match', 'matches')).toBe('2 matches');
		expect(miles(7.14)).toBe('7.1 mi');
		expect(miles(10)).toBe('10.0 mi');
		expect(miles(null)).toBe('N/A');
		expect(miles(Number.NaN)).toBe('N/A');
	});

	it('formats US/NANP phone numbers cleanly and preserves non-NANP strings', () => {
		expect(phone('+13103263973')).toBe('(310) 326-3973');
		expect(phone('3103263973')).toBe('(310) 326-3973');
		expect(phone('1-888-555-0199')).toBe('(888) 555-0199');
		expect(phone('(310) 326-3973')).toBe('(310) 326-3973');
		expect(phone('  +44 20 7946 0958  ')).toBe('+44 20 7946 0958');
		expect(phone(null)).toBe('');
		expect(phone(undefined)).toBe('');
		expect(phone('')).toBe('');
	});

	it('formats ISO dates without timezone shift and rejects invalid dates', () => {
		expect(date('2026-06-30')).toBe('Jun 30 2026');
		expect(date('2026-01-01T00:00:00Z')).toBe('Jan 01 2026');
		expect(date(null)).toBe('');
		expect(date('not-a-date')).toBe('');
		expect(date('2026-13-01')).toBe('');

		expect(shortDate('2026-12-04')).toBe('Dec 4');
		expect(shortDate('2026-07-14T23:59:59Z')).toBe('Jul 14');
		expect(shortDate(null)).toBe('');
		expect(shortDate('invalid')).toBe('');
		expect(shortDate('2026-00-01')).toBe('');
	});

	it('formats timestamps and relative updatedAgo deterministically', () => {
		expect(timestamp('2026-12-03T15:04:00')).toContain('2026');
		expect(timestamp('not-a-date')).toBe('');

		const base = Date.parse('2026-12-07T12:00:00Z');
		expect(updatedAgo('2026-12-07T11:48:00Z', base)).toBe('Updated 12 min ago');
		expect(updatedAgo('2026-12-07T12:05:00Z', base)).toBe('Updated 0 min ago');
		expect(updatedAgo('2026-12-07T09:00:00Z', base)).toBe('Updated 3 hr ago');
		expect(updatedAgo('2026-12-05T10:00:00Z', base)).toBe('Updated 2 days ago');
		expect(updatedAgo('invalid', base)).toBe('');
	});

	it('maps Builds identical-count chips to Volt Green tiers', () => {
		expect(buildCountTier(2)).toBe(1);
		expect(buildCountTier(3)).toBe(2);
		expect(buildCountTier(4)).toBe(2);
		expect(buildCountTier(5)).toBe(3);
		expect(buildCountTier(9)).toBe(3);
		expect(buildCountTier(10)).toBe(4);
		expect(buildCountTier(25)).toBe(4);
		// Defensive floor for values below 2
		expect(buildCountTier(1)).toBe(1);
		expect(buildCountTier(0)).toBe(1);
	});

	it('classifies cap warnings and groups identical notices by make', () => {
		expect(isCapWarningCode('UPSTREAM_WINDOW_CAP')).toBe(true);
		expect(isCapWarningCode('PAGE_CAP')).toBe(true);
		expect(isCapWarningCode('PARTIAL_RESULTS')).toBe(false);

		const grouped = groupCapWarnings([
			{
				make: 'Rivian',
				model: 'R1T',
				code: 'UPSTREAM_WINDOW_CAP',
				message: 'Showing the first 30 vehicles reported by Rivian.'
			},
			{
				make: 'Rivian',
				model: 'R1S',
				code: 'UPSTREAM_WINDOW_CAP',
				message: 'Showing the first 30 vehicles reported by Rivian.'
			},
			{
				// Duplicate entry for same model is deduplicated cleanly
				make: 'Rivian',
				model: 'R1S',
				code: 'UPSTREAM_WINDOW_CAP',
				message: 'Showing the first 30 vehicles reported by Rivian.'
			},
			{
				make: 'Ford',
				model: 'Mustang Mach-E',
				code: 'UPSTREAM_WINDOW_CAP',
				message: 'Showing the nearest 50 vehicles.'
			},
			{
				make: null,
				model: 'custom-ev',
				code: 'PAGE_CAP',
				message: 'Showing the first 100 vehicles'
			}
		]);

		expect(grouped).toEqual([
			{
				id: 'UPSTREAM_WINDOW_CAP\0Showing the first 30 vehicles reported by Rivian.',
				code: 'UPSTREAM_WINDOW_CAP',
				label: 'Rivian R1T, R1S',
				message: 'Showing the first 30 vehicles reported by Rivian (per model).'
			},
			{
				id: 'UPSTREAM_WINDOW_CAP\0Showing the nearest 50 vehicles.',
				code: 'UPSTREAM_WINDOW_CAP',
				label: 'Ford Mustang Mach-E',
				message: 'Showing the nearest 50 vehicles.'
			},
			{
				id: 'PAGE_CAP\0Showing the first 100 vehicles',
				code: 'PAGE_CAP',
				label: 'custom-ev',
				message: 'Showing the first 100 vehicles'
			}
		]);
	});
});

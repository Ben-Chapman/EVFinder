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

// Value formatting: one formatter set for every make.

const usd = new Intl.NumberFormat('en-US', {
	style: 'currency',
	currency: 'USD',
	minimumFractionDigits: 0,
	maximumFractionDigits: 0
});
const int = new Intl.NumberFormat('en-US');
const MONTHS = [
	'Jan',
	'Feb',
	'Mar',
	'Apr',
	'May',
	'Jun',
	'Jul',
	'Aug',
	'Sep',
	'Oct',
	'Nov',
	'Dec'
] as const;

export const money = (n: number | null | undefined): string =>
	n == null || !Number.isFinite(n) ? 'N/A' : usd.format(Math.round(n));

/** Compact Price filter summary: "≤ $55,000", "≥ $40,000", or "$40,000–$55,000". */
export function formatPriceRange(
	minPrice: number | null | undefined,
	maxPrice: number | null | undefined
): string | null {
	const hasMin = minPrice != null && Number.isFinite(minPrice);
	const hasMax = maxPrice != null && Number.isFinite(maxPrice);
	if (hasMin && hasMax) return `${money(minPrice)}–${money(maxPrice)}`;
	if (hasMax) return `≤ ${money(maxPrice)}`;
	if (hasMin) return `≥ ${money(minPrice)}`;
	return null;
}

export const count = (n: number): string => int.format(n);

/** Signed delta: "−$3,200" (savings) or "+$1,500" (markup). */
export function delta(n: number): string {
	const abs = usd.format(Math.abs(Math.round(n)));
	return n < 0 ? `−${abs}` : n > 0 ? `+${abs}` : '$0';
}

export const miles = (n: number | null | undefined): string =>
	n == null || !Number.isFinite(n) ? 'N/A' : `${(Math.round(n * 10) / 10).toFixed(1)} mi`;

/** Format US/NANP 10-digit (or +1 11-digit) phone numbers as "(XXX) XXX-XXXX". */
export function phone(raw: string | null | undefined): string {
	if (!raw) return '';
	const trimmed = raw.trim();
	const digits = trimmed.replace(/\D/g, '');
	const ten = digits.length === 11 && digits.startsWith('1') ? digits.slice(1) : digits;
	if (ten.length === 10) {
		return `(${ten.slice(0, 3)}) ${ten.slice(3, 6)}-${ten.slice(6)}`;
	}
	return trimmed;
}

/** "Jun 30 2026" from the ISO date part only, so the day never shifts across timezones. */
export function date(iso: string | null | undefined): string {
	if (!iso) return '';
	const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso.trim());
	if (!match) return '';
	const [, y, m, d] = match;
	const month = MONTHS[Number(m) - 1];
	if (!month) return '';
	return `${month} ${d} ${y}`;
}

/** Short "Dec 14" form for dense rows. */
export function shortDate(iso: string | null | undefined): string {
	if (!iso) return '';
	const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso.trim());
	if (!match) return '';
	const [, , m, d] = match;
	const month = MONTHS[Number(m) - 1];
	if (!month) return '';
	return `${month} ${Number(d)}`;
}

export function timestamp(iso: string): string {
	const dt = new Date(iso);
	if (Number.isNaN(dt.getTime())) return '';
	return `${MONTHS[dt.getMonth()]} ${dt.getDate()}, ${dt.getFullYear()} ${String(dt.getHours()).padStart(2, '0')}:${String(dt.getMinutes()).padStart(2, '0')}`;
}

/** "Updated 12 min ago" from a listing's retrievedAt; hours, then days, once older. */
export function updatedAgo(iso: string, nowMs: number = Date.now()): string {
	const parsed = Date.parse(iso);
	if (Number.isNaN(parsed)) return '';
	const min = Math.max(0, Math.floor((nowMs - parsed) / 60_000));
	if (min < 60) return `Updated ${min} min ago`;
	const hr = Math.floor(min / 60);
	return hr < 48 ? `Updated ${hr} hr ago` : `Updated ${Math.floor(hr / 24)} days ago`;
}

export const plural = (n: number, one: string, many = `${one}s`): string =>
	`${count(n)} ${n === 1 ? one : many}`;

export type CountChipTier = 1 | 2 | 3 | 4;

/**
 * Volt Green shading tier for the Builds `×N` identical-build count chip:
 * 2 -> tier 1 (light tint), 3-4 -> tier 2 (medium), 5-9 -> tier 3 (strong), 10+ -> tier 4 (solid).
 */
export function buildCountTier(n: number): CountChipTier {
	if (n >= 10) return 4;
	if (n >= 5) return 3;
	if (n >= 3) return 2;
	return 1;
}

// Value formatting (REQUIREMENTS RES-003): one formatter set for every make.

const usd = new Intl.NumberFormat('en-US', {
	style: 'currency',
	currency: 'USD',
	minimumFractionDigits: 0,
	maximumFractionDigits: 0
});
const int = new Intl.NumberFormat('en-US');
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export const money = (n: number | null | undefined) => (n == null ? 'N/A' : usd.format(Math.round(n)));
export const count = (n: number) => int.format(n);

/** Signed delta: "-$3,200" (savings) or "+$1,500" (markup). */
export function delta(n: number): string {
	const abs = usd.format(Math.abs(Math.round(n)));
	return n < 0 ? `−${abs}` : n > 0 ? `+${abs}` : '$0';
}

export const miles = (n: number | null | undefined) => (n == null ? 'N/A' : `${(Math.round(n * 10) / 10).toFixed(1)} mi`);

/** "Jun 30 2026" from the date part only, so the day never shifts across timezones. */
export function date(iso: string | null | undefined): string {
	if (!iso) return '';
	const [y, m, d] = iso.slice(0, 10).split('-');
	return `${MONTHS[+m - 1]} ${d} ${y}`;
}

/** Short "Dec 14" form for dense rows. */
export function shortDate(iso: string | null | undefined): string {
	if (!iso) return '';
	const [, m, d] = iso.slice(0, 10).split('-');
	return `${MONTHS[+m - 1]} ${+d}`;
}

export function timestamp(iso: string): string {
	const dt = new Date(iso);
	return `${MONTHS[dt.getMonth()]} ${dt.getDate()}, ${dt.getFullYear()} ${String(dt.getHours()).padStart(2, '0')}:${String(dt.getMinutes()).padStart(2, '0')}`;
}

/** "Updated 12 min ago" from a listing's retrievedAt (URL-008); hours, then days, once it's older. */
export function updatedAgo(iso: string): string {
	const min = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 60_000));
	if (min < 60) return `Updated ${min} min ago`;
	const hr = Math.floor(min / 60);
	return hr < 48 ? `Updated ${hr} hr ago` : `Updated ${Math.floor(hr / 24)} days ago`;
}

export const plural = (n: number, one: string, many = `${one}s`) => `${count(n)} ${n === 1 ? one : many}`;

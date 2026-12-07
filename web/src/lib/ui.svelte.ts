// App-wide client UI state: theme, viewport class, toasts and the Comparator (starred VINs).
import { browser } from '$app/env';
import { MediaQuery } from 'svelte/reactivity';
import type { Vehicle } from './types';

export type Theme = 'light' | 'dark';

/** Written only by an explicit toggle; absent = follow the OS. app.html reads it before first paint. */
const OVERRIDE_KEY = 'evf-theme-override';
const THEME_COLOR: Record<Theme, string> = { light: '#f4f6f8', dark: '#3d3d3d' };

class ThemeState {
	current = $state<Theme>('light');
	#system: MediaQueryList | undefined;

	constructor() {
		if (!browser) return;
		// app.html already applied the override or the OS scheme; mirror it so first render matches.
		this.current = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
		this.#system = matchMedia('(prefers-color-scheme: dark)');
		// Newest signal wins: an OS appearance switch applies live and drops any stale override.
		this.#system.addEventListener('change', (e) => {
			this.#store(null);
			this.#apply(e.matches ? 'dark' : 'light');
		});
	}

	toggle() {
		const next: Theme = this.current === 'dark' ? 'light' : 'dark';
		// Toggling back to the OS scheme clears the override, so the app follows the OS again.
		this.#store(next === (this.#system?.matches ? 'dark' : 'light') ? null : next);
		this.#apply(next);
	}

	#store(value: Theme | null) {
		try {
			if (value) localStorage.setItem(OVERRIDE_KEY, value);
			else localStorage.removeItem(OVERRIDE_KEY);
		} catch {}
	}

	#apply(t: Theme) {
		this.current = t;
		document.documentElement.dataset.theme = t;
		for (const meta of document.querySelectorAll<HTMLMetaElement>('meta[name=theme-color]')) meta.content = THEME_COLOR[t];
	}
}
export const theme = new ThemeState();

/** md breakpoint (768px): bottom sheets below, popovers/drawers at and above. */
export const desktop = new MediaQuery('min-width: 768px', false);
export const wide = new MediaQuery('min-width: 1024px', false);

interface Toast {
	id: number;
	text: string;
}
class ToastState {
	items = $state<Toast[]>([]);
	#id = 0;
	show(text: string) {
		const id = ++this.#id;
		this.items = [...this.items, { id, text }];
		setTimeout(() => (this.items = this.items.filter((t) => t.id !== id)), 2400);
	}
}
export const toasts = new ToastState();

export const SHORTLIST_MAX = 5;
const STORE_KEY = 'evf-shortlist';
const HIDDEN_KEY = 'evf-shortlist-hidden';

/** The Comparator: up to five starred VINs, kept for the browser session. */
class Shortlist {
	vehicles = $state<Vehicle[]>([]);
	open = $state(false);
	/** Floating bar closed with its X. Stars stay; starring again or the summary bar's button brings it back. */
	dismissed = $state(false);

	constructor() {
		if (!browser) return;
		try {
			this.vehicles = JSON.parse(sessionStorage.getItem(STORE_KEY) ?? '[]');
			this.dismissed = sessionStorage.getItem(HIDDEN_KEY) === '1';
		} catch {}
	}

	has = (vin: string) => this.vehicles.some((v) => v.vin === vin);

	toggle(v: Vehicle) {
		if (this.has(v.vin)) {
			this.vehicles = this.vehicles.filter((x) => x.vin !== v.vin);
		} else if (this.vehicles.length >= SHORTLIST_MAX) {
			toasts.show(`Comparator holds up to ${SHORTLIST_MAX} vehicles. Remove one first.`);
			return;
		} else {
			this.vehicles = [...this.vehicles, v];
			this.dismissed = false;
			toasts.show(`Added · ${this.vehicles.length} of ${SHORTLIST_MAX} in Comparator`);
		}
		this.#persist();
	}

	/** Replace the list, e.g. from a shared `?pins=` link. */
	set(list: Vehicle[]) {
		this.vehicles = list.slice(0, SHORTLIST_MAX);
		this.dismissed = false;
		this.#persist();
	}

	dismiss() {
		this.dismissed = true;
		this.#persist();
	}

	clear() {
		this.vehicles = [];
		this.open = false;
		this.dismissed = false;
		this.#persist();
	}

	#persist() {
		try {
			sessionStorage.setItem(STORE_KEY, JSON.stringify(this.vehicles));
			if (this.dismissed) sessionStorage.setItem(HIDDEN_KEY, '1');
			else sessionStorage.removeItem(HIDDEN_KEY);
		} catch {}
	}
}
export const shortlist = new Shortlist();

/**
 * Copy and confirm with a toast. Falls back to a selected textarea where the async Clipboard API is
 * unavailable or refused (non-secure origins, unfocused documents); the textarea goes inside any open
 * dialog so the dialog's focus trap doesn't pull the selection away.
 */
export async function copyText(text: string, message: string) {
	try {
		await navigator.clipboard.writeText(text);
	} catch {
		const ta = document.createElement('textarea');
		ta.value = text;
		ta.setAttribute('readonly', '');
		ta.style.cssText = 'position:fixed;inset:0 auto auto 0;opacity:0;pointer-events:none';
		(document.activeElement?.closest('[role="dialog"]') ?? document.body).append(ta);
		ta.select();
		const ok = document.execCommand('copy');
		ta.remove();
		if (!ok) {
			toasts.show('Copy failed. Your browser blocked clipboard access.');
			return;
		}
	}
	toasts.show(message);
}

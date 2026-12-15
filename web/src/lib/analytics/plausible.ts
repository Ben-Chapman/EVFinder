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

import { init, track } from '@plausible-analytics/tracker';
import type { View } from '#lib/api/types.ts';

const DEFAULT_DOMAIN = 'theevfinder.com';
const DEFAULT_ENDPOINT = 'https://plausible.io/api/event';

let initialized = false;
let enabled = false;

export function isTrackableHost(hostname: string, domain: string): boolean {
	const host = hostname.trim().toLowerCase();
	const apex = domain.trim().toLowerCase().replace(/^www\./, '');
	if (!host || !apex) return false;
	return host === apex || host === `www.${apex}`;
}

export function initAnalytics(opts?: {
	domain?: string;
	endpoint?: string;
	hostname?: string;
	force?: boolean;
}): boolean {
	if (initialized) return enabled;

	const domain = opts?.domain || import.meta.env.VITE_PLAUSIBLE_DOMAIN || DEFAULT_DOMAIN;
	const endpoint = opts?.endpoint || import.meta.env.VITE_PLAUSIBLE_ENDPOINT || DEFAULT_ENDPOINT;
	const hostname = opts?.hostname ?? (typeof window !== 'undefined' ? window.location.hostname : '');
	const force = opts?.force ?? import.meta.env.VITE_PLAUSIBLE_FORCE === 'true';

	if (!force && !isTrackableHost(hostname, domain)) {
		return false;
	}

	initialized = true;
	try {
		init({
			domain,
			endpoint,
			autoCapturePageviews: true,
			outboundLinks: true
		});
		enabled = true;
	} catch {
		enabled = false;
	}
	return enabled;
}

export function viewLabel(view: View): 'compare' | 'builds' | 'map' | 'dealers' {
	return view === 'table' ? 'compare' : view;
}

const VIEW_GOALS = {
	compare: 'View: Compare',
	builds: 'View: Builds',
	map: 'View: Map',
	dealers: 'View: Dealers'
} as const;

function send(eventName: string, props?: Record<string, string>): void {
	if (!enabled) return;
	try {
		track(eventName, props ? { props } : {});
	} catch {
		// Analytics must never interrupt user flows.
	}
}

export function trackSearch(q: { models: string[]; zip: string; radius: number; view: View }): void {
	send('Search', {
		models: q.models.join(','),
		model_count: String(q.models.length),
		zip: q.zip,
		radius: String(q.radius),
		view: viewLabel(q.view)
	});
}

/** One goal per view, sent when results open on a view and on each switch, so any Plausible plan can count views. */
export function trackView(view: View): void {
	send(VIEW_GOALS[viewLabel(view)]);
}

export function trackComparatorOpen(count: number): void {
	if (count <= 0) return;
	send('Comparator Open', { count: String(count) });
}

export function resetAnalyticsForTest(): void {
	initialized = false;
	enabled = false;
}

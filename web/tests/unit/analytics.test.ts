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

import { beforeEach, describe, expect, it, vi } from 'vitest';

const { mockInit, mockTrack } = vi.hoisted(() => ({
	mockInit: vi.fn(),
	mockTrack: vi.fn()
}));

vi.mock('@plausible-analytics/tracker', () => ({
	init: mockInit,
	track: mockTrack
}));

import {
	activeFilterCategories,
	createFilterTracker,
	initAnalytics,
	isTrackableHost,
	resetAnalyticsForTest,
	trackComparatorOpen,
	trackSearch,
	trackShare,
	trackView,
	viewLabel
} from '#lib/analytics/plausible.ts';
import { emptyFilters } from '#lib/url/codec.ts';

describe('analytics/plausible', () => {
	beforeEach(() => {
		resetAnalyticsForTest();
		mockInit.mockReset();
		mockTrack.mockReset();
	});

	it('skips non-production, preview-subdomain, and spoofed hostnames', () => {
		const blocked = [
			'localhost',
			'127.0.0.1',
			'paseo',
			'evfinder-staging.run.app',
			'dev.theevfinder.com',
			'staging.theevfinder.com',
			'www.dev.theevfinder.com',
			'notheevfinder.com',
			''
		];
		for (const hostname of blocked) {
			expect(isTrackableHost(hostname, 'theevfinder.com'), hostname).toBe(false);
			expect(isTrackableHost(hostname, 'www.theevfinder.com'), hostname).toBe(false);
			expect(initAnalytics({ hostname }), hostname).toBe(false);
		}
		expect(isTrackableHost('theevfinder.com', '')).toBe(false);
		expect(isTrackableHost('www.theevfinder.com', 'www.')).toBe(false);
		expect(mockInit).not.toHaveBeenCalled();
	});

	it('initializes once on production apex and www hostnames with expected config', () => {
		expect(isTrackableHost('theevfinder.com', 'www.theevfinder.com')).toBe(true);
		expect(isTrackableHost('www.theevfinder.com', 'www.theevfinder.com')).toBe(true);
		for (const hostname of ['theevfinder.com', 'www.theevfinder.com', 'WWW.THEEVFINDER.COM']) {
			resetAnalyticsForTest();
			mockInit.mockReset();

			expect(initAnalytics({ hostname })).toBe(true);
			expect(initAnalytics({ hostname })).toBe(true);
			expect(mockInit).toHaveBeenCalledTimes(1);
			expect(mockInit).toHaveBeenCalledWith({
				domain: 'theevfinder.com',
				endpoint: 'https://plausible.io/api/event',
				autoCapturePageviews: true,
				outboundLinks: true
			});
		}
	});

	it('allows explicit force initialization on non-production hostnames', () => {
		expect(initAnalytics({ hostname: 'evfinder-staging.run.app', force: true })).toBe(true);
		expect(mockInit).toHaveBeenCalledTimes(1);
		expect(mockInit).toHaveBeenCalledWith({
			domain: 'theevfinder.com',
			endpoint: 'https://plausible.io/api/event',
			autoCapturePageviews: true,
			outboundLinks: true
		});
	});

	it('swallows init errors and keeps tracking disabled', () => {
		mockInit.mockImplementationOnce(() => {
			throw new Error('tracker failed');
		});

		expect(initAnalytics({ hostname: 'theevfinder.com' })).toBe(false);
		expect(initAnalytics({ hostname: 'theevfinder.com' })).toBe(false);
		expect(mockInit).toHaveBeenCalledTimes(1);

		trackView('map');
		expect(mockTrack).not.toHaveBeenCalled();
	});

	it('treats all track helpers as no-ops when analytics is disabled', () => {
		expect(initAnalytics({ hostname: 'localhost' })).toBe(false);

		trackSearch({ models: ['hyundai/ioniq-5'], zip: '90210', radius: 50, view: 'table' });
		trackView('builds');
		trackComparatorOpen(2);

		expect(mockTrack).not.toHaveBeenCalled();
	});

	it('emits expected event names and props when enabled and maps table to compare', () => {
		expect(viewLabel('table')).toBe('compare');
		expect(viewLabel('builds')).toBe('builds');
		expect(viewLabel('map')).toBe('map');
		expect(viewLabel('dealers')).toBe('dealers');

		expect(initAnalytics({ hostname: 'theevfinder.com' })).toBe(true);

		trackSearch({
			models: ['hyundai/ioniq-5', 'mercedes-benz/cla-electric'],
			zip: '90210',
			radius: 50,
			view: 'table'
		});
		expect(mockTrack).toHaveBeenLastCalledWith('Search', {
			props: {
				models: 'hyundai/ioniq-5,mercedes-benz/cla-electric',
				model_count: '2',
				zip: '90210',
				radius: '50',
				view: 'compare'
			}
		});

		for (const [view, expected] of [
			['table', 'View: Compare'],
			['builds', 'View: Builds'],
			['map', 'View: Map'],
			['dealers', 'View: Dealers']
		] as const) {
			trackView(view);
			expect(mockTrack).toHaveBeenLastCalledWith(expected, {});
		}

		trackComparatorOpen(3);
		expect(mockTrack).toHaveBeenLastCalledWith('Comparator Open', {
			props: { count: '3' }
		});
	});

	it('sends a Share goal with the shared target', () => {
		expect(initAnalytics({ hostname: 'theevfinder.com' })).toBe(true);

		trackShare('comparator');
		expect(mockTrack).toHaveBeenLastCalledWith('Share', { props: { target: 'comparator' } });
		trackShare('vehicle');
		expect(mockTrack).toHaveBeenLastCalledWith('Share', { props: { target: 'vehicle' } });
	});

	it('labels every active filter category', () => {
		expect(activeFilterCategories(emptyFilters())).toEqual([]);
		expect(
			activeFilterCategories({
				...emptyFilters(),
				years: [2026],
				maxPrice: 50000,
				belowMsrp: true,
				exteriorColors: ['Atlas White'],
				interiors: ['Black'],
				drivetrains: ['AWD'],
				availability: ['IN_STOCK'],
				trims: ['Limited'],
				dealers: ['D1']
			})
		).toEqual([
			'Model Year',
			'Price',
			'Below MSRP',
			'Exterior Color',
			'Interior Color',
			'Drivetrain',
			'Availability',
			'Trim',
			'Dealer'
		]);
		expect(activeFilterCategories({ ...emptyFilters(), minPrice: 30000 })).toEqual(['Price']);
		expect(activeFilterCategories({ ...emptyFilters(), includeUnspecifiedInterior: true })).toEqual(
			[]
		);
	});

	it('sends a Filter goal only when a category turns on, not for restored filters', () => {
		expect(initAnalytics({ hostname: 'theevfinder.com' })).toBe(true);
		const tracker = createFilterTracker();

		// First observation is the baseline, even if filters are already set.
		tracker.update({ ...emptyFilters(), years: [2025] });
		expect(mockTrack).not.toHaveBeenCalled();

		// Filters restored from a shared URL are not user choices.
		tracker.reset({ ...emptyFilters(), years: [2025], trims: ['SE'] });
		tracker.update({ ...emptyFilters(), years: [2025], trims: ['SE'] });
		expect(mockTrack).not.toHaveBeenCalled();

		// Adding a second value to an active category does not re-send.
		tracker.update({ ...emptyFilters(), years: [2025, 2026], trims: ['SE'] });
		expect(mockTrack).not.toHaveBeenCalled();

		tracker.update({
			...emptyFilters(),
			years: [2025, 2026],
			trims: ['SE'],
			interiors: ['Black'],
			maxPrice: 45000
		});
		expect(mockTrack).toHaveBeenCalledTimes(2);
		expect(mockTrack).toHaveBeenNthCalledWith(1, 'Filter', { props: { category: 'Price' } });
		expect(mockTrack).toHaveBeenNthCalledWith(2, 'Filter', {
			props: { category: 'Interior Color' }
		});

		// Clearing sends nothing; turning a category back on sends again.
		tracker.update(emptyFilters());
		expect(mockTrack).toHaveBeenCalledTimes(2);
		tracker.update({ ...emptyFilters(), interiors: ['Black'] });
		expect(mockTrack).toHaveBeenLastCalledWith('Filter', { props: { category: 'Interior Color' } });
		expect(mockTrack).toHaveBeenCalledTimes(3);
	});

	it('ignores non-positive comparator counts and swallows track exceptions', () => {
		expect(initAnalytics({ hostname: 'www.theevfinder.com' })).toBe(true);

		trackComparatorOpen(0);
		trackComparatorOpen(-2);
		expect(mockTrack).not.toHaveBeenCalled();

		mockTrack.mockImplementation(() => {
			throw new Error('network error');
		});
		expect(() =>
			trackSearch({ models: ['kia/ev6'], zip: '10001', radius: 25, view: 'map' })
		).not.toThrow();
		expect(() => trackView('dealers')).not.toThrow();
		expect(() => trackComparatorOpen(2)).not.toThrow();
	});
});

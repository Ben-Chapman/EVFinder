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
	initAnalytics,
	isTrackableHost,
	resetAnalyticsForTest,
	trackComparatorOpen,
	trackSearch,
	trackViewSwitch,
	viewLabel
} from '#lib/analytics/plausible.ts';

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

		trackViewSwitch('map');
		expect(mockTrack).not.toHaveBeenCalled();
	});

	it('treats all track helpers as no-ops when analytics is disabled', () => {
		expect(initAnalytics({ hostname: 'localhost' })).toBe(false);

		trackSearch({ models: ['hyundai/ioniq-5'], zip: '90210', radius: 50, view: 'table' });
		trackViewSwitch('builds');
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
			['table', 'compare'],
			['builds', 'builds'],
			['map', 'map'],
			['dealers', 'dealers']
		] as const) {
			trackViewSwitch(view);
			expect(mockTrack).toHaveBeenLastCalledWith('View Switch', {
				props: { view: expected }
			});
		}

		trackComparatorOpen(3);
		expect(mockTrack).toHaveBeenLastCalledWith('Comparator Open', {
			props: { count: '3' }
		});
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
		expect(() => trackViewSwitch('dealers')).not.toThrow();
		expect(() => trackComparatorOpen(2)).not.toThrow();
	});
});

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

import { expect, test, type Page } from '@playwright/test';
import { assertZeroHorizontalOverflow, installOfflineRoutes } from './helpers.ts';

const FIXED_BROWSER_TIME = new Date('2026-12-07T15:05:00Z');

const IPAD_PORTRAIT_VIEWPORTS = [
	{ name: '768x1024', width: 768, height: 1024 },
	{ name: '820x1180', width: 820, height: 1180 },
	{ name: '834x1194', width: 834, height: 1194 }
] as const;

async function prepVisualPage(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.clock.install({ time: FIXED_BROWSER_TIME });
	await page.addInitScript((mode) => {
		localStorage.setItem('evf.theme', mode);
		document.documentElement.dataset.theme = mode;
	}, theme);
	await installOfflineRoutes(page);
}

test.describe('iPad portrait CompareTable layout & sticky vehicle column (WebKit touch)', () => {
	for (const vp of IPAD_PORTRAIT_VIEWPORTS) {
		test(`${vp.name}: CompareTable rendered, sticky vehicle column, horizontal container scroll, zero page overflow`, async ({
			page
		}) => {
			await installOfflineRoutes(page);
			await page.setViewportSize({ width: vp.width, height: vp.height });

			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			const table = page.locator('table');
			await expect(table).toBeVisible();
			await expect(table.locator('tbody tr').first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `ipad-portrait-compare@${vp.name}`);

			// Shared compact-table rule: Vehicle column is sticky and stays pinned while extra columns scroll inside .wrap.
			const stickyCheck = await page.evaluate(() => {
				const wrap = document.querySelector('.wrap') as HTMLElement | null;
				const vehicleCell = document.querySelector('tbody td.col-vehicle') as HTMLElement | null;
				const colorCell = document.querySelector('tbody td.col-color') as HTMLElement | null;
				if (!wrap || !vehicleCell || !colorCell) {
					return { ok: false, reason: 'missing elements' };
				}
				const vehiclePos = getComputedStyle(vehicleCell).position;
				const overflowX = getComputedStyle(wrap).overflowX;
				const beforeVehicleLeft = vehicleCell.getBoundingClientRect().left;
				const beforeColorLeft = colorCell.getBoundingClientRect().left;

				wrap.scrollLeft = 200;
				const afterScrollLeft = wrap.scrollLeft;
				const afterVehicleLeft = vehicleCell.getBoundingClientRect().left;
				const afterColorLeft = colorCell.getBoundingClientRect().left;

				return {
					ok: true,
					vehiclePos,
					overflowX,
					canScroll: wrap.scrollWidth > wrap.clientWidth,
					afterScrollLeft,
					vehicleDelta: Math.abs(afterVehicleLeft - beforeVehicleLeft),
					colorShift: beforeColorLeft - afterColorLeft
				};
			});
			expect(stickyCheck.ok).toBe(true);
			expect(stickyCheck.vehiclePos).toBe('sticky');
			expect(stickyCheck.overflowX).toBe('auto');
			expect(stickyCheck.canScroll, `table scrolls inside container @${vp.name}`).toBe(true);
			expect(stickyCheck.afterScrollLeft).toBeGreaterThan(20);
			expect(
				stickyCheck.vehicleDelta,
				`vehicle column stays pinned @${vp.name}`
			).toBeLessThanOrEqual(1);
			expect(stickyCheck.colorShift, `non-sticky column scrolls left @${vp.name}`).toBeGreaterThan(
				20
			);

			// Filters starts closed on tablet portrait and its toggle meets the 44px target height.
			const filtersToggle = page.locator('[data-filters-toggle]');
			await expect(filtersToggle).toHaveAttribute('aria-expanded', 'false');
			const fBox = await filtersToggle.boundingBox();
			expect(fBox?.height ?? 0, `Filters toggle >= 44px @${vp.name}`).toBeGreaterThanOrEqual(44);

			// All 7 column headings (including Drive and far-right VIN) stay strictly single-line at 14px,
			// and VIN renders in its own far-right column at 13px site sans.
			const headerAudit = await page.evaluate(() => {
				const vinEl = document.querySelector(
					'tbody td.col-vin [data-table-vin]'
				) as HTMLElement | null;
				const vehicleVin = document.querySelector('tbody td.col-vehicle [data-table-vin]');
				return {
					headers: [...document.querySelectorAll('thead th .th-label')].map((el) => {
						const cs = getComputedStyle(el);
						return {
							label: el.textContent?.trim() ?? '',
							h: el.getBoundingClientRect().height,
							lh: parseFloat(cs.lineHeight)
						};
					}),
					vinText: vinEl?.textContent?.trim() ?? '',
					vinInVehicle: !!vehicleVin,
					vinH: vinEl ? vinEl.getBoundingClientRect().height : 0,
					vinLh: vinEl ? parseFloat(getComputedStyle(vinEl).lineHeight) : 0
				};
			});
			expect(headerAudit.headers.length).toBe(7);
			expect(headerAudit.headers.map((h) => h.label)).toContain('Drive');
			expect(headerAudit.headers[headerAudit.headers.length - 1].label).toBe('VIN');
			for (const h of headerAudit.headers) {
				expect(
					Math.abs(h.h - h.lh),
					`tablet heading "${h.label}" single-line @${vp.name}`
				).toBeLessThanOrEqual(1.5);
			}
			expect(headerAudit.vinInVehicle).toBe(false);
			expect(headerAudit.vinText).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
			expect(Math.abs(headerAudit.vinH - headerAudit.vinLh)).toBeLessThanOrEqual(2);
		});
	}

	test('iPad portrait visual baseline: Compare view (light, 820x1180)', async ({ page }) => {
		await prepVisualPage(page, 'light');
		await page.setViewportSize({ width: 820, height: 1180 });
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('results-compare-light.png');
	});
});

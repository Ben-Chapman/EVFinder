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
import {
	assertNoFocusZoomAndMinFontSize,
	assertZeroHorizontalOverflow,
	installOfflineRoutes
} from './helpers.ts';

const FIXED_BROWSER_TIME = new Date('2026-12-07T15:05:00Z');

const LANDSCAPE_VIEWPORTS = [
	{ name: '667x375', width: 667, height: 375, expectedBuildCols: 3 },
	{ name: '844x390', width: 844, height: 390, expectedBuildCols: 4 },
	{ name: '932x430', width: 932, height: 430, expectedBuildCols: 4 }
] as const;

async function prepVisualPage(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.clock.install({ time: FIXED_BROWSER_TIME });
	await page.addInitScript((mode) => {
		localStorage.setItem('evf.theme', mode);
		document.documentElement.dataset.theme = mode;
	}, theme);
	await installOfflineRoutes(page);
}

test.describe('Phone landscape layout, sticky CompareTable, 3-4 col Builds, and focus-zoom suite', () => {
	for (const vp of LANDSCAPE_VIEWPORTS) {
		test(`${vp.name}: CompareTable sticky vehicle column, 3-4 col Builds, compact chrome, zero overflow & scale=1`, async ({
			page
		}) => {
			await installOfflineRoutes(page);
			await page.setViewportSize({ width: vp.width, height: vp.height });

			// 1. Compare view switches to CompareTable in phone landscape with compact single-line chrome.
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			const table = page.locator('table');
			await expect(table).toBeVisible();
			await expect(table.locator('tbody tr').first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `landscape-compare@${vp.name}`);

			// Compact sticky header and single-line ModelStrip with no strip thumbnails.
			const chromeMetrics = await page.evaluate(() => {
				const header = document.querySelector('header.summary-bar');
				const strip = document.querySelector('section[aria-label="Selected models"]');
				const visibleThumbs = [
					...document.querySelectorAll('section[aria-label="Selected models"] .strip-thumb')
				].filter(
					(el) => getComputedStyle(el).display !== 'none' && el.getBoundingClientRect().width > 0
				);
				return {
					headerH: header ? Math.round(header.getBoundingClientRect().height) : 999,
					stripH: strip ? Math.round(strip.getBoundingClientRect().height) : 999,
					visibleThumbCount: visibleThumbs.length
				};
			});
			expect(chromeMetrics.headerH, `compact header @${vp.name}`).toBeLessThanOrEqual(44);
			expect(chromeMetrics.stripH, `single-line summary strip @${vp.name}`).toBeLessThanOrEqual(42);
			expect(chromeMetrics.visibleThumbCount, `no strip thumbnails @${vp.name}`).toBe(0);

			// Vehicle column is sticky and stays pinned while extra columns scroll horizontally inside .wrap.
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

				wrap.scrollLeft = 240;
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

			// All 7 column headings (including Drive and far-right VIN) stay strictly single-line,
			// and VIN renders in its own far-right column (never inside Vehicle).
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
					vinInVehicle: !!vehicleVin
				};
			});
			expect(headerAudit.headers.length).toBe(7);
			expect(headerAudit.headers[headerAudit.headers.length - 1].label).toBe('VIN');
			for (const h of headerAudit.headers) {
				expect(
					Math.abs(h.h - h.lh),
					`landscape heading "${h.label}" single-line @${vp.name}`
				).toBeLessThanOrEqual(1.5);
			}
			expect(headerAudit.vinInVehicle).toBe(false);
			expect(headerAudit.vinText).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);

			// Focus-zoom check on visible inputs in Compare view (Sort select) AND Edit search (ZIP + ModelPicker search).
			await assertNoFocusZoomAndMinFontSize(page, `landscape-compare-rail@${vp.name}`);

			await page.getByRole('button', { name: /Edit search:/ }).click();
			const editDialog = page.getByRole('dialog', { name: 'Edit search' });
			await expect(editDialog).toBeVisible();
			await assertZeroHorizontalOverflow(page, `landscape-edit-search@${vp.name}`);
			await assertNoFocusZoomAndMinFontSize(page, `landscape-edit-search@${vp.name}`);

			const pickerTrigger = editDialog.locator('[data-model-picker]');
			if (await pickerTrigger.isVisible()) {
				await pickerTrigger.click();
				const pickerDialog = page.getByRole('dialog', { name: 'Choose 1–5 EVs' });
				await expect(pickerDialog).toBeVisible();
				await expect(page.getByRole('searchbox', { name: 'Search the EV catalog' })).toBeVisible();
				await assertNoFocusZoomAndMinFontSize(page, `landscape-model-picker@${vp.name}`);
				await page.keyboard.press('Escape');
				await expect(pickerDialog).toBeHidden();
			}
			await page.keyboard.press('Escape');
			await expect(editDialog).toBeHidden();

			// 2. Builds view shows 3-4 columns in phone landscape with zero page overflow.
			await page.getByRole('tab', { name: 'Builds' }).click();
			await expect(page).toHaveURL(/view=builds/);
			const buildCards = page.locator('.builds-grid > li');
			await expect(buildCards.first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `landscape-builds@${vp.name}`);

			const firstRowCols = await page.evaluate(() => {
				const cards = [...document.querySelectorAll('.builds-grid > li')];
				if (!cards.length) return 0;
				const topY = Math.round(cards[0].getBoundingClientRect().top);
				return cards.filter((c) => Math.abs(Math.round(c.getBoundingClientRect().top) - topY) <= 4)
					.length;
			});
			expect(firstRowCols, `Builds columns @${vp.name}`).toBe(vp.expectedBuildCols);
			expect(firstRowCols).toBeGreaterThanOrEqual(3);
			expect(firstRowCols).toBeLessThanOrEqual(4);
		});
	}

	test('landscape visual baseline: Compare view (light, 844x390)', async ({ page }) => {
		await prepVisualPage(page, 'light');
		await page.setViewportSize({ width: 844, height: 390 });
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('results-compare-light.png');
	});

	test('landscape visual baseline: Builds view (light, 844x390)', async ({ page }) => {
		await prepVisualPage(page, 'light');
		await page.setViewportSize({ width: 844, height: 390 });
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=builds');
		await expect(page.locator('.builds-grid > li').first()).toBeVisible();
		await expect(page.getByText(/from \d+ vehicles?/i)).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('results-builds-light.png');
	});

	for (const vp of [
		...LANDSCAPE_VIEWPORTS,
		{ name: '768x450', width: 768, height: 450, expectedBuildCols: 3 }
	]) {
		test(`${vp.name}: multi-vehicle landing mosaic rotates cleanly (2, 3, 4B rotated, 5 EVs) above console & grounded footer`, async ({
			page
		}) => {
			await installOfflineRoutes(page);
			await page.setViewportSize({ width: vp.width, height: vp.height });

			const models = [
				'subaru/trailseeker',
				'hyundai/ioniq-5',
				'kia/ev6',
				'audi/etron-gt',
				'rivian/r1s'
			];

			for (const count of [2, 3, 4, 5] as const) {
				await page.goto(`/search?models=${models.slice(0, count).join(',')}`);
				const slices = page.locator('section.stage figure.slice');
				await expect(slices).toHaveCount(count);
				await expect(page.locator('section.stage .mobile-kicker')).toBeVisible();
				await expect(page.locator('section.stage .multi-titles')).toBeHidden();
				await assertZeroHorizontalOverflow(page, `landscape-mosaic-${count}@${vp.name}`);

				const metrics = await page.evaluate(() => {
					const logo = document.querySelector('header a')!.getBoundingClientRect();
					const kicker = document
						.querySelector('section.stage .mobile-kicker')!
						.getBoundingClientRect();
					const media = document.querySelector('section.stage .media')!.getBoundingClientRect();
					const form = document.querySelector('form.console')!.getBoundingClientRect();
					const footer = document.querySelector('footer')!;
					const tiles = [...document.querySelectorAll('section.stage figure.slice')].map((el) => {
						const r = el.getBoundingClientRect();
						const name = el.querySelector('.tile-name')!.getBoundingClientRect();
						return { x: r.x, y: r.y, w: r.width, h: r.height, nameBottom: name.bottom };
					});
					return {
						logoBottom: logo.bottom,
						kickerTop: kicker.top,
						mediaBottom: media.bottom,
						formTop: form.top,
						footerPosition: getComputedStyle(footer).position,
						tiles
					};
				});

				// Kicker clears header logo, hero mosaic sits above SearchConsole, labels clear console, and footer is static.
				expect(metrics.kickerTop).toBeGreaterThanOrEqual(metrics.logoBottom);
				expect(metrics.formTop).toBeGreaterThan(metrics.mediaBottom - 36);
				expect(metrics.footerPosition).toBe('static');
				for (const tile of metrics.tiles) {
					expect(tile.nameBottom).toBeLessThanOrEqual(metrics.formTop + 2);
				}

				const t = metrics.tiles;
				if (count === 2) {
					// Side-by-side 2-up.
					expect(Math.abs(t[0].y - t[1].y)).toBeLessThanOrEqual(2);
					expect(t[1].x).toBeGreaterThan(t[0].x + 200);
				} else if (count === 3) {
					// Rotated 1+2: left hero spans full height + 2 stacked right.
					expect(t[0].h).toBeGreaterThan(t[1].h * 1.6);
					expect(Math.abs(t[1].x - t[2].x)).toBeLessThanOrEqual(2);
					expect(t[2].y).toBeGreaterThan(t[1].y + 80);
				} else if (count === 4) {
					// Option B Rotated: 1 large hero on left + 3 stacked vertically on right.
					expect(t[0].w).toBeGreaterThan(t[1].w * 2.2);
					expect(t[0].h).toBeGreaterThan(t[1].h * 2.4);
					expect(Math.abs(t[1].x - t[2].x)).toBeLessThanOrEqual(2);
					expect(Math.abs(t[2].x - t[3].x)).toBeLessThanOrEqual(2);
					expect(t[1].y).toBeLessThan(t[2].y);
					expect(t[2].y).toBeLessThan(t[3].y);
				} else {
					// 5 EVs: left hero + 2x2 grid on right.
					expect(t[0].h).toBeGreaterThan(t[1].h * 1.6);
					expect(Math.abs(t[1].y - t[2].y)).toBeLessThanOrEqual(2);
					expect(Math.abs(t[3].y - t[4].y)).toBeLessThanOrEqual(2);
					expect(t[3].y).toBeGreaterThan(t[1].y + 80);
					expect(t[2].x).toBeGreaterThan(t[1].x + 80);
				}
			}
		});
	}
});

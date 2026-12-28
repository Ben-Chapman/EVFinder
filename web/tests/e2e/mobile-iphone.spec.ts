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

import { expect, test } from '@playwright/test';
import {
	assertNoFocusZoomAndMinFontSize,
	assertZeroHorizontalOverflow,
	findHorizontalOverflow,
	installOfflineRoutes
} from './helpers.ts';

const IPHONE_WIDTHS = [320, 360, 375, 390, 393, 402, 414, 420, 428, 430] as const;

test.describe('WebKit iPhone mobile fit, overflow & focus-zoom suite', () => {
	test('harness self-test: position:fixed 120vw under overflow-x:clip MUST fail overflow check', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		await page.setViewportSize({ width: 390, height: 844 });
		await page.goto('/');

		await page.evaluate(() => {
			document.documentElement.style.overflowX = 'clip';
			document.body.style.overflowX = 'clip';
			const div = document.createElement('div');
			div.id = 'overflow-self-test-fixed';
			div.style.cssText = 'position:fixed;left:0;top:0;width:120vw;height:24px;z-index:9999;';
			div.textContent = 'overflow sentinel';
			document.body.appendChild(div);
		});

		const result = await findHorizontalOverflow(page);
		expect(result.offenders.length).toBeGreaterThan(0);
		expect(result.offenders.some((o) => o.position === 'fixed' && o.right > result.vw + 0.5)).toBe(
			true
		);
	});

	for (const width of IPHONE_WIDTHS) {
		test(`width ${width}px: zero overflow & no focus zoom across landing, views, sheets, sticker, comparator`, async ({
			page
		}) => {
			await installOfflineRoutes(page);
			await page.setViewportSize({ width, height: 844 });

			// 1. Landing page + focused ZIP input, radius control, and model-picker bottom sheet.
			await page.goto('/');
			await expect(page.getByLabel('ZIP code')).toBeVisible();
			await assertZeroHorizontalOverflow(page, `landing@${width}px`);
			await assertNoFocusZoomAndMinFontSize(page, `landing@${width}px`);
			await page.locator('[data-radius] input[type="radio"]').first().focus();
			await assertZeroHorizontalOverflow(page, `landing-radius-focus@${width}px`);

			await page.locator('[data-model-picker]').click();
			await expect(page.getByRole('dialog')).toBeVisible();
			await assertZeroHorizontalOverflow(page, `model-picker-sheet@${width}px`);
			await assertNoFocusZoomAndMinFontSize(page, `model-picker-sheet@${width}px`);
			await page.keyboard.press('Escape');
			await expect(page.getByRole('dialog')).toBeHidden();

			// 2. Results views (Compare, Builds, Map, Dealers) + Filters sheet + in-search Window Sticker.
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(page.getByRole('button', { name: /Filters/ })).toBeVisible();
			await expect(page.getByRole('button', { name: /Add to Comparator/ }).first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `results-compare@${width}px`);
			await assertNoFocusZoomAndMinFontSize(page, `results-compare@${width}px`);

			// Open in-search Window Sticker on mobile and verify zero horizontal overflow within 100vw.
			await page
				.getByRole('button', { name: /Open details/ })
				.first()
				.click();
			await expect(page.getByRole('dialog')).toBeVisible();
			await expect(page.getByRole('dialog')).toContainText('MSRP');
			await assertZeroHorizontalOverflow(page, `in-search-sticker@${width}px`);
			await page.keyboard.press('Escape');
			await expect(page.getByRole('dialog')).toBeHidden();

			await page.getByRole('tab', { name: 'Builds' }).click();
			await assertZeroHorizontalOverflow(page, `results-builds@${width}px`);

			await page.getByRole('tab', { name: 'Map' }).click();
			await expect(page).toHaveURL(/view=map/);
			await assertZeroHorizontalOverflow(page, `results-map@${width}px`);
			const mapDealersBtn = page.locator('[data-map-dealers-toggle]');
			await expect(mapDealersBtn).toBeVisible();
			await expect(mapDealersBtn).toHaveAttribute('aria-expanded', 'false');
			await mapDealersBtn.click();
			await expect(mapDealersBtn).toHaveAttribute('aria-expanded', 'true');
			await assertZeroHorizontalOverflow(page, `results-map-dealers-open@${width}px`);
			await mapDealersBtn.click();
			await expect(mapDealersBtn).toHaveAttribute('aria-expanded', 'false');

			await page.getByRole('tab', { name: 'Dealers' }).click();
			await assertZeroHorizontalOverflow(page, `results-dealers@${width}px`);

			await page.getByRole('tab', { name: 'Compare' }).click();

			// Open Filters sheet and verify fit + input font sizes + overflow after focus.
			await page.getByRole('button', { name: /Filters/ }).click();
			await expect(page.getByRole('dialog')).toBeVisible();
			await assertZeroHorizontalOverflow(page, `filters-sheet@${width}px`);
			await assertNoFocusZoomAndMinFontSize(page, `filters-sheet@${width}px`);
			await page.keyboard.press('Escape');
			await expect(page.getByRole('dialog')).toBeHidden();

			// 3. Star two vehicles so the fixed floating Comparator bar is visible, then open Comparator modal.
			await page
				.getByRole('button', { name: /Add to Comparator/ })
				.nth(0)
				.click();
			await page
				.getByRole('button', { name: /Add to Comparator/ })
				.nth(1)
				.click();
			const floatingComp = page.locator('button.btn-volt', { hasText: 'Comparator (2)' });
			await expect(floatingComp).toBeVisible();
			await assertZeroHorizontalOverflow(page, `comparator-bar@${width}px`);

			await floatingComp.click();
			await expect(page.getByRole('dialog')).toBeVisible();
			await assertZeroHorizontalOverflow(page, `comparator-modal@${width}px`);
			await page.keyboard.press('Escape');
			await expect(page.getByRole('dialog')).toBeHidden();

			// 4. Open standalone Window Sticker and verify fit within 100vw.
			const ref = 'ioniq-5~2027~CA393';
			await page.goto(`/search?vin=7YAKR4DA8VY083865&make=hyundai&ref=${ref}`);
			await expect(page.getByRole('dialog')).toBeVisible();
			await expect(page.getByRole('dialog')).toContainText('MSRP');
			await assertZeroHorizontalOverflow(page, `standalone-sticker@${width}px`);
		});
	}

	test('multi-vehicle landing mosaic uses varied-square 100% fill (2, 3, 4B, 5 EVs) with zero overflow', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		const models = [
			'subaru/trailseeker',
			'audi/a6-sportback-etron',
			'audi/s6-sportback-etron',
			'audi/etron-gt',
			'audi/rs-etron-gt'
		];

		for (const vp of [
			{ width: 320, height: 844 },
			{ width: 375, height: 667 },
			{ width: 390, height: 844 }
		] as const) {
			const { width, height } = vp;
			await page.setViewportSize({ width, height });

			for (const count of [2, 3, 4, 5] as const) {
				await page.goto(`/search?models=${models.slice(0, count).join(',')}`);
				const slices = page.locator('section.stage figure.slice');
				await expect(slices).toHaveCount(count);
				await expect(page.locator('section.stage .mobile-kicker')).toHaveCount(0);
				await expect(page.locator('section.stage .multi-titles')).toBeHidden();
				await expect(page.locator('section.stage .tile-caption')).toHaveCount(count);
				await assertZeroHorizontalOverflow(page, `portrait-mosaic-${count}@${width}x${height}`);

				const layout = await page.evaluate(() => {
					const form = document.querySelector('form.console')!.getBoundingClientRect();
					const tiles = [...document.querySelectorAll('section.stage figure.slice')].map((el) => {
						const r = el.getBoundingClientRect();
						const name = el.querySelector('.tile-name')!.getBoundingClientRect();
						return { x: r.x, y: r.y, w: r.width, h: r.height, nameBottom: name.bottom };
					});
					return { formTop: form.top, tiles };
				});

				// Every tile's model label clears the floating SearchConsole.
				for (const tile of layout.tiles) {
					expect(tile.nameBottom).toBeLessThanOrEqual(layout.formTop + 2);
				}

				const boxes = layout.tiles;

				if (count === 2) {
					// Stacked 2-up: both span full viewport width, tile 2 below tile 1.
					expect(boxes[0].w).toBeGreaterThan(width - 4);
					expect(boxes[1].w).toBeGreaterThan(width - 4);
					expect(boxes[1].y).toBeGreaterThan(boxes[0].y + 80);
				} else if (count === 3) {
					// 1 full-width hero on top + 2 equal squares side-by-side below.
					expect(boxes[0].w).toBeGreaterThan(width - 4);
					expect(Math.abs(boxes[1].y - boxes[2].y)).toBeLessThanOrEqual(2);
					expect(boxes[1].y).toBeGreaterThan(boxes[0].y + 80);
					expect(boxes[2].x).toBeGreaterThan(boxes[1].x + 80);
				} else if (count === 4) {
					// Option B: 1 full-width hero on top + 3 equal squares side-by-side below.
					expect(boxes[0].w).toBeGreaterThan(width - 4);
					expect(Math.abs(boxes[1].y - boxes[2].y)).toBeLessThanOrEqual(2);
					expect(Math.abs(boxes[2].y - boxes[3].y)).toBeLessThanOrEqual(2);
					expect(boxes[1].y).toBeGreaterThan(boxes[0].y + 100);
					expect(boxes[1].x).toBeLessThan(boxes[2].x);
					expect(boxes[2].x).toBeLessThan(boxes[3].x);
				} else {
					// 5 EVs: 6x7 Mondrian — tile 1 top-left (4x4), tiles 2 & 3 stacked right (2x2), tiles 4 & 5 bottom (3x3).
					expect(boxes[0].w).toBeGreaterThan(boxes[1].w * 1.8);
					expect(Math.abs(boxes[1].x - boxes[2].x)).toBeLessThanOrEqual(2);
					expect(boxes[2].y).toBeGreaterThan(boxes[1].y + 40);
					expect(Math.abs(boxes[3].y - boxes[4].y)).toBeLessThanOrEqual(2);
					expect(boxes[3].y).toBeGreaterThan(boxes[0].y + 100);
					expect(boxes[4].x).toBeGreaterThan(boxes[3].x + 80);
				}
			}
		}
	});

	test('multi-vehicle mosaic animates smoothly between layouts and settles with clean grid styles', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		await page.emulateMedia({ reducedMotion: 'no-preference' });
		await page.setViewportSize({ width: 390, height: 844 });

		const waitForSettled = () =>
			expect
				.poll(() =>
					page.evaluate(() =>
						[...document.querySelectorAll('section.stage figure.slice')].reduce(
							(sum, el) => sum + el.getAnimations().length,
							0
						)
					)
				)
				.toBe(0);

		await page.goto(
			'/search?models=subaru/trailseeker,audi/a6-sportback-etron,audi/s6-sportback-etron,audi/etron-gt'
		);
		await expect(page.locator('section.stage figure.slice')).toHaveCount(4);

		// 1. Add 5th vehicle (4 -> 5): verify animations run and every tile stays inside .media mid-flight.
		await page.locator('[data-model-picker]').click();
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();

		await dialog.getByRole('button', { name: /RS e-tron GT/i }).click();
		const midFlight = await page.evaluate(() => {
			const media = document.querySelector('section.stage .media')!.getBoundingClientRect();
			const tiles = [...document.querySelectorAll('section.stage figure.slice')].map((el) => {
				const r = el.getBoundingClientRect();
				return {
					anims: el.getAnimations().length,
					left: r.left,
					right: r.right,
					top: r.top,
					bottom: r.bottom
				};
			});
			return { media, tiles };
		});
		expect(midFlight.tiles.reduce((sum, t) => sum + t.anims, 0)).toBeGreaterThan(0);
		for (const t of midFlight.tiles) {
			expect(t.left).toBeGreaterThanOrEqual(midFlight.media.left - 2);
			expect(t.right).toBeLessThanOrEqual(midFlight.media.right + 2);
			expect(t.top).toBeGreaterThanOrEqual(midFlight.media.top - 2);
			expect(t.bottom).toBeLessThanOrEqual(midFlight.media.bottom + 2);
		}
		await waitForSettled();

		// 2. Settled removal of tile 1 (5 -> 4): surviving slot 1 promotes to full-width hero cleanly.
		await dialog.getByRole('button', { name: 'Remove Subaru Trailseeker' }).click();
		// Rapid remove -> re-add of a tile mid-exit should clear all pinned exit styles cleanly.
		await dialog.getByRole('button', { name: 'Remove Audi RS e-tron GT performance' }).click();
		await dialog.getByRole('button', { name: /RS e-tron GT/i }).click();
		await dialog.getByRole('button', { name: /Done/i }).click();
		await expect(dialog).toBeHidden();

		await waitForSettled();
		await expect(page.locator('section.stage figure.slice')).toHaveCount(4);
		const settled = await page.evaluate(() =>
			[...document.querySelectorAll('section.stage figure.slice')].map((el) => {
				const h = el as HTMLElement;
				const r = h.getBoundingClientRect();
				return {
					exiting: h.dataset.exiting ?? '',
					inlineCss: h.getAttribute('style') ?? '',
					x: r.x,
					y: r.y,
					w: r.width,
					h: r.height
				};
			})
		);
		for (const tile of settled) {
			expect(tile.exiting).toBe('');
			expect(tile.inlineCss).toBe('');
		}
		// Option B (4 EVs): new tile 1 spans full width above 3 side-by-side squares.
		expect(settled[0].w).toBeGreaterThan(386);
		expect(Math.abs(settled[1].y - settled[2].y)).toBeLessThanOrEqual(2);
		expect(Math.abs(settled[2].y - settled[3].y)).toBeLessThanOrEqual(2);

		// 3. prefers-reduced-motion: reduce suppresses mosaic transition animations.
		await page.emulateMedia({ reducedMotion: 'reduce' });
		await page.locator('[data-model-picker]').click();
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Remove Audi RS e-tron GT performance' }).click();
		const reducedAnims = await page.evaluate(() =>
			[...document.querySelectorAll('section.stage figure.slice')].reduce(
				(sum, el) => sum + el.getAnimations().length,
				0
			)
		);
		expect(reducedAnims).toBe(0);
	});
});

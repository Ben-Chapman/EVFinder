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
});

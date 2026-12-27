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
import { prepVisualPage } from './helpers.ts';

test.describe('Visual regression baselines (Playwright toHaveScreenshot)', () => {
	for (const theme of ['light', 'dark'] as const) {
		test(`landing page (${theme})`, async ({ page }) => {
			await prepVisualPage(page, theme);
			await page.goto('/');
			await expect(page.getByLabel('ZIP code')).toBeVisible();
			await page.evaluate(() => document.fonts.ready);
			await expect(page).toHaveScreenshot(`landing-${theme}.png`);
		});

		test(`IONIQ 5 results compare view (${theme})`, async ({ page }) => {
			await prepVisualPage(page, theme);
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(page.getByRole('button', { name: /Add to Comparator/ }).first()).toBeVisible();
			await page.evaluate(() => document.fonts.ready);
			await expect(page).toHaveScreenshot(`results-compare-${theme}.png`);
		});
	}

	test('IONIQ 5 builds view (light)', async ({ page }) => {
		await prepVisualPage(page, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=builds');
		await expect(page.getByRole('tab', { name: 'Builds' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		await expect(page.getByText(/Group identical builds/i)).toBeVisible();
		await expect(page.getByText(/from \d+ vehicles?/i)).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('results-builds-light.png');
	});

	test('Window Sticker standalone (light)', async ({ page }) => {
		await prepVisualPage(page, 'light');
		const ref = 'ioniq-5~2027~CA393';
		await page.goto(`/search?vin=7YAKR4DA8VY083865&make=hyundai&ref=${ref}`);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('MSRP');
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('window-sticker-light.png');
	});
});

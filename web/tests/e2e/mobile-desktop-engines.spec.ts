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
import { assertZeroHorizontalOverflow, installOfflineRoutes } from './helpers.ts';

const DESKTOP_ENGINE_MOBILE_VIEWPORTS = [
	{ width: 320, height: 568 },
	{ width: 375, height: 667 },
	{ width: 414, height: 896 }
] as const;

test.describe('mobile overflow on desktop engines', () => {
	test('zero horizontal overflow at 320x568, 375x667, and 414x896', async ({ page }) => {
		await installOfflineRoutes(page);
		for (const vp of DESKTOP_ENGINE_MOBILE_VIEWPORTS) {
			await page.setViewportSize(vp);
			await page.goto('/');
			await expect(page.getByLabel('ZIP code')).toBeVisible();
			await assertZeroHorizontalOverflow(page, `landing@${vp.width}x${vp.height}`);

			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(page.getByRole('button', { name: /Add to Comparator/ }).first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `results-compare@${vp.width}x${vp.height}`);

			if (vp.width === 320) {
				await page
					.getByRole('button', { name: /Add to Comparator/ })
					.nth(0)
					.click();
				await page
					.getByRole('button', { name: /Add to Comparator/ })
					.nth(1)
					.click();
				await page.locator('button.btn-volt', { hasText: 'Comparator (2)' }).click();
				await expect(page.getByRole('dialog')).toBeVisible();
				await assertZeroHorizontalOverflow(page, `comparator@${vp.width}x${vp.height}`);
				await page.getByRole('dialog').getByRole('button', { name: 'Clear all' }).click();
			}
		}
	});
});

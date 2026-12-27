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

const IPAD_LANDSCAPE_VIEWPORTS = [
	{ width: 1024, height: 768 },
	{ width: 1180, height: 820 },
	{ width: 1366, height: 1024 }
] as const;

test.describe('iPad landscape Edit search model picker dialog (WebKit touch)', () => {
	test('picker opened from Edit search is centered (±8px) and at least 60% viewport height at 1024x768, 1180x820, and 1366x1024', async ({
		browser,
		browserName
	}) => {
		test.skip(browserName !== 'webkit', 'Runs specifically on WebKit with touch emulation');
		// Four browser contexts and viewport checks share this test's timeout budget.
		test.setTimeout(90_000);

		for (const vp of IPAD_LANDSCAPE_VIEWPORTS) {
			const context = await browser.newContext({ viewport: vp, hasTouch: true });
			try {
				const page = await context.newPage();
				await installOfflineRoutes(page);

				await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
				await expect(page.getByRole('button', { name: /Edit search:/i })).toBeVisible();

				await page.getByRole('button', { name: /Edit search:/i }).tap();
				await expect(page.getByRole('dialog', { name: /Edit search/i })).toBeVisible();

				await page.locator('[data-model-picker]').tap();
				const pickerDialog = page.locator('[data-model-picker-dialog]');
				await expect(pickerDialog).toBeVisible();
				// The selected IONIQ 5 opens the Hyundai pane without a make selection.
				await expect(
					pickerDialog.getByRole('button', { name: /^Hyundai IONIQ 5\b/i }).first()
				).toHaveAttribute('aria-pressed', 'true');
				await expect(pickerDialog.getByRole('button', { name: /IONIQ 5 N/i })).toBeVisible();

				// Wait for pop-in transition to settle before measuring bounding box.
				await page.evaluate(async () => {
					const anims = document
						.getAnimations()
						.filter((a) => Number.isFinite(a.effect?.getComputedTiming().iterations ?? 1));
					await Promise.allSettled(anims.map((a) => a.finished));
				});

				const box = await pickerDialog.boundingBox();
				expect(box, `picker bounding box at ${vp.width}x${vp.height}`).not.toBeNull();
				const b = box!;

				const centerX = b.x + b.width / 2;
				const centerY = b.y + b.height / 2;
				expect(
					Math.abs(centerX - vp.width / 2),
					`horizontal center offset at ${vp.width}x${vp.height}`
				).toBeLessThanOrEqual(8);
				expect(
					Math.abs(centerY - vp.height / 2),
					`vertical center offset at ${vp.width}x${vp.height}`
				).toBeLessThanOrEqual(8);
				expect(
					b.height,
					`height >= 60% of ${vp.height}px at ${vp.width}x${vp.height}`
				).toBeGreaterThanOrEqual(vp.height * 0.6);

				// Both panes scroll internally inside the centered dialog.
				const paneOverflow = await pickerDialog.evaluate((el) => {
					const makes = el.querySelector('ul[aria-label="Makes"]');
					const models = makes?.nextElementSibling as HTMLElement | null;
					return {
						makesOverflowY: makes ? getComputedStyle(makes).overflowY : null,
						modelsOverflowY: models ? getComputedStyle(models).overflowY : null
					};
				});
				expect(paneOverflow.makesOverflowY).toBe('auto');
				expect(paneOverflow.modelsOverflowY).toBe('auto');

				await assertZeroHorizontalOverflow(page, `ipad-picker@${vp.width}x${vp.height}`);

				// Selecting a second model and pressing Done closes only the picker dialog, returning to Edit search.
				// The picker lists one make at a time; IONIQ 5 N lives in the Hyundai pane.
				await pickerDialog
					.getByRole('list', { name: 'Makes' })
					.getByRole('button', { name: /^Hyundai\b/ })
					.tap();
				await pickerDialog.getByRole('button', { name: /IONIQ 5 N/i }).tap();
				await pickerDialog.getByRole('button', { name: 'Done', exact: true }).tap();
				await expect(pickerDialog).toBeHidden();
				await expect(page.getByRole('dialog', { name: /Edit search/i })).toBeVisible();
				await expect(page.locator('[data-model-picker]')).toContainText('2 of 5');
			} finally {
				await context.close();
			}
		}

		// Landing page's own picker stays a popover at >= 768px.
		const landingCtx = await browser.newContext({
			viewport: { width: 1024, height: 768 },
			hasTouch: true
		});
		try {
			const page = await landingCtx.newPage();
			await installOfflineRoutes(page);
			await page.goto('/');
			await page.locator('[data-model-picker]').tap();
			await expect(page.locator('[data-popover-content]')).toBeVisible();
			await expect(page.locator('[data-model-picker-dialog]')).toHaveCount(0);
		} finally {
			await landingCtx.close();
		}
	});
});

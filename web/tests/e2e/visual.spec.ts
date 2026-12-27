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

import { expect, test, type Page, type TestInfo } from '@playwright/test';
import percySnapshot from '@percy/playwright';
import { installOfflineRoutes, openFirstVehicle, resultRows } from './helpers.ts';

const FIXED_BROWSER_TIME = new Date('2026-12-07T15:05:00Z');

async function prepVisualPage(page: Page, theme: 'light' | 'dark'): Promise<void> {
	await page.clock.install({ time: FIXED_BROWSER_TIME });
	// Offline routes (incl. the landing-model pin init script) go first: WebKit bundles init scripts into
	// one, and the theme script below throws before <html> exists, which would skip any script after it.
	await installOfflineRoutes(page);
	await page.addInitScript((mode) => {
		localStorage.setItem('evf.theme', mode);
		document.documentElement.dataset.theme = mode;
	}, theme);
}

/**
 * Captures a Percy DOM snapshot only on the chromium project when Percy is active (via `percy exec`
 * or `PERCY_TOKEN`). Keeps local offline Playwright runs network-free and prevents duplicate uploads
 * from `webkit-iphone` since Percy renders responsive widths and browsers in the cloud.
 */
async function maybePercySnapshot(page: Page, testInfo: TestInfo, name: string): Promise<void> {
	if (testInfo.project.name !== 'chromium') return;
	if (!process.env.PERCY_SERVER_ADDRESS && !process.env.PERCY_TOKEN) return;
	await percySnapshot(page, name);
}

test.describe('Visual regression baselines (Playwright toHaveScreenshot)', () => {
	for (const theme of ['light', 'dark'] as const) {
		test(`landing page (${theme})`, async ({ page }, testInfo) => {
			await prepVisualPage(page, theme);
			await page.goto('/');
			await expect(page.getByLabel('ZIP code')).toBeVisible();
			await page.evaluate(() => document.fonts.ready);
			await expect(page).toHaveScreenshot(`landing-${theme}.png`);
			await maybePercySnapshot(page, testInfo, `Landing (${theme})`);
		});

		test(`IONIQ 5 results compare view (${theme})`, async ({ page }, testInfo) => {
			await prepVisualPage(page, theme);
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(page.getByRole('button', { name: /Add to Comparator/ }).first()).toBeVisible();
			await page.evaluate(() => document.fonts.ready);
			await expect(page).toHaveScreenshot(`results-compare-${theme}.png`);
			await maybePercySnapshot(page, testInfo, `IONIQ 5 Compare (${theme})`);
		});
	}

	test('IONIQ 5 builds view (light)', async ({ page }, testInfo) => {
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
		await maybePercySnapshot(page, testInfo, 'IONIQ 5 Builds Grouped (light)');
	});

	test('Window Sticker standalone (light)', async ({ page }, testInfo) => {
		await prepVisualPage(page, 'light');
		const ref = 'ioniq-5~2027~CA393';
		await page.goto(`/search?vin=7YAKR4DA8VY083865&make=hyundai&ref=${ref}`);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('MSRP');
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('window-sticker-light.png');
		await maybePercySnapshot(page, testInfo, 'Window Sticker Standalone (light)');
	});
});

test.describe('Percy visual snapshots (chromium)', () => {
	test.beforeEach(({}, testInfo) => {
		test.skip(
			testInfo.project.name !== 'chromium',
			'Percy captures responsive widths from chromium DOM snapshots only'
		);
	});

	test('IONIQ 5 builds ungrouped view (light)', async ({ page }, testInfo) => {
		await prepVisualPage(page, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=builds');
		await expect(page.getByRole('tab', { name: 'Builds' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		const groupSwitch = page.getByRole('switch', { name: 'Group identical builds' });
		await expect(groupSwitch).toHaveAttribute('aria-checked', 'true');
		await groupSwitch.click();
		await expect(groupSwitch).toHaveAttribute('aria-checked', 'false');
		await expect(page.getByText(/Every VIN · \d+ vehicles?/i)).toBeVisible();
		await expect(page.getByRole('img', { name: /identical builds$/ })).toHaveCount(0);
		await expect(page.getByRole('button', { name: /Add to Comparator/ }).first()).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await maybePercySnapshot(page, testInfo, 'IONIQ 5 Builds Ungrouped (light)');
	});

	test('Audi Q6 e-tron Window Sticker (light)', async ({ page }, testInfo) => {
		await prepVisualPage(page, 'light');
		await page.goto('/inventory/audi/q6-etron?zip=90210&radius=25&view=table');
		await expect((await resultRows(page)).first()).toBeVisible();
		await openFirstVehicle(page);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('MSRP');
		await expect(dialog.getByRole('heading', { name: 'Options & packages' })).toBeVisible();
		await expect(dialog.getByRole('button', { name: 'Next photo' })).toBeVisible();
		const exteriorChip = dialog.locator('.swatch .chip').first();
		await expect(exteriorChip).toBeVisible();
		await expect(exteriorChip).not.toHaveClass(/\bnone\b/);
		await page.evaluate(() => document.fonts.ready);
		await maybePercySnapshot(page, testInfo, 'Audi Q6 e-tron Window Sticker (light)');
	});

	test('No Inventory empty state (light)', async ({ page }, testInfo) => {
		await prepVisualPage(page, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=00501&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		const radiusGroup = page.getByRole('group', { name: 'Search radius in miles' });
		await expect(radiusGroup.getByRole('button', { name: '25', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '50', exact: true })).toBeEnabled();
		await expect(radiusGroup.getByRole('button', { name: '100', exact: true })).toBeEnabled();
		await expect(radiusGroup.getByRole('button', { name: '250', exact: true })).toBeEnabled();
		await page.evaluate(() => document.fonts.ready);
		await maybePercySnapshot(page, testInfo, 'No Inventory Empty State (light)');
	});
});

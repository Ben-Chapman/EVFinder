import { expect, test } from '@playwright/test';
import { installOfflineRoutes } from './helpers.ts';

const FIXED_BROWSER_TIME = new Date('2026-12-07T15:05:00Z');

async function prepVisualPage(
	page: import('@playwright/test').Page,
	theme: 'light' | 'dark'
): Promise<void> {
	await page.clock.install({ time: FIXED_BROWSER_TIME });
	// Offline routes (incl. the landing-model pin init script) go first: WebKit bundles init scripts into
	// one, and the theme script below throws before <html> exists, which would skip any script after it.
	await installOfflineRoutes(page);
	await page.addInitScript((mode) => {
		localStorage.setItem('evf.theme', mode);
		document.documentElement.dataset.theme = mode;
	}, theme);
}

test.describe('Visual regression baselines (TST-006, Playwright toHaveScreenshot)', () => {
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
		await expect(page.getByRole('tab', { name: 'Builds' })).toHaveAttribute('aria-selected', 'true');
		await expect(page.getByText(/Group identical builds/i)).toBeVisible();
		await expect(page.getByText(/from \d+ vehicles?/i)).toBeVisible();
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('results-builds-light.png');
	});

	test('Window Sticker standalone (light)', async ({ page }) => {
		await prepVisualPage(page, 'light');
		const ref = Buffer.from(JSON.stringify({ m: 'ioniq-5', y: 2027, dc: 'CA393' })).toString('base64url');
		await page.goto(`/search?vin=7YAKR4DA8VY083865&make=hyundai&ref=${ref}`);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('MSRP');
		await page.evaluate(() => document.fonts.ready);
		await expect(page).toHaveScreenshot('window-sticker-light.png');
	});
});

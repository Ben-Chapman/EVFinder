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
	assertZeroHorizontalOverflow,
	chooseModelOnLanding,
	installOfflineRoutes,
	isWideLayout,
	openFirstVehicle,
	resultRows
} from './helpers.ts';

/**
 * Rivian E2E journeys (EVFinder's first MANUFACTURER_DIRECT + VIN-less configId make)
 * on the offline fixture server:
 * - Picker lists Rivian alphabetically between Nissan and Subaru with R1S & R1T (R2 hidden)
 * - R1S search at 90210 -> cap notice ("First 30"), direct seller labels, Builds, Dealers, Map, Window Sticker
 * - Standalone configId link, disabled R2 notice (0 API calls), and NO_DC 99701 empty state
 * - Cross-shopping Rivian R1S + Hyundai IONIQ 5: mixed VIN/ID table, map +direct badge, Comparator
 */

const RIVIAN_IMAGE_HOST = 'media.rivian.com';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', RIVIAN_IMAGE_HOST];
const DETAIL_ID = '945da45599a047cbd4a0c7144fa2b497';
const EXPECTED_MODELS = ['R1S', 'R1T'] as const;

test.describe('Rivian core E2E journeys', () => {
	test('picker lists Rivian with R1S & R1T -> R1S search -> Compare, Builds, Dealers, Map, and Window Sticker', async ({
		page
	}) => {
		const externalHosts = await installOfflineRoutes(page);

		const consoleErrors: string[] = [];
		const pageErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});
		page.on('pageerror', (err) => pageErrors.push(err.message));
		await page.addInitScript(() => {
			(window as unknown as { __cspViolations: string[] }).__cspViolations = [];
			document.addEventListener('securitypolicyviolation', (ev) => {
				(window as unknown as { __cspViolations: string[] }).__cspViolations.push(
					`${ev.violatedDirective}:${ev.blockedURI}`
				);
			});
		});

		const inventoryRequests: string[] = [];
		const externalUrls: string[] = [];
		page.on('request', (req) => {
			const url = req.url();
			if (url.includes('/api/v1/inventory/')) inventoryRequests.push(url);
			if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)) externalUrls.push(url);
		});

		// 1. Picker: Rivian sorts alphabetically between Nissan and Subaru, showing R1S & R1T only (R2 hidden).
		await page.goto('/');
		await page.locator('[data-model-picker]').click();
		const isDesktop = (page.viewportSize()?.width ?? 0) >= 768;
		if (isDesktop) {
			const makesRail = page.locator('ul[aria-label="Makes"]');
			await expect(makesRail).toBeVisible();
			const makeNames = (await makesRail.locator('button').allInnerTexts()).map((t) =>
				t.replace(/\d+$/, '').trim()
			);
			const rivianIdx = makeNames.indexOf('Rivian');
			expect(rivianIdx).toBeGreaterThan(makeNames.indexOf('Nissan'));
			expect(rivianIdx).toBeLessThan(makeNames.indexOf('Subaru'));

			await makesRail.getByRole('button', { name: /^Rivian/ }).click();
			const modelsPane = page.locator('ul[aria-label="Makes"] + div');
			await expect(modelsPane.locator('button[aria-pressed]')).toHaveCount(2);
			for (const modelName of EXPECTED_MODELS) {
				await expect(modelsPane).toContainText(modelName);
			}
			await expect(modelsPane).not.toContainText('R2');
		} else {
			const sheet = page.getByRole('dialog');
			await expect(sheet).toBeVisible();
			const pickerSearch = sheet.getByPlaceholder(/Search \d+ EVs by make or model/);
			await pickerSearch.fill('Rivian');
			await expect(sheet.locator('button[aria-pressed]')).toHaveCount(2);
			await expect(sheet).not.toContainText('R2');
			await pickerSearch.fill('');
		}
		await page.getByRole('button', { name: /^Done/ }).click();

		// 2. Select R1S and search 90210.
		await chooseModelOnLanding(page, 'R1S', /^Rivian R1S/);
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/rivian\/r1s\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/Rivian R1S Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBe(30);
		expect(inventoryRequests.length).toBe(1);

		// Cap notice opens as a floating toast with "First 30" (not distance-ordered "Nearest")
		// and can be dismissed and reopened via the (i) toggle next to the vehicle count.
		const capToast = page.locator('[data-cap-toast]');
		const capNotice = capToast.locator('[data-warning-code="UPSTREAM_WINDOW_CAP"]');
		await expect(capNotice).toBeVisible();
		await expect(capNotice).toContainText(/First 30/i);
		await expect(capNotice).not.toContainText(/Nearest/i);

		await capToast.getByRole('button', { name: 'Dismiss notice' }).click();
		await expect(capToast).toBeHidden();

		const capToggle = page.locator('[data-cap-info-toggle]:visible');
		await expect(capToggle).toBeVisible();
		await capToggle.click();
		await expect(capNotice).toBeVisible();
		await page.keyboard.press('Escape');
		await expect(capToast).toBeHidden();

		// Direct seller rendering and zero horizontal overflow on Compare.
		await expect(rows.first()).toContainText('Rivian Direct');
		if (await isWideLayout(page)) {
			const headers = await page.locator('thead th').allInnerTexts();
			expect(headers.some((h) => h.includes('Seller'))).toBe(true);
			expect(headers.some((h) => h.includes('Listing ID'))).toBe(true);
			await expect(rows.first()).toContainText('Direct delivery');
			await expect(rows.first()).not.toContainText('N/A');
		}
		await assertZeroHorizontalOverflow(page, 'rivian-compare');

		// 3. Builds view: hotlinked renders from media.rivian.com.
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${RIVIAN_IMAGE_HOST}/`));

		// 4. Dealers view: single Rivian Direct card, no Directions link.
		await page.getByRole('tab', { name: 'Dealers' }).click();
		await expect(page).toHaveURL(/view=dealers/);
		await expect(page.getByRole('heading', { name: 'Rivian Direct' })).toBeVisible();
		await expect(page.getByText('Direct delivery to 90210')).toBeVisible();
		await expect(page.getByRole('link', { name: /Directions/ })).toHaveCount(0);

		// 5. Map view: direct-delivery toolbar copy, no dealer pins, no overlapping dealer-pin legend.
		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page).toHaveURL(/view=map/);
		await expect(page.locator('[data-map-toolbar]')).toContainText('Direct delivery to 90210');
		await expect(page.locator('button.evf-pin')).toHaveCount(0);
		await expect(page.locator('[data-map-direct-notice]')).toBeVisible();
		await expect(page.getByRole('region', { name: 'Map legend' })).toHaveCount(0);

		// 6. Compare -> open Window Sticker for the first vehicle.
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		if (await isWideLayout(page)) {
			await page
				.locator('tbody tr')
				.first()
				.getByRole('button', { name: /^\d{4} R1S/ })
				.first()
				.click();
		} else {
			await openFirstVehicle(page);
		}
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(page).toHaveURL(/[?&]vin=[0-9a-f]{32}/);
		const firstId = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstId).toMatch(/^[0-9a-f]{32}$/);
		await expect(dialog).toContainText('Listing ID');
		await expect(dialog).toContainText('VIN assigned after order');
		await expect(dialog).toContainText('Rivian Direct');

		const onlineBtn = dialog.getByRole('link', { name: /Online purchase/ });
		await expect(onlineBtn).toBeVisible();
		await expect(onlineBtn).toHaveAttribute(
			'href',
			`https://rivian.com/configurations/inventory/new/${firstId}/build`
		);

		const heroImg = dialog.locator('.media.hero img.render').first();
		await expect(heroImg).toBeVisible();
		await expect(heroImg).toHaveAttribute('src', new RegExp(`^https://${RIVIAN_IMAGE_HOST}/`));

		await page.keyboard.press('Escape');
		await expect(dialog).toBeHidden();

		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`Rivian journey: unexpected third-party host ${host}`
			).toBe(true);
		}
		expect(
			await page.evaluate(
				() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? []
			)
		).toEqual([]);
		expect(pageErrors).toEqual([]);
		expect(consoleErrors).toEqual([]);
	});

	test('standalone configId link, disabled R2 notice, and NO_DC 99701 empty state', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		const inventoryRequests: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
		});

		// 1. Standalone configId link resolves with 0 inventory search requests.
		await page.goto(`/search?vin=${DETAIL_ID}&make=rivian`);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('R1S');
		await expect(dialog).toContainText('Listing ID');
		await expect(dialog.getByRole('link', { name: /Online purchase/ })).toHaveAttribute(
			'href',
			`https://rivian.com/configurations/inventory/new/${DETAIL_ID}/build`
		);
		await expect(dialog.locator('.media.hero img.render').first()).toHaveAttribute(
			'src',
			new RegExp(`^https://${RIVIAN_IMAGE_HOST}/`)
		);
		expect(inventoryRequests).toEqual([]);

		// 2. Disabled R2 page shows catalog notice with 0 inventory search requests.
		await page.goto('/inventory/rivian/r2?zip=90210&radius=25');
		await expect(
			page.getByRole('heading', { name: /Not yet listed in Rivian Shop inventory/i })
		).toBeVisible();
		await expect(page.locator('a[href="https://rivian.com/r2"]')).toBeVisible();
		expect(inventoryRequests).toEqual([]);

		// 3. Out-of-delivery-area ZIP 99701 (NO_DC) shows direct-delivery empty state without radius buttons.
		await page.goto('/inventory/rivian/r1s?zip=99701&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		await expect(page.getByText(/available for delivery to 99701/i)).toBeVisible();
		await expect(page.getByRole('button', { name: 'Edit search', exact: true })).toBeVisible();
		await expect(page.getByRole('radiogroup', { name: 'Search radius in miles' })).toHaveCount(0);

		expect(consoleErrors).toEqual([]);
	});

	test('cross-shopping Rivian R1S + Hyundai IONIQ 5 blends direct and dealer listings across Compare, Map, and Comparator', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		const pageErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});
		page.on('pageerror', (err) => pageErrors.push(err.message));

		await page.goto('/search?models=rivian/r1s,hyundai/ioniq-5&zip=90210&radius=25&view=table');
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(30);

		if (await isWideLayout(page)) {
			const headers = await page.locator('thead th').allInnerTexts();
			expect(headers.some((h) => h.includes('Dealer · Distance'))).toBe(true);
			expect(headers.some((h) => h.includes('VIN / ID'))).toBe(true);
		}
		await assertZeroHorizontalOverflow(page, 'rivian-hyundai-mixed-compare');

		// Star one Hyundai and one Rivian and open the side-by-side Comparator.
		const hyundaiRow = rows.filter({ hasText: 'IONIQ 5' }).first();
		const rivianRow = rows.filter({ hasText: 'R1S' }).first();
		await hyundaiRow.getByRole('button', { name: /Add to Comparator/i }).click();
		await rivianRow.getByRole('button', { name: /Add to Comparator/i }).click();

		await page
			.getByRole('button', { name: /Comparator \(2\)/i })
			.first()
			.click();
		const comparator = page.getByRole('dialog');
		await expect(comparator).toBeVisible();
		await expect(comparator).toContainText('Compare 2 of 5 vehicles');
		await expect(comparator).toContainText('Rivian Direct');
		await expect(comparator).toContainText('Direct delivery');
		await expect(comparator).toContainText('IONIQ 5');
		await expect(comparator).toContainText('VIN / ID');
		await page.keyboard.press('Escape');
		await expect(comparator).toBeHidden();

		// Map view shows dealer pins alongside "+30 direct" count and direct-delivery legend pill.
		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page).toHaveURL(/view=map/);
		await expect(page.locator('[data-map-toolbar]')).toContainText('+30 direct');
		await expect(page.locator('[data-map-direct-pill]')).toBeVisible();

		// New search removing IONIQ 5 keeps the starred R1S in Comparator, drops IONIQ 5,
		// and groups both Rivian cap notices with "(per model)".
		await page.goto('/search?models=rivian/r1s,rivian/r1t&zip=90210&radius=25&view=table');
		const r1sRows = await resultRows(page);
		await expect(r1sRows.first()).toBeVisible();
		const groupedToast = page.locator('[data-cap-toast]');
		await expect(groupedToast).toBeVisible();
		await expect(groupedToast).toContainText('Rivian R1S, R1T:');
		await expect(groupedToast).toContainText('(per model)');
		await groupedToast.getByRole('button', { name: 'Dismiss notice' }).click();
		await expect(groupedToast).toBeHidden();

		const keptBtn = page.getByRole('button', { name: /Comparator \(1\)/i }).first();
		await expect(keptBtn).toBeVisible();
		await keptBtn.click();
		const prunedDialog = page.getByRole('dialog');
		await expect(prunedDialog).toContainText('R1S');
		await expect(prunedDialog).not.toContainText('IONIQ 5');
		await page.keyboard.press('Escape');
		await expect(prunedDialog).toBeHidden();

		// New search removing R1S and R1T empties the Comparator and notifies the shopper.
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect((await resultRows(page)).first()).toBeVisible();
		await expect(page.getByRole('button', { name: /Comparator \(/i })).toHaveCount(0);
		expect(page.url()).not.toContain('pins=');

		expect(pageErrors).toEqual([]);
		expect(consoleErrors).toEqual([]);
	});
});

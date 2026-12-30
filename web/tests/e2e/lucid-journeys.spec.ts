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
 * Lucid E2E journeys (EVFinder's first MANUFACTURER_DIRECT make with Delivery Center/Studio pins +
 * non-public storage-yard HUBs + real 17-char VINs) on the offline fixture server:
 * - Picker lists Lucid alphabetically between Kia and Mercedes-Benz with Air & Gravity (Cosmos/Earth hidden)
 * - Air search at 90210 (25 mi): 1 local Delivery Center pin (Torrance) + 11 delivered HUB/far-center cars,
 *   zero leaked yard names, "Located in <City>, <ST>" copy, Builds, Dealers, Map, Window Sticker
 * - Long-range Alaska search (99701, 25 mi): 8 Seattle HUB cars preserved under Lucid Direct
 * - Disabled Cosmos & Earth catalog notices (0 API calls)
 * - Mixed searches: Lucid + Rivian (combined direct delivery pill + VIN/ID) and Lucid + Hyundai (tight LA framing)
 */

const LUCID_IMAGE_HOST = 'renderchain.lucidmotors.com';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', LUCID_IMAGE_HOST];
const EXPECTED_MODELS = ['Air', 'Gravity'] as const;
const FORBIDDEN_YARD_TOKENS = [
	'Anza Parking Storage',
	'Vroom&Board',
	'St John Storage',
	'Pier 80 Storage',
	'Holgate Storage'
];

test.describe('Lucid core E2E journeys', () => {
	test('picker lists Lucid with Air & Gravity -> Air search -> Compare, Builds, Dealers, Map, and Window Sticker', async ({
		page,
		browserName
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
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
		});

		// 1. Picker: Lucid sorts alphabetically between Kia and Mercedes-Benz, showing Air & Gravity only.
		await page.goto('/');
		await page.locator('[data-model-picker]').click();
		const isDesktop = (page.viewportSize()?.width ?? 0) >= 768;
		if (isDesktop) {
			const makesRail = page.locator('ul[aria-label="Makes"]');
			await expect(makesRail).toBeVisible();
			const makeNames = (await makesRail.locator('button').allInnerTexts()).map((t) =>
				t.replace(/\d+$/, '').trim()
			);
			const lucidIdx = makeNames.indexOf('Lucid');
			expect(lucidIdx).toBeGreaterThan(makeNames.indexOf('Kia'));
			expect(lucidIdx).toBeLessThan(makeNames.indexOf('Mercedes-Benz'));

			await makesRail.getByRole('button', { name: /^Lucid/ }).click();
			const modelsPane = page.locator('ul[aria-label="Makes"] + div');
			await expect(modelsPane.locator('button[aria-pressed]')).toHaveCount(2);
			for (const modelName of EXPECTED_MODELS) {
				await expect(modelsPane).toContainText(modelName);
			}
			await expect(modelsPane).not.toContainText('Cosmos');
			await expect(modelsPane).not.toContainText('Earth');
		} else {
			const sheet = page.getByRole('dialog');
			await expect(sheet).toBeVisible();
			const pickerSearch = sheet.getByPlaceholder(/Search \d+ EVs by make or model/);
			await pickerSearch.fill('Lucid');
			await expect(sheet.locator('button[aria-pressed]')).toHaveCount(2);
			await expect(sheet).not.toContainText('Cosmos');
			await expect(sheet).not.toContainText('Earth');
			await pickerSearch.fill('');
		}
		await page.getByRole('button', { name: /^Done/ }).click();

		// 2. Select Air and search 90210 at 25 mi.
		await chooseModelOnLanding(page, 'Air', /^Lucid Air/);
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/lucid\/air\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/Lucid Air Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		// All 12 recorded Air vehicles survive 25-mi search (1 local Delivery Center + 11 regional/HUB).
		expect(await rows.count()).toBe(12);
		expect(inventoryRequests.length).toBe(1);

		// Verify local Delivery Center row + delivered HUB row and zero yard leaks.
		const wide = await isWideLayout(page);
		const bodyText = await page.locator('body').innerText();
		for (const forbidden of FORBIDDEN_YARD_TOKENS) {
			expect(bodyText).not.toContain(forbidden);
		}
		expect(bodyText).toContain('Lucid Torrance');
		expect(bodyText).toContain(wide ? 'Located in Burlingame, CA' : 'Burlingame, CA');

		if (wide) {
			const headers = await page.locator('thead th').allInnerTexts();
			expect(headers.some((h) => h.includes('Location · Distance'))).toBe(true);
			expect(headers.some((h) => h.includes('VIN'))).toBe(true);
		}
		await assertZeroHorizontalOverflow(page, 'lucid-compare');

		// 3. Builds view: hotlinked WebP renders from renderchain.lucidmotors.com.
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${LUCID_IMAGE_HOST}/`));

		// 4. Dealers view: Lucid Torrance card (with address + Directions) + Lucid Direct card (no Directions).
		await page.getByRole('tab', { name: 'Dealers' }).click();
		await expect(page).toHaveURL(/view=dealers/);
		await expect(page.getByRole('heading', { name: 'Lucid Torrance' })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Lucid Direct' })).toBeVisible();
		await expect(page.getByRole('link', { name: /Directions/ })).toHaveCount(1);

		// 5. Map view: 1 local pill pin (Torrance) + unpinned direct delivery pill (+11 direct).
		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page).toHaveURL(/view=map/);
		if (browserName !== 'firefox') {
			const pins = page.locator('button.evf-pin[data-direct-pin]');
			await expect(pins).toHaveCount(1);
		}
		const directPill = page.locator('[data-map-direct-pill]');
		await expect(directPill).toBeVisible();
		await expect(directPill).toContainText(/\+11 direct/i);
		await expect(page.locator('[data-map-toolbar]')).toContainText('1 delivery center');

		// Clicking the direct delivery pill focuses only the 11 delivered cars (not Torrance)
		// and renders "via Lucid Direct" + compact "<City>, <ST>" rather than raw "Lucid Delivery Hub".
		await directPill.click();
		await expect(page.locator('[data-map-view]')).toContainText('11 vehicles via Lucid Direct');
		await expect(page.locator('[data-map-view]')).toContainText('Burlingame, CA');
		await expect(page.locator('[data-map-view]')).not.toContainText('Lucid Delivery Hub');
		await expect(page.locator('[data-map-view]')).not.toContainText('Anza Parking Storage');
		await page.getByRole('button', { name: 'All dealers' }).click();

		// 6. Compare -> open Window Sticker for local Torrance VIN and verify Delivery Center details.
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		if (await isWideLayout(page)) {
			await page
				.locator('tbody tr', { hasText: 'Lucid Torrance' })
				.first()
				.getByRole('button', { name: /^\d{4} Air/ })
				.first()
				.click();
		} else {
			await openFirstVehicle(page);
		}
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('50EA1PGA7VA027833');
		await expect(dialog).toContainText('Lucid Torrance');
		await expect(dialog.getByRole('link', { name: /Online purchase/ })).toHaveAttribute(
			'href',
			/^https:\/\/lucidmotors\.com\/inventory-vehicle\?UUID=/
		);
		await expect(dialog.getByRole('link', { name: /Directions/ })).toBeVisible();
		await expect(dialog.locator('.media.hero img.render').first()).toHaveAttribute(
			'src',
			new RegExp(`^https://${LUCID_IMAGE_HOST}/`)
		);
		await page.keyboard.press('Escape');
		await expect(dialog).toBeHidden();

		// Open a storage-yard HUB VIN (Burlingame) -> must NOT show street address or Directions.
		if (await isWideLayout(page)) {
			await page
				.locator('tbody tr', { hasText: 'Located in Burlingame, CA' })
				.first()
				.getByRole('button', { name: /^\d{4} Air/ })
				.first()
				.click();
			const hubDialog = page.getByRole('dialog');
			await expect(hubDialog).toBeVisible();
			await expect(hubDialog).toContainText('Located in Burlingame, CA');
			await expect(hubDialog).not.toContainText('Anza Parking Storage');
			await expect(hubDialog).not.toContainText('615 Airport');
			await expect(hubDialog.getByRole('link', { name: /Directions/ })).toHaveCount(0);
			await page.keyboard.press('Escape');
			await expect(hubDialog).toBeHidden();
		}

		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`Lucid journey: unexpected third-party host ${host}`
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

	test('long-range Alaska delivery (99701) and disabled Cosmos/Earth teaser notices', async ({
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

		// 1. Disabled Cosmos & Earth pages show catalog notices with 0 inventory API calls.
		await page.goto('/inventory/lucid/cosmos?zip=90210&radius=25');
		await expect(
			page.getByRole('heading', { name: /Not yet available in Lucid inventory/i })
		).toBeVisible();
		await expect(page.getByText(/The Lucid Cosmos midsize SUV/i)).toBeVisible();

		await page.goto('/inventory/lucid/earth?zip=90210&radius=25');
		await expect(
			page.getByRole('heading', { name: /Not yet available in Lucid inventory/i })
		).toBeVisible();
		await expect(page.getByText(/The Lucid Earth midsize SUV/i)).toBeVisible();
		expect(inventoryRequests).toEqual([]);

		// 2. Fairbanks AK (99701, 25 mi): 8 Seattle HUB vehicles preserved under Lucid Direct.
		await page.goto('/inventory/lucid/air?zip=99701&radius=25&view=table');
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBe(8);
		const akWide = await isWideLayout(page);
		const akText = await page.locator('body').innerText();
		expect(akText).toContain(akWide ? 'Located in Seattle, WA' : 'Seattle, WA');
		expect(akText).not.toContain('Holgate Storage');

		// Map shows direct-delivery-only mode (0 pins) with Seattle vehicles accessible.
		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page.locator('button.evf-pin')).toHaveCount(0);
		await expect(page.locator('[data-map-toolbar]')).toContainText('Direct delivery to 99701');
		expect(consoleErrors).toEqual([]);
	});

	test('mixed searches: Lucid + Rivian and Lucid + Hyundai keep local framing and clean grouping', async ({
		page,
		browserName
	}) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		const pageErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});
		page.on('pageerror', (err) => pageErrors.push(err.message));

		// 1. Lucid Air + Rivian R1S at 90210 (25 mi): mixed VIN/ID table + 1 Lucid pin + combined direct pill.
		await page.goto('/search?models=lucid/air,rivian/r1s&zip=90210&radius=25&view=table');
		const mixedDirectRows = await resultRows(page);
		await expect(mixedDirectRows.first()).toBeVisible();
		expect(await mixedDirectRows.count()).toBe(42);
		if (await isWideLayout(page)) {
			const headers = await page.locator('thead th').allInnerTexts();
			expect(headers.some((h) => h.includes('Location · Distance'))).toBe(true);
			expect(headers.some((h) => h.includes('VIN / ID'))).toBe(true);
		}
		await page.getByRole('tab', { name: 'Map' }).click();
		if (browserName !== 'firefox') {
			await expect(page.locator('button.evf-pin[data-direct-pin]')).toHaveCount(1);
		}
		await expect(page.locator('[data-map-toolbar]')).toContainText('1 delivery center');
		await expect(page.locator('[data-map-direct-pill]')).toBeVisible();
		await expect(page.locator('[data-map-direct-pill]')).toContainText(/\+41 direct/i);

		// 2. Lucid Air + Hyundai IONIQ 5 at 90210 (25 mi): Hyundai dealers + 1 local Lucid pin + 11 direct.
		await page.goto('/search?models=lucid/air,hyundai/ioniq-5&zip=90210&radius=25&view=map');
		if (browserName !== 'firefox') {
			await expect(page.locator('button.evf-pin[data-direct-pin]')).toHaveCount(1);
		}
		await expect(page.locator('[data-map-toolbar]')).toContainText('+11 direct');
		await expect(page.locator('[data-map-direct-pill]')).toBeVisible();
		await assertZeroHorizontalOverflow(page, 'lucid-hyundai-mixed-map');

		expect(pageErrors).toEqual([]);
		expect(consoleErrors).toEqual([]);
	});
});

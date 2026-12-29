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
	chooseModelOnLanding,
	installOfflineRoutes,
	openFirstVehicle,
	resultRows
} from './helpers.ts';

/**
 * Mercedes-Benz E2E journeys on the offline fixture server:
 * - Picker lists Mercedes-Benz alphabetically with all 11 passenger + Maybach BEVs
 * - CLA Electric search at 90210 -> paginated rows, swatches, MSRP disclaimer, Builds, exact Map pins
 * - Window Sticker for W1KFJ1DB4VJ094870 (packages/options, dealer details, VDP link, IRIS render)
 * - Standalone VIN-only links with explicit `make=mercedes-benz` and bare WMI (`W1K`) auto-resolution
 * - Empty search at 99701 renders the clean no-inventory empty state
 */

const MB_IMAGE_HOST = 'media.oneweb.mercedes-benz.com';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', MB_IMAGE_HOST];
const CLA_DETAIL_VIN = 'W1KFJ1DB4VJ094870';
const MB_DISCLAIMER_FRAGMENT = "Manufacturer's Suggested Retail Price ('MSRP')";

const EXPECTED_MB_MODELS = [
	'CLA Electric',
	'EQB SUV',
	'GLB Electric',
	'GLC Electric',
	'EQE Sedan',
	'EQE SUV',
	'EQS Sedan',
	'EQS SUV',
	'Mercedes-Maybach EQS SUV',
	'G 580 with EQ Technology',
	'AMG GT 4-Door Electric'
] as const;

test.describe('Mercedes-Benz core E2E journeys', () => {
	test('picker lists Mercedes-Benz alphabetically with 11 models -> CLA Electric search -> Builds, Map, swatches, disclaimer, and Window Sticker', async ({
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
		const externalUrls: string[] = [];
		page.on('request', (req) => {
			const url = req.url();
			if (url.includes('/api/v1/inventory/')) inventoryRequests.push(url);
			if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)) externalUrls.push(url);
		});

		// 1. Verify picker lists Mercedes-Benz alphabetically between Kia and Volkswagen with all 11 models.
		await page.goto('/');
		await expect(page).toHaveTitle('The EV Finder | Find Your New Electric Vehicle');
		const pickerTrigger = page.locator('[data-model-picker]');
		await pickerTrigger.click();

		const isDesktop = (page.viewportSize()?.width ?? 0) >= 768;
		if (isDesktop) {
			const makesRail = page.locator('ul[aria-label="Makes"]');
			await expect(makesRail).toBeVisible();
			const makeNames = (await makesRail.locator('button').allInnerTexts()).map((t) =>
				t.replace(/\d+$/, '').trim()
			);
			const kiaIdx = makeNames.indexOf('Kia');
			const mbIdx = makeNames.indexOf('Mercedes-Benz');
			const vwIdx = makeNames.indexOf('Volkswagen');
			expect(kiaIdx).toBeGreaterThanOrEqual(0);
			expect(mbIdx).toBeGreaterThan(kiaIdx);
			expect(vwIdx).toBeGreaterThan(mbIdx);

			await makesRail.getByRole('button', { name: /^Mercedes-Benz/ }).click();
			const modelsPane = page.locator('ul[aria-label="Makes"] + div');
			const mbButtons = modelsPane.locator('button[aria-pressed]');
			await expect(mbButtons).toHaveCount(11);
			for (const modelName of EXPECTED_MB_MODELS) {
				await expect(modelsPane).toContainText(modelName);
			}
		} else {
			const sheet = page.getByRole('dialog');
			await expect(sheet).toBeVisible();
			const headings = (await sheet.locator('h3, h4, .make-h').allInnerTexts()).map((t) =>
				t.trim()
			);
			const kiaIdx = headings.findIndex((h) => /^Kia\b/.test(h));
			const mbIdx = headings.findIndex((h) => /^Mercedes-Benz\b/.test(h));
			const vwIdx = headings.findIndex((h) => /^Volkswagen\b/.test(h));
			if (kiaIdx >= 0 && vwIdx >= 0) {
				expect(mbIdx).toBeGreaterThan(kiaIdx);
				expect(mbIdx).toBeLessThan(vwIdx);
			}
			const pickerSearch = sheet.getByPlaceholder(/Search \d+ EVs by make or model/);
			await pickerSearch.fill('Mercedes-Benz');
			await expect(sheet.locator('button[aria-pressed]')).toHaveCount(11);
			await pickerSearch.fill('');
		}
		await page.getByRole('button', { name: /^Done/ }).click();

		// 2. Select Mercedes-Benz CLA Electric and search 90210.
		await chooseModelOnLanding(page, 'CLA Electric', /^Mercedes-Benz CLA Electric/);
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/mercedes-benz\/cla-electric\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/Mercedes-Benz CLA Electric Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(10);
		expect(inventoryRequests.length).toBe(1);

		// Verify exterior & interior color swatches are real hex chips (not `.none`).
		const firstRowChips = rows.first().locator('.chip');
		expect(await firstRowChips.count()).toBeGreaterThanOrEqual(1);
		await expect(firstRowChips.first()).not.toHaveClass(/\bnone\b/);

		// Verify MSRP pricing disclaimer popover is rendered and readable.
		const disclaimerBtn = page.getByRole('button', { name: 'Pricing disclaimer' }).first();
		await expect(disclaimerBtn).toBeVisible();
		await disclaimerBtn.click();
		await expect(page.getByText(MB_DISCLAIMER_FRAGMENT)).toBeVisible();
		await page.keyboard.press('Escape');

		// 3. Builds view: hotlinked IRIS renders from media.oneweb.mercedes-benz.com + exterior paint chip.
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${MB_IMAGE_HOST}/`));
		const buildChip = page
			.getByRole('list', { name: 'Builds' })
			.locator('li')
			.first()
			.locator('.chip')
			.first();
		await expect(buildChip).toBeVisible();
		await expect(buildChip).not.toHaveClass(/\bnone\b/);

		// 4. Map view: Mercedes-Benz provides EXACT upstream dealer coordinates.
		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page).toHaveURL(/view=map/);
		await expect(page.getByRole('region', { name: 'Dealer map' })).toBeVisible();
		const mapCanvas = page.locator('.maplibregl-canvas');
		if (browserName !== 'firefox') {
			await expect(mapCanvas).toBeVisible();
		} else {
			await expect(
				mapCanvas.or(page.getByText('Map unavailable. Use the Dealers view instead.'))
			).toBeVisible();
		}
		if (await mapCanvas.isVisible()) {
			await expect(page.locator('[data-origin-zip="90210"]')).toContainText('90210');
			const dealerPins = page.locator('button.evf-pin');
			await expect(dealerPins.first()).toBeVisible();
			const pinSummary = await dealerPins.evaluateAll((pins) =>
				pins.map((pin) => ({
					precision: pin.getAttribute('data-precision'),
					text: (pin.textContent ?? '').trim(),
					hasNonCountableBadge: pin.querySelector('b.nc') !== null
				}))
			);
			expect(pinSummary.length).toBeGreaterThan(0);
			for (const pin of pinSummary) {
				expect(pin.precision).toBe('EXACT');
				expect(pin.text).toMatch(/^\d+/);
				expect(pin.text).not.toContain('Mercedes-Benz');
				expect(pin.hasNonCountableBadge).toBe(false);
			}
		}

		// 5. Compare -> open Window Sticker for first vehicle.
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		await openFirstVehicle(page);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		await expect(dialog).toContainText(MB_DISCLAIMER_FRAGMENT);
		await expect(dialog).toContainText('Mercedes-Benz Of Beverly Hills');

		// Verify both exterior and interior color swatches render cleanly in Window Sticker.
		const drawerChips = dialog.locator('.chip');
		expect(await drawerChips.count()).toBeGreaterThanOrEqual(2);
		for (let i = 0; i < 2; i++) {
			await expect(drawerChips.nth(i)).not.toHaveClass(/\bnone\b/);
		}

		const optionsSection = dialog.locator('section[aria-label="Options & packages"]');
		await expect(optionsSection).toBeVisible();
		await expect(optionsSection).toContainText('Night Package');
		await expect(optionsSection).toContainText('Exclusive Trim');

		const dealerListing = dialog.getByRole('link', { name: /Dealer listing/ });
		await expect(dealerListing).toHaveAttribute(
			'href',
			new RegExp(`^https://www\\.mbusa\\.com/en/inventory/.+/${firstVin}$`)
		);
		await expect(dealerListing).toHaveAttribute('rel', 'noopener noreferrer');

		const heroImg = dialog.locator('.media.hero img.render').first();
		await expect(heroImg).toBeVisible();
		await expect(heroImg).toHaveAttribute('src', new RegExp(`^https://${MB_IMAGE_HOST}/`));

		// Privacy, CSP, and console hygiene assertions.
		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`Mercedes-Benz journey: unexpected third-party host ${host}`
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

	test('standalone VIN-only links resolve via make param and via bare WMI W1K without inventory search calls', async ({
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

		for (const url of [
			`/search?vin=${CLA_DETAIL_VIN}&make=mercedes-benz`,
			`/search?vin=${CLA_DETAIL_VIN}`
		]) {
			inventoryRequests.length = 0;
			await page.goto(url);
			const dialog = page.getByRole('dialog');
			await expect(dialog, url).toBeVisible();
			await expect(dialog, url).toContainText(CLA_DETAIL_VIN);
			await expect(dialog, url).toContainText('CLA Electric');
			await expect(dialog, url).toContainText('Night Package');
			await expect(dialog, url).toContainText('Mercedes-Benz Of Beverly Hills');
			const heroImg = dialog.locator('.media.hero img.render').first();
			await expect(heroImg, url).toHaveAttribute('src', new RegExp(`^https://${MB_IMAGE_HOST}/`));
			expect(inventoryRequests, `${url} should not trigger inventory search`).toEqual([]);
		}

		expect(consoleErrors).toEqual([]);
	});

	test('no-inventory ZIP 99701 shows the clean empty state', async ({ page }) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});

		await page.goto('/inventory/mercedes-benz/cla-electric?zip=99701&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		const radiusGroup = page.getByRole('group', { name: 'Search radius in miles' });
		await expect(radiusGroup.getByRole('button', { name: '25', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '50', exact: true })).toBeEnabled();
		expect(consoleErrors).toEqual([]);
	});
});

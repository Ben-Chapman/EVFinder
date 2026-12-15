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
	chooseModelOnLanding,
	installOfflineRoutes,
	isWideLayout,
	openFirstVehicle,
	resultRows
} from './helpers.ts';

/**
 * Nissan E2E journeys (UPS-001, UPS-010, UPS-011) on the offline fixture server:
 * - Picker lists Nissan alphabetically between MINI and Subaru with LEAF and ARIYA
 * - LEAF search at 90210 -> rows, swatches, Builds (hotlinked www.nissanusa.com renders),
 *   Map (EXACT dealer coordinates), Compare sorting, Window Sticker with options & disclaimer
 * - Bare standalone VIN link resolves to Nissan via the JN1 WMI without inventory search calls
 * - Fairbanks 99701 (widened nationwide fallback) renders the clean no-inventory empty state
 * - Upstream search outage (ZIP 99929) renders the retryable error with Retry, never no-inventory
 * - Car-page VIN detail outage renders Retry and never claims "no longer listed"
 * - NFR-005 phone-width overflow check
 */

const NISSAN_IMAGE_HOST = 'www.nissanusa.com';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', NISSAN_IMAGE_HOST];
const PHONE_WIDTHS = [320, 390] as const;
const DETAIL_VIN = 'JN1AZ2CA8TM302856';
const OUTAGE_ZIP = '99929';
const DETAIL_OUTAGE_VIN = 'JN1AZ2CA0TM000503';
const DISCLAIMER_FRAGMENT = 'subject to change without notice';
const EXPECTED_MODELS = ['LEAF', 'ARIYA'] as const;

test.describe('Nissan core E2E journeys', () => {
	test('picker lists Nissan with LEAF and ARIYA -> LEAF search -> Builds, Map, Compare, Window Sticker, disclaimer', async ({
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

		// 1. Picker: Nissan sorts between MINI and Subaru with LEAF and ARIYA.
		await page.goto('/');
		await page.locator('[data-model-picker]').click();
		const isDesktop = (page.viewportSize()?.width ?? 0) >= 768;
		if (isDesktop) {
			const makesRail = page.locator('ul[aria-label="Makes"]');
			await expect(makesRail).toBeVisible();
			const makeNames = (await makesRail.locator('button').allInnerTexts()).map((t) =>
				t.replace(/\d+$/, '').trim()
			);
			const nissanIdx = makeNames.indexOf('Nissan');
			expect(nissanIdx).toBeGreaterThan(makeNames.indexOf('MINI'));
			expect(nissanIdx).toBeLessThan(makeNames.indexOf('Subaru'));

			await makesRail.getByRole('button', { name: /^Nissan/ }).click();
			const modelsPane = page.locator('ul[aria-label="Makes"] + div');
			await expect(modelsPane.locator('button[aria-pressed]')).toHaveCount(2);
			for (const modelName of EXPECTED_MODELS) {
				await expect(modelsPane).toContainText(modelName);
			}
		} else {
			const sheet = page.getByRole('dialog');
			await expect(sheet).toBeVisible();
			const pickerSearch = sheet.getByPlaceholder(/Search \d+ EVs by make or model/);
			await pickerSearch.fill('Nissan');
			await expect(sheet.locator('button[aria-pressed]')).toHaveCount(2);
			await pickerSearch.fill('');
		}
		await page.getByRole('button', { name: /^Done/ }).click();

		// 2. Select LEAF and search 90210 (UI strips ® via plainName; <title> retains catalog ®).
		await chooseModelOnLanding(page, 'Nissan LEAF', /^Nissan LEAF/);
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/nissan\/leaf\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/Nissan LEAF® Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(5);
		expect(inventoryRequests.length).toBe(1);

		const firstRowChips = rows.first().locator('.chip');
		expect(await firstRowChips.count()).toBeGreaterThanOrEqual(1);
		await expect(firstRowChips.first()).not.toHaveClass(/\bnone\b/);

		// 3. Builds view: hotlinked renders from www.nissanusa.com.
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${NISSAN_IMAGE_HOST}/`));

		// 4. Map view: exact dealer coordinates from Nissan's geolocation field.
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
			const dealerPins = page.locator('button.evf-pin');
			await expect(dealerPins.first()).toBeVisible();
			const pinSummary = await dealerPins.evaluateAll((pins) =>
				pins.map((pin) => ({
					precision: pin.getAttribute('data-precision'),
					text: (pin.textContent ?? '').trim()
				}))
			);
			expect(pinSummary.length).toBeGreaterThan(0);
			for (const pin of pinSummary) {
				expect(pin.precision).toBe('EXACT');
				expect(pin.text).toMatch(/^\d+/);
			}
		}

		// 5. Compare -> open Window Sticker for the first vehicle.
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		if (await isWideLayout(page)) {
			await page
				.locator('tbody tr')
				.first()
				.getByRole('button', { name: /^\d{4} LEAF/ })
				.first()
				.click();
		} else {
			await openFirstVehicle(page);
		}
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(page).toHaveURL(/[?&]vin=JN1/);
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^JN1[A-HJ-NPR-Z0-9]{14}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		await expect(dialog).toContainText(/Nissan/);
		await expect(dialog.locator('section[aria-label="Options & packages"]')).toBeVisible();
		const heroImg = dialog.locator('.media.hero img.render').first();
		await expect(heroImg).toBeVisible();
		await expect(heroImg).toHaveAttribute('src', new RegExp(`^https://${NISSAN_IMAGE_HOST}/`));

		await page.keyboard.press('Escape');
		await expect(dialog).toBeHidden();

		const disclaimerBtn = page.getByRole('button', { name: 'Pricing disclaimer' }).first();
		await disclaimerBtn.click();
		await expect(page.getByText(DISCLAIMER_FRAGMENT)).toBeVisible();

		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`Nissan journey: unexpected third-party host ${host}`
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

	test('standalone VIN-only links resolve via make param and bare WMI JN1 without inventory search calls', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		const inventoryRequests: string[] = [];
		const vinRequests: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
			if (req.url().includes('/api/v1/vin/')) vinRequests.push(new URL(req.url()).pathname);
		});

		for (const url of [`/search?vin=${DETAIL_VIN}&make=nissan`, `/search?vin=${DETAIL_VIN}`]) {
			inventoryRequests.length = 0;
			vinRequests.length = 0;
			await page.goto(url);
			const dialog = page.getByRole('dialog');
			await expect(dialog, url).toBeVisible();
			await expect(dialog, url).toContainText(DETAIL_VIN);
			await expect(dialog, url).toContainText('LEAF');
			await expect(dialog.locator('.media.hero img.render').first(), url).toHaveAttribute(
				'src',
				new RegExp(`^https://${NISSAN_IMAGE_HOST}/`)
			);
			expect(vinRequests).toEqual([`/api/v1/vin/nissan/${DETAIL_VIN}`]);
			expect(inventoryRequests, `${url} should not trigger inventory search`).toEqual([]);
		}

		expect(consoleErrors).toEqual([]);
	});

	test('ZIP 99701 widened-radius fallback renders the clean empty state', async ({ page }) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});

		await page.goto('/inventory/nissan/leaf?zip=99701&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		expect(consoleErrors).toEqual([]);
	});

	test('upstream outage shows a retryable error with Retry, never no-inventory', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		const pageErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() !== 'error') return;
			const locUrl = msg.location().url;
			if (
				/^Failed to load resource: the server responded with a status of 502\b/.test(msg.text()) &&
				locUrl.includes('/api/v1/inventory/nissan/leaf') &&
				locUrl.includes(`zip=${OUTAGE_ZIP}`)
			) {
				return;
			}
			consoleErrors.push(msg.text());
		});
		page.on('pageerror', (err) => pageErrors.push(err.message));

		const firstOutage = page.waitForResponse(
			(res) =>
				res.url().includes('/api/v1/inventory/nissan/leaf') && res.url().includes(`zip=${OUTAGE_ZIP}`)
		);
		await page.goto(`/inventory/nissan/leaf?zip=${OUTAGE_ZIP}&radius=25`);
		expect((await firstOutage).status()).toBe(502);

		const alert = page.getByRole('alert').filter({ hasText: "Hmm, There's Been an Error" });
		await expect(alert).toBeVisible();
		await expect(alert).toContainText('Nissan inventory');
		const retryBtn = alert.getByRole('button', { name: 'Retry' });
		await expect(retryBtn).toBeVisible();
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toHaveCount(0);

		const retriedOutage = page.waitForResponse(
			(res) =>
				res.url().includes('/api/v1/inventory/nissan/leaf') && res.url().includes(`zip=${OUTAGE_ZIP}`)
		);
		await retryBtn.click();
		expect((await retriedOutage).status()).toBe(502);
		await expect(alert).toBeVisible();
		await expect(retryBtn).toBeVisible();
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toHaveCount(0);

		expect(pageErrors).toEqual([]);
		expect(consoleErrors).toEqual([]);
	});

	test('car-page outage shows Retry and never claims the vehicle is no longer listed', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		const consoleErrors: string[] = [];
		const pageErrors: string[] = [];
		const inventoryRequests: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() !== 'error') return;
			if (
				/^Failed to load resource: the server responded with a status of 502\b/.test(msg.text()) &&
				msg.location().url.includes(`/api/v1/vin/nissan/${DETAIL_OUTAGE_VIN}`)
			) {
				return;
			}
			consoleErrors.push(msg.text());
		});
		page.on('pageerror', (err) => pageErrors.push(err.message));
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
		});

		for (const url of [
			`/search?vin=${DETAIL_OUTAGE_VIN}&make=nissan`,
			`/search?vin=${DETAIL_OUTAGE_VIN}`
		]) {
			inventoryRequests.length = 0;
			const vinResPromise = page.waitForResponse((res) =>
				res.url().includes(`/api/v1/vin/nissan/${DETAIL_OUTAGE_VIN}`)
			);
			await page.goto(url);
			expect((await vinResPromise).status(), url).toBe(502);

			const dialog = page.getByRole('dialog');
			await expect(dialog, url).toBeVisible();
			await expect(dialog, url).toContainText(DETAIL_OUTAGE_VIN);
			const alert = dialog.getByRole('alert');
			await expect(alert, url).toBeVisible();
			await expect(alert, url).toContainText('Nissan vehicle detail service returned an error.');
			const retryBtn = alert.getByRole('button', { name: 'Retry' });
			await expect(retryBtn, url).toBeVisible();
			await expect(dialog, url).not.toContainText('no longer listed');
			expect(inventoryRequests, `${url} should not trigger inventory search`).toEqual([]);

			if (url.includes('make=nissan')) {
				const retriedVin = page.waitForResponse((res) =>
					res.url().includes(`/api/v1/vin/nissan/${DETAIL_OUTAGE_VIN}`)
				);
				await retryBtn.click();
				expect((await retriedVin).status(), `${url} retry`).toBe(502);
				await expect(alert, `${url} retry`).toBeVisible();
				await expect(retryBtn, `${url} retry`).toBeVisible();
				await expect(dialog, `${url} retry`).not.toContainText('no longer listed');
			}
		}

		expect(pageErrors).toEqual([]);
		expect(consoleErrors).toEqual([]);
	});

	test('NFR-005: Nissan results and Window Sticker never overflow phone widths', async ({ page }) => {
		test.slow();
		await installOfflineRoutes(page);

		for (const width of PHONE_WIDTHS) {
			await page.setViewportSize({ width, height: 844 });
			await page.goto('/inventory/nissan/leaf?zip=90210&radius=25&view=table');
			await expect((await resultRows(page)).first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `${width}px: nissan compare`);

			await openFirstVehicle(page);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			await expect(dialog).toContainText('MSRP');
			await assertZeroHorizontalOverflow(page, `${width}px: nissan window sticker`);
			await assertNoFocusZoomAndMinFontSize(page, `${width}px: nissan window sticker`);
		}
	});
});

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
 * MINI E2E journeys (MFR-MINI) on the offline fixture server: landing picker → Countryman SE ALL4
 * search → Builds / Map / Compare → Window Sticker → outbound dealer link, the empty state, and
 * NFR-005 phone-width overflow (TST-005, TST-006).
 */

const MINI_IMAGE_HOST = 'mini.assets.shiftdigitalinventory.com';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', MINI_IMAGE_HOST];
const PHONE_WIDTHS = [320, 390] as const;
const SEARCH_PATH = '/inventory/mini/countryman-se-all4';
const MINI_DETAIL_VIN = 'WMZ53GA09S7R64823';

test.describe('MINI core E2E journeys', () => {
	test('landing picker -> Countryman SE ALL4 search -> Builds, Map, Compare -> Window Sticker -> dealer listing', async ({
		page,
		browserName
	}) => {
		const externalHosts = await installOfflineRoutes(page);

		const consoleErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});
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

		await page.goto('/');
		await chooseModelOnLanding(page, 'MINI Countryman SE ALL4', /^MINI Countryman SE ALL4/);
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/mini\/countryman-se-all4\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/MINI Countryman SE ALL4.*Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(0);
		expect(inventoryRequests.length).toBe(1);

		// Builds: dealer photos are hotlinked from the adapter's declared image host (NFR-003).
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${MINI_IMAGE_HOST}/`));

		// Map: MINI reports dealer coordinates, so pins carry EXACT precision (UPS-011).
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
			expect(
				await dealerPins.evaluateAll((pins) =>
					pins.every((pin) => pin.getAttribute('data-precision') === 'EXACT')
				)
			).toBe(true);
		}
		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		expect(
			await page.evaluate(
				() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? []
			)
		).toEqual([]);
		expect(consoleErrors).toEqual([]);

		// Compare: sorting never refetches (URL-004).
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		if (await isWideLayout(page)) {
			await page.getByRole('table').getByRole('button', { name: 'Price' }).click();
		} else {
			await page.getByLabel('Sort by').selectOption('price:1');
		}
		await expect(page).toHaveURL(/sort=price/);
		expect(inventoryRequests.length).toBe(1);

		// Window Sticker: VIN, MSRP and the outbound dealer listing (DET-004).
		await openFirstVehicle(page);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^WMZ[A-HJ-NPR-Z0-9]{14}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		const dealerListing = dialog.getByRole('link', { name: /Dealer listing/ });
		await expect(dealerListing).toHaveAttribute('href', /^https:\/\/[^/]+\//);
		await expect(dealerListing).toHaveAttribute('rel', 'noopener noreferrer');

		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`MINI journey: unexpected third-party host ${host}`
			).toBe(true);
		}
	});

	test('bare standalone VIN link resolves to MINI via the WMZ WMI without an inventory search', async ({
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

		await page.goto(`/search?vin=${MINI_DETAIL_VIN}`);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText(MINI_DETAIL_VIN);
		await expect(dialog).toContainText('Countryman SE ALL4');
		await expect(dialog).toContainText(/MINI of Universal City/i);
		await expect(dialog.locator('.media.hero img').first()).toHaveAttribute(
			'src',
			new RegExp(`^https://${MINI_IMAGE_HOST}/`)
		);
		expect(vinRequests).toEqual([`/api/v1/vin/mini/${MINI_DETAIL_VIN}`]);
		expect(inventoryRequests).toEqual([]);
		expect(consoleErrors).toEqual([]);
	});

	test('no-inventory ZIP shows the empty state and widens the radius action', async ({ page }) => {
		await installOfflineRoutes(page);

		await page.goto(`${SEARCH_PATH}?zip=99701&radius=25`);
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		const radiusGroup = page.getByRole('group', { name: 'Search radius in miles' });
		await expect(radiusGroup.getByRole('button', { name: '25', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '50', exact: true })).toBeEnabled();
	});

	test('NFR-005: MINI results and Window Sticker never overflow phone widths', async ({ page }) => {
		test.slow();
		await installOfflineRoutes(page);

		for (const width of PHONE_WIDTHS) {
			await page.setViewportSize({ width, height: 844 });
			await page.goto(`${SEARCH_PATH}?zip=90210&radius=25&view=table`);
			await expect((await resultRows(page)).first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `${width}px: mini compare`);

			await openFirstVehicle(page);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			await expect(dialog).toContainText('MSRP');
			await assertZeroHorizontalOverflow(page, `${width}px: mini window sticker`);
			await assertNoFocusZoomAndMinFontSize(page, `${width}px: mini window sticker`);
		}
	});
});

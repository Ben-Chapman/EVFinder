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
 * Volvo E2E journeys on the offline fixture server: landing picker → EX90 search →
 * Builds / Map / Compare → Window Sticker → retailer listing, bare 7JD WMI VIN lookup,
 * no-inventory empty state, and phone-width overflow checks.
 */

const VOLVO_IMAGE_HOST = 'wizz.volvocars.com';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', VOLVO_IMAGE_HOST];
const PHONE_WIDTHS = [320, 390] as const;
const SEARCH_PATH = '/inventory/volvo/ex90';
const VOLVO_DETAIL_VIN = '7JDDD3VK0TG060655';

test.describe('Volvo core E2E journeys', () => {
	test('landing picker -> EX90 search -> Builds, Map, Compare -> Window Sticker -> retailer listing', async ({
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
		await chooseModelOnLanding(page, 'Volvo EX90', /^Volvo EX90/);
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/volvo\/ex90\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/Volvo EX90.*Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(0);
		expect(inventoryRequests.length).toBe(1);

		// Builds: transparent studio renders hotlinked from Volvo's declared image host.
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${VOLVO_IMAGE_HOST}/`));

		// Map: Volvo reports retailer coordinates, so pins carry EXACT precision.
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

		// Compare: sorting never refetches.
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		if (await isWideLayout(page)) {
			await page.getByRole('table').getByRole('button', { name: 'Price' }).click();
		} else {
			await page.getByLabel('Sort by').selectOption('price:1');
		}
		await expect(page).toHaveURL(/sort=price/);
		expect(inventoryRequests.length).toBe(1);

		// Window Sticker: VIN, MSRP, and outbound Volvo listing link.
		await openFirstVehicle(page);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^7JD[A-HJ-NPR-Z0-9]{14}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		const dealerListing = dialog.getByRole('link', { name: /Dealer listing/ });
		await expect(dealerListing).toHaveAttribute(
			'href',
			/^https:\/\/www\.volvocars\.com\/us\/inventory\/cars\//
		);
		await expect(dealerListing).toHaveAttribute('rel', 'noopener noreferrer');

		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`Volvo journey: unexpected third-party host ${host}`
			).toBe(true);
		}
	});

	test('bare standalone VIN link resolves to Volvo via the 7JD WMI without an inventory search', async ({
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

		await page.goto(`/search?vin=${VOLVO_DETAIL_VIN}`);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText(VOLVO_DETAIL_VIN);
		await expect(dialog).toContainText('EX90');
		await expect(dialog).toContainText(/Culver City Volvo Cars/i);
		await expect(dialog.locator('.media.hero img').first()).toHaveAttribute(
			'src',
			new RegExp(`^https://${VOLVO_IMAGE_HOST}/`)
		);
		expect(vinRequests).toEqual([`/api/v1/vin/volvo/${VOLVO_DETAIL_VIN}`]);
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

	test('Volvo results and Window Sticker never overflow phone widths', async ({ page }) => {
		test.slow();
		await installOfflineRoutes(page);

		for (const width of PHONE_WIDTHS) {
			await page.setViewportSize({ width, height: 844 });
			await page.goto(`${SEARCH_PATH}?zip=90210&radius=25&view=table`);
			await expect((await resultRows(page)).first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `${width}px: volvo compare`);

			await openFirstVehicle(page);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			await expect(dialog).toContainText('MSRP');
			await assertZeroHorizontalOverflow(page, `${width}px: volvo window sticker`);
			await assertNoFocusZoomAndMinFontSize(page, `${width}px: volvo window sticker`);
		}
	});
});

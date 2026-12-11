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
 * Audi e-tron E2E journeys (MFR-AUD) on the offline fixture server: landing picker → search →
 * Builds / Map / Compare → Window Sticker → outbound dealer link, Sportback searches, and
 * NFR-005 zero horizontal overflow at phone widths with long Audi model names (TST-005, TST-006).
 */

const AUDI_IMAGE_HOST = 'mediaservice.audi.com';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', AUDI_IMAGE_HOST];
const PHONE_WIDTHS = [320, 360, 390, 430] as const;
// Longest Audi display names, including the newly enabled Sportbacks.
const LONG_NAME_MODELS = [
	{ slug: 'sq6-sportback-etron', name: 'SQ6 Sportback e-tron' },
	{ slug: 'q6-sportback-etron', name: 'Q6 Sportback e-tron' }
] as const;

test.describe('Audi e-tron core E2E journeys', () => {
	test('landing picker -> Audi Q6 e-tron search -> Builds, Map, Compare -> Window Sticker -> dealer listing', async ({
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

		// Landing picker: swap the preselected default model for Audi Q6 e-tron (SRCH-001).
		await page.goto('/');
		await expect(page).toHaveTitle('The EV Finder | Find Your New Electric Vehicle');
		await chooseModelOnLanding(page, 'Q6 e-tron', /^Audi Q6 e-tron/);

		// Submit the search (default radius 25).
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/audi\/q6-etron\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/Audi Q6 e-tron.*Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(0);
		expect(inventoryRequests.length).toBe(1);

		// Builds: Audi studio renders are hotlinked from the adapter's declared image host (NFR-003).
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${AUDI_IMAGE_HOST}/`));

		// Map: Audi reports no dealer coordinates, so pins come from the offline Overture registry (UPS-011).
		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page).toHaveURL(/view=map/);
		const mapRegion = page.getByRole('region', { name: 'Dealer map' });
		await expect(mapRegion).toBeVisible();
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
			expect(
				await dealerPins.evaluateAll((pins) =>
					pins.some((pin) => pin.getAttribute('data-precision') === 'ADDRESS')
				)
			).toBe(true);
			await expect(page.locator('.maplibregl-ctrl-attrib')).toContainText('Overture Maps');
		}
		// SRCH-007: the search ZIP never reaches an external tile, style or CDN host.
		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		expect(
			await page.evaluate(
				() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? []
			)
		).toEqual([]);
		expect(consoleErrors).toEqual([]);

		// Compare: sorting and filtering never refetch (URL-004).
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		expect(await rows.first().textContent()).toContain('Q6 e-tron');
		if (await isWideLayout(page)) {
			await page.getByRole('table').getByRole('button', { name: 'Price' }).click();
		} else {
			await page.getByLabel('Sort by').selectOption('price:1');
		}
		await expect(page).toHaveURL(/sort=price/);
		await page.getByRole('button', { name: 'On lot', exact: true }).click();
		await expect(page).toHaveURL(/avail=IN_STOCK/);
		expect(inventoryRequests.length).toBe(1);

		// Window Sticker: VIN, MSRP, the Audi detail sections and the outbound dealer listing (DET-004).
		await openFirstVehicle(page);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		const dealerListing = dialog.getByRole('link', { name: /Dealer listing/ });
		await expect(dealerListing).toHaveAttribute(
			'href',
			/^https:\/\/www\.audi[a-z]+\.(com|net)\/.*vehicleId=/
		);
		await expect(dealerListing).toHaveAttribute('rel', 'noopener noreferrer');
		const heroImg = dialog.locator('.media.hero img.render').first();
		await expect(heroImg).toHaveAttribute('src', new RegExp(`^https://${AUDI_IMAGE_HOST}/`));

		// NFR-004: only analytics, basemap tiles and the Audi media host were contacted.
		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`Audi journey: unexpected third-party host ${host}`
			).toBe(true);
		}
	});

	test('Sportback model reaches inventory search', async ({ page }) => {
		await installOfflineRoutes(page);
		const response = page.waitForResponse((res) => res.url().includes('/api/v1/inventory/audi/sq6-sportback-etron'));
		await page.goto('/inventory/audi/sq6-sportback-etron?zip=90210&radius=25');
		expect((await response).status()).toBe(200);
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
	});

	test('no-inventory ZIP shows the empty state and widens the radius action', async ({ page }) => {
		await installOfflineRoutes(page);

		await page.goto('/inventory/audi/q6-etron?zip=99701&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		const radiusGroup = page.getByRole('group', {
			name: 'Search radius in miles'
		});
		await expect(radiusGroup.getByRole('button', { name: '25', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '50', exact: true })).toBeEnabled();
		// Legacy year URLs resolve to the canonical yearless Audi URL (URL-003).
		await page.goto('/inventory/2023/audi/q6-etron?zipcode=90210&radius=25');
		await expect(page).toHaveURL(/\/inventory\/audi\/q6-etron\?zip=90210&radius=25/);
		expect(page.url()).not.toContain('2023');
	});

	test('NFR-005: long Audi names never overflow the viewport at phone widths', async ({ page }) => {
		test.slow(); // four widths x six pages; Firefox and software-rendered WebKit need the headroom
		await installOfflineRoutes(page);

		for (const width of PHONE_WIDTHS) {
			await page.setViewportSize({ width, height: 844 });
			const context = `${width}px`;

			// Enabled models with the longest display names, as cards, table cells and the model strip.
			for (const slug of ['rs-etron-gt', 'sq8-etron', 'q6-etron']) {
				await page.goto(`/inventory/audi/${slug}?zip=90210&radius=25&view=table`);
				await expect(
					(await resultRows(page)).first().or(page.getByRole('heading', { name: /No Inventory/i }))
				).toBeVisible();
				await assertZeroHorizontalOverflow(page, `${context}: ${slug} compare`);
			}

			for (const { slug } of LONG_NAME_MODELS) {
				await page.goto(`/inventory/audi/${slug}?zip=90210&radius=25`);
				await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
				await assertZeroHorizontalOverflow(page, `${context}: ${slug} results`);
			}

			await page.goto('/inventory/audi/q6-etron?zip=90210&radius=25&view=table');
			await expect((await resultRows(page)).first()).toBeVisible();
			await openFirstVehicle(page);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			await expect(dialog).toContainText('MSRP');
			await assertZeroHorizontalOverflow(page, `${context}: window sticker`);
			await assertNoFocusZoomAndMinFontSize(page, `${context}: window sticker`);
		}
	});
});

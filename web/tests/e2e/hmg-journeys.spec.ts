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

import { expect, test, type Locator, type Page } from '@playwright/test';
import { assertZeroHorizontalOverflow, installOfflineRoutes } from './helpers.ts';

/**
 * Hyundai Motor Group lane journeys (MFR-HYU remaining models, MFR-KIA, MFR-GEN) on the offline
 * fixture server: per-make search -> Builds / Map / Compare -> Window Sticker -> outbound links,
 * the picker's alphabetical make order, EV3 search, and a per-make outage.
 */

interface Journey {
	make: string;
	model: string;
	label: string;
	radius: number;
	/** Hosts this make is allowed to contact for vehicle images. */
	imageHosts: string[];
	/** Hosts that may carry a manufacturer window-sticker link. */
	windowStickerHost: string | null;
	/** The upstream reports a dealer vehicle page for this make. */
	hasDealerListing: boolean;
	/** Inventory rows carry an upstream image (Genesis only publishes images on detail). */
	hasListImages: boolean;
}

const JOURNEYS: Journey[] = [
	{
		make: 'hyundai',
		model: 'ioniq-9',
		label: 'Hyundai IONIQ 9',
		radius: 50,
		imageHosts: ['s7d1.scene7.com', 'www.hyundaiusa.com'],
		windowStickerHost: null,
		hasDealerListing: true,
		hasListImages: true
	},
	{
		make: 'kia',
		model: 'ev6',
		label: 'Kia EV6',
		radius: 100,
		imageHosts: ['www.kia.com'],
		windowStickerHost: null,
		hasDealerListing: false,
		hasListImages: true
	},
	{
		make: 'genesis',
		model: 'gv60',
		label: 'Genesis GV60',
		radius: 100,
		imageHosts: ['www.genesis.com'],
		windowStickerHost: 'www.genesis.com',
		hasDealerListing: true,
		hasListImages: false
	}
];

const ALLOWED_HOSTS = ['plausible.io', 'basemaps.cartocdn.com'];

async function isWideLayout(page: Page): Promise<boolean> {
	return page.evaluate(() => window.innerWidth >= 1024);
}

async function resultRows(page: Page): Promise<Locator> {
	return (await isWideLayout(page))
		? page.locator('tbody tr')
		: page.getByRole('list', { name: 'Vehicles' }).locator('li');
}

async function openFirstVehicle(page: Page): Promise<void> {
	if (await isWideLayout(page)) {
		await page.locator('tbody tr').first().click();
	} else {
		await page.getByRole('button', { name: /Open details/ }).first().click();
	}
}

function watchConsoleAndCsp(page: Page): string[] {
	const consoleErrors: string[] = [];
	page.on('console', (msg) => {
		if (msg.type() === 'error') consoleErrors.push(msg.text());
	});
	page.addInitScript(() => {
		(window as unknown as { __cspViolations: string[] }).__cspViolations = [];
		document.addEventListener('securitypolicyviolation', (ev) => {
			(window as unknown as { __cspViolations: string[] }).__cspViolations.push(
				`${ev.violatedDirective}:${ev.blockedURI}`
			);
		});
	});
	return consoleErrors;
}

function trackExternalRequests(page: Page): string[] {
	const externalUrls: string[] = [];
	page.on('request', (req) => {
		const url = req.url();
		if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)) externalUrls.push(url);
	});
	return externalUrls;
}

test.describe('Hyundai Motor Group journeys', () => {
	for (const journey of JOURNEYS) {
		test(`${journey.label}: search -> Builds -> Map -> Compare -> Window Sticker -> outbound links`, async ({
			page,
			browserName
		}) => {
			const externalHosts = await installOfflineRoutes(page);
			const consoleErrors = watchConsoleAndCsp(page);
			const externalUrls = trackExternalRequests(page);
			const zip = '90210';
			const inventoryRequests: string[] = [];
			page.on('request', (req) => {
				if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
			});

			await page.goto(`/inventory/${journey.make}/${journey.model}?zip=${zip}&radius=${journey.radius}`);
			const rows = await resultRows(page);
			await expect(rows.first()).toBeVisible();
			expect(await rows.count()).toBeGreaterThan(0);
			const requestsOnLoad = inventoryRequests.length;
			expect(requestsOnLoad).toBeGreaterThan(0);
			await expect(page).toHaveTitle(`${journey.label} Inventory | The EV Finder`);
			// CAT-004: results are make-specific data, never make-specific UI.
			await expect(page.getByRole('button', { name: `Show only ${journey.label}` })).toBeVisible();

			// Builds view renders upstream vehicle images from this make's image host.
			await page.getByRole('tab', { name: 'Builds' }).click();
			await expect(page).toHaveURL(/view=builds/);
			const cardImg = page.locator('.media.card img.render').first();
			if (journey.hasListImages) {
				await expect(cardImg).toBeVisible();
				expect(
					await cardImg.evaluate((img) => (img as HTMLImageElement).naturalWidth)
				).toBeGreaterThan(0);
			} else {
				await expect(cardImg).toHaveCount(0);
			}

			// Map view: geolocated dealer pins plus the origin marker.
			await page.getByRole('tab', { name: 'Dealers' }).click();
			await page.getByRole('tab', { name: 'Map' }).click();
			await expect(page).toHaveURL(/view=map/);
			const mapRegion = page.getByRole('region', { name: 'Dealer map' });
			await expect(mapRegion).toBeVisible();
			const mapCanvas = page.locator('.maplibregl-canvas');
			if (browserName !== 'firefox') {
				await expect(mapCanvas).toBeVisible();
				await expect(page.locator(`[data-origin-zip="${zip}"]`)).toBeVisible();
				const dealerPins = page.locator('button.evf-pin');
				await expect(dealerPins.first()).toBeVisible();
				expect(await dealerPins.count()).toBeGreaterThanOrEqual(1);
				for (const pin of await dealerPins.all()) {
					await expect(pin).toHaveAttribute('data-precision', /^[A-Z]+$/);
				}
			}

			// Compare view is the default tab and does not refetch.
			await page.getByRole('tab', { name: 'Compare' }).click();
			await expect(page).toHaveURL(/view=table/);
			await expect((await resultRows(page)).first()).toBeVisible();
			// Switching views never refetches (WebKit's document-level preload on a direct load is not counted).
			expect(inventoryRequests.length).toBe(requestsOnLoad);

			// Window Sticker: VIN, MSRP, this make's outbound links, and a vehicle-only Share link.
			await openFirstVehicle(page);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			const vin = new URL(page.url()).searchParams.get('vin') ?? '';
			expect(vin).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
			await expect(dialog).toContainText(vin);
			await expect(dialog).toContainText('MSRP');
			const heroImg = dialog.locator('.media.hero img.render').first();
			await expect(heroImg).toBeVisible();
			expect(await heroImg.evaluate((img) => (img as HTMLImageElement).naturalWidth)).toBeGreaterThan(0);

			const sticker = dialog.getByRole('link', { name: /Window sticker/ });
			const dealerListing = dialog.getByRole('link', { name: 'Dealer listing' });
			if (journey.windowStickerHost) {
				await expect(sticker).toHaveAttribute(
					'href',
					new RegExp(`^https://${journey.windowStickerHost.replaceAll('.', '\\.')}/.*[?&]VIN=${vin}`)
				);
			} else {
				await expect(sticker).toHaveCount(0);
			}
			if (journey.hasDealerListing) {
				await expect(dealerListing).toHaveAttribute('href', /^https?:\/\//);
			} else {
				await expect(dealerListing).toHaveCount(0);
			}

			await page.evaluate(() => {
				(window as unknown as { __copied?: string }).__copied = '';
				Object.defineProperty(navigator, 'clipboard', {
					configurable: true,
					value: {
						writeText: async (text: string) => {
							(window as unknown as { __copied?: string }).__copied = text;
						}
					}
				});
			});
			await dialog.getByRole('button', { name: 'Share link to this vehicle' }).click();
			const copied = await page.evaluate(
				() => (window as unknown as { __copied?: string }).__copied ?? ''
			);
			expect(copied).toContain(`/search?vin=${vin}&make=${journey.make}`);
			expect(copied).not.toContain('zip=');
			expect(copied).not.toContain('radius=');

			await page.goBack();
			await expect(dialog).toBeHidden();
			await expect((await resultRows(page)).first()).toBeVisible();

			// NFR-004: only analytics, basemap, and this make's image hosts are contacted; ZIP never leaks.
			const allowed = [...ALLOWED_HOSTS, ...journey.imageHosts];
			for (const host of externalHosts) {
				expect(
					allowed.some((h) => host === h || host.endsWith(`.${h}`)),
					`Unexpected third-party host: ${host}`
				).toBe(true);
			}
			for (const url of externalUrls) {
				expect(url, `External request leaked ZIP ${zip}: ${url}`).not.toContain(zip);
			}
			expect(
				await page.evaluate(
					() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? []
				)
			).toEqual([]);
			expect(consoleErrors).toEqual([]);
			await assertZeroHorizontalOverflow(page, `${journey.label} results`);
		});
	}

	test('picker lists makes alphabetically (Genesis before Hyundai before Kia)', async ({ page }) => {
		await installOfflineRoutes(page);
		await page.goto('/');
		await page.locator('[data-model-picker]').click();
		await expect(page.getByRole('searchbox', { name: 'Search the EV catalog' })).toBeVisible();
		// Two-pane picker groups under a "Makes" list; the phone sheet uses per-make headings.
		const makeNames = page.locator('[aria-label="Makes"] button span:first-child');
		const sheetHeadings = page.getByRole('dialog').locator('h3');
		const source = (await makeNames.count()) > 0 ? makeNames : sheetHeadings;
		const names = (await source.allTextContents()).map((t) => t.trim());
		expect(names.length).toBeGreaterThan(2);
		expect(names).toEqual([...names].sort((a, b) => a.localeCompare(b)));
		expect(names.indexOf('Genesis')).toBeLessThan(names.indexOf('Hyundai'));
		expect(names.indexOf('Hyundai')).toBeLessThan(names.indexOf('Kia'));
		await expect(source).toContainText(['Genesis', 'Hyundai', 'Kia']);
	});

	test('EV3 is selectable and its inventory can be searched', async ({ page }) => {
		await installOfflineRoutes(page);
		const inventoryCalls: string[] = [];
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryCalls.push(req.url());
		});

		await page.goto('/');
		await page.locator('[data-model-picker]').click();
		await expect(page.getByRole('searchbox', { name: 'Search the EV catalog' })).toBeVisible();
		// The two-pane picker lists one make at a time; the phone sheet lists every make.
		const kiaMake = page.locator('[aria-label="Makes"] button', { hasText: 'Kia' });
		if ((await kiaMake.count()) > 0) await kiaMake.click();
		await expect(page.getByRole('button', { name: /^Kia EV3/ })).toBeVisible();
		await expect(page.getByRole('button', { name: /^Kia EV6/ })).toBeVisible();

		await page.goto('/inventory/kia/ev3?zip=90210&radius=100');
		await expect((await resultRows(page)).first()).toBeVisible();
		expect(inventoryCalls.some((url) => url.includes('/api/v1/inventory/kia/ev3'))).toBe(true);
	});

	for (const journey of JOURNEYS) {
		test(`${journey.label}: upstream outage shows a retryable error, never an empty result`, async ({
			page,
			browserName
		}) => {
			// One outage per make: the shared fixture server counts upstream failures toward its
			// circuit breaker (5 failures opens it for every later test on that make).
			test.skip(browserName !== 'chromium', 'Outage state is make-agnostic; covered on chromium.');
			await installOfflineRoutes(page);
			await page.goto(`/inventory/${journey.make}/${journey.model}?zip=99950&radius=100`);
			const alert = page.getByRole('alert').filter({ hasText: "Hmm, There's Been an Error" });
			await expect(alert).toBeVisible();
			// NFR-002 / MSG-001: the failure is reported as an error with Retry, never as "no inventory".
			await expect(alert).toContainText(`${journey.label.split(' ')[0]} inventory`);
			await expect(alert.getByRole('button', { name: 'Retry' })).toBeVisible();
			await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toHaveCount(0);
		});
	}
});

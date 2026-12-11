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
import {
	assertNoFocusZoomAndMinFontSize,
	assertZeroHorizontalOverflow,
	installOfflineRoutes
} from './helpers.ts';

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

test.describe('Hyundai IONIQ 5 core E2E journeys', () => {
	test('landing search -> views -> sort -> filters -> reload -> Window Sticker -> Share & Back', async ({
		page,
		browserName
	}) => {
		const externalHosts = await installOfflineRoutes(page);

		// Capture any CSP violation or console error across the full journey, including Map view.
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

		// Track inventory API calls and external request URLs (URL-004, VIEW-001, VIEW-004, NFR-004).
		const inventoryRequests: string[] = [];
		const externalUrls: string[] = [];
		page.on('request', (req) => {
			const url = req.url();
			if (url.includes('/api/v1/inventory/')) inventoryRequests.push(url);
			if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)) externalUrls.push(url);
		});

		await page.goto('/');
		await expect(page).toHaveTitle('The EV Finder | Find Your New Electric Vehicle');
		await expect(page.locator('footer')).toContainText('The EVFinder');
		await expect(page.getByLabel('ZIP code')).toHaveValue('');

		// Enter ZIP and submit search (default model Hyundai IONIQ 5, default radius 25).
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search' }).click();

		await expect(page).toHaveURL(/\/inventory\/hyundai\/ioniq-5\?zip=90210&radius=25/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		const initialRows = await rows.count();
		expect(initialRows).toBeGreaterThan(0);
		expect(inventoryRequests.length).toBe(1);

		// Model chip toggle label: literal uppercase "ONLY" with sensible accessible name (SRCH-006).
		const onlyBtn = page.getByRole('button', { name: 'Show only Hyundai IONIQ 5' });
		await onlyBtn.click();
		await expect(page.getByRole('button', { name: 'Show all models' })).toHaveAttribute(
			'aria-pressed',
			'true'
		);
		await expect(page.locator('section[aria-label="Selected models"]').getByText('ONLY', { exact: true })).toBeVisible();
		await page.getByRole('button', { name: 'Show all models' }).click();

		// Switch views (Builds + grouped ×N chip + responsive 640/1280 srcset, Dealers, Map + zero CSP violations, Compare) with zero refetches.
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);

		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toHaveAttribute('src', /wid=640&fmt=webp-alpha/);
		await expect(cardImg).toHaveAttribute('srcset', /wid=640.*1x.*wid=1280.*2x/);

		// Builds view: grouped cards with >1 vehicle show Volt-tiered upper-right ×N chip; year stays neutral.
		const multiChip = page.getByRole('img', { name: /^\d+ identical builds$/ }).first();
		await expect(multiChip).toBeVisible();
		await expect(multiChip).toHaveText(/^×[2-9]\d*$/);
		await expect(multiChip).toHaveAttribute('data-tier', /^[1-4]$/);
		const chipStyles = await page.evaluate(() => {
			const countEl = document.querySelector('.tag-count') as HTMLElement | null;
			const yearEl = document.querySelector('.tag-year') as HTMLElement | null;
			return {
				countBg: countEl ? getComputedStyle(countEl).backgroundColor : '',
				yearBg: yearEl ? getComputedStyle(yearEl).backgroundColor : ''
			};
		});
		expect(chipStyles.countBg).not.toBe('');
		expect(chipStyles.countBg).not.toBe(chipStyles.yearBg);
		await expect(page.getByRole('img', { name: '1 identical builds' })).toHaveCount(0);

		const groupSwitch = page.getByRole('switch', { name: 'Group identical builds' });
		await groupSwitch.click();
		await expect(page.getByRole('img', { name: /identical builds$/ })).toHaveCount(0);
		const ungroupedStar = page.getByRole('button', { name: /Add to Comparator/ }).first();
		await expect(ungroupedStar).toBeVisible();
		const starBox = await ungroupedStar.boundingBox();
		expect(starBox?.width ?? 0).toBeGreaterThanOrEqual(44);
		expect(starBox?.height ?? 0).toBeGreaterThanOrEqual(44);
		await groupSwitch.click();

		await page.getByRole('tab', { name: 'Dealers' }).click();
		await expect(page).toHaveURL(/view=dealers/);

		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page).toHaveURL(/view=map/);
		const mapRegion = page.getByRole('region', { name: 'Dealer map' });
		await expect(mapRegion).toBeVisible();
		// Wait for MapLibre to load style + tiles (or graceful WebGL fallback) with zero CSP violations.
		const mapCanvas = page.locator('.maplibregl-canvas');
		if (browserName !== 'firefox') {
			await expect(mapCanvas).toBeVisible();
		} else {
			await expect(
				mapCanvas.or(page.getByText('Map unavailable. Use the Dealers view instead.'))
			).toBeVisible();
		}
		if (await mapCanvas.isVisible()) {
			// VIEW-004 / UPS-011: origin marker labelled 90210 AND >= 1 geolocated dealer marker are visible,
			// and the map center fits pins + origin within the search radius of 90210 centroid.
			const originMarker = page.locator('[data-origin-zip="90210"]');
			await expect(originMarker).toBeVisible();
			await expect(originMarker).toContainText('90210');

			const dealerPins = page.locator('button.evf-pin');
			await expect(dealerPins.first()).toBeVisible();
			expect(await dealerPins.count()).toBeGreaterThanOrEqual(1);
			await expect(dealerPins.first()).toHaveAttribute('data-precision', 'ADDRESS');

			await expect(mapRegion).toHaveAttribute('data-map-center', /^-?\d+\.\d+,-?\d+\.\d+$/);
			const rawCenter = (await mapRegion.getAttribute('data-map-center')) ?? '';
			const [centerLat, centerLng] = rawCenter.split(',').map(Number);
			// Haversine distance (miles) from Beverly Hills 90210 Census ZCTA centroid (34.10052, -118.41463).
			const toRad = (deg: number) => (deg * Math.PI) / 180;
			const dLat = toRad(centerLat - 34.10052);
			const dLng = toRad(centerLng - -118.41463);
			const a =
				Math.sin(dLat / 2) ** 2 +
				Math.cos(toRad(34.10052)) * Math.cos(toRad(centerLat)) * Math.sin(dLng / 2) ** 2;
			const distMiles = 3958.8 * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
			expect(distMiles, `Map center (${rawCenter}) should be within 25 mi of 90210 centroid`).toBeLessThanOrEqual(
				25
			);
		}
		// SRCH-007 / VIEW-004: ZIP code is never sent to external tile/style hosts.
		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		const mapCspViolations = await page.evaluate(
			() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? []
		);
		expect(mapCspViolations).toEqual([]);
		expect(consoleErrors).toEqual([]);

		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		expect(inventoryRequests.length).toBe(1);

		// Sort by Price (desktop table column header or mobile rail Sort control) and verify unified sort state (RES-005).
		if (await isWideLayout(page)) {
			await page.getByRole('table').getByRole('button', { name: 'Price' }).click();
			await expect(page.getByLabel('Sort by')).toHaveValue('price:1');
		} else {
			await page.getByLabel('Sort by').selectOption('price:1');
		}
		await expect(page).toHaveURL(/sort=price/);
		expect(inventoryRequests.length).toBe(1);

		// Quick filter "On lot" updates URL via replaceState without refetching, and survives reload.
		await page.getByRole('button', { name: 'On lot', exact: true }).click();
		await expect(page).toHaveURL(/avail=IN_STOCK/);
		expect(inventoryRequests.length).toBe(1);

		const filteredUrl = page.url();
		await page.reload();
		await expect(page).toHaveURL(filteredUrl);
		await expect(page.getByRole('button', { name: 'On lot', exact: true })).toHaveAttribute(
			'aria-pressed',
			'true'
		);

		// Open Window Sticker from first result; verify VIN, MSRP, URL, and vehicle-only Share payload.
		await openFirstVehicle(page);

		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(page).toHaveURL(/vin=[A-HJ-NPR-Z0-9]{17}/);
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		const heroImg = dialog.locator('.media.hero img.render').first();
		await expect(heroImg).toHaveAttribute('src', /wid=960&fmt=webp-alpha/);
		await expect(heroImg).toHaveAttribute('srcset', /wid=960.*1x.*wid=1600.*2x/);

		// Photo slider: wrap-around chevrons, indicator dots and Arrow keys move through the listing's photos.
		const nextPhoto = dialog.getByRole('button', { name: 'Next photo' });
		{
			const dots = dialog.getByRole('button', { name: /^Photo \d+ of \d+/ });
			const current = dialog.locator('.dot[aria-current="true"]');
			await expect(current).toHaveAttribute('aria-label', /^Photo 1 of /);
			await nextPhoto.click();
			await expect(current).toHaveAttribute('aria-label', /^Photo 2 of /);
			await dialog.getByRole('button', { name: 'Previous photo' }).click();
			await dialog.getByRole('button', { name: 'Previous photo' }).click();
			await expect(current).toHaveAttribute('aria-label', new RegExp(`^Photo ${await dots.count()} of `));
			await dialog.getByRole('group', { name: 'Vehicle photos' }).focus();
			await page.keyboard.press('ArrowRight');
			await expect(current).toHaveAttribute('aria-label', /^Photo 1 of /);
		}

		// Capture Share Window Sticker URL via clipboard stub (DET-004, URL-008: vehicle-only, zero zip/models).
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
		const sharedUrl = await page.evaluate(() => (window as unknown as { __copied?: string }).__copied ?? '');
		expect(sharedUrl).toContain(`/search?vin=${firstVin}&make=hyundai`);
		expect(sharedUrl).not.toContain('zip=');
		expect(sharedUrl).not.toContain('radius=');
		expect(sharedUrl).not.toContain('models=');
		expect(sharedUrl).not.toContain('view=');

		// Browser Back closes the Window Sticker and keeps the results (URL-004).
		await page.goBack();
		await expect(dialog).toBeHidden();
		await expect((await resultRows(page)).first()).toBeVisible();

		// NFR-004: no unexpected third-party hosts contacted (only analytics, adapter images, configured basemap).
		for (const host of externalHosts) {
			expect(
				host.includes('scene7.com') ||
					host.includes('hyundaiusa.com') ||
					host.includes('plausible.io') ||
					host === 'basemaps.cartocdn.com' ||
					host.endsWith('.basemaps.cartocdn.com'),
				`Unexpected third-party host: ${host}`
			).toBe(true);
		}
	});

	test('standalone Window Sticker links (make+ref, bare WMI 404, 503 Retry, malformed redirect)', async ({
		page
	}) => {
		await installOfflineRoutes(page);

		const inventoryCalls: string[] = [];
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryCalls.push(req.url());
		});

		// Pre-seed evf.pins.v1 to confirm standalone mode hides floating Comparator bar (URL-008).
		await page.addInitScript(() => {
			localStorage.setItem(
				'evf.pins.v1',
				JSON.stringify([
					{
						vin: '7YAKR4DA8VY083865',
						makeSlug: 'hyundai',
						modelSlug: 'ioniq-5',
						savedAt: '2026-12-07T15:00:00Z'
					}
				])
			);
		});

		// 1. Standalone vehicle link with make + ref opens over landing page with zero inventory GETs.
		const ref = 'ioniq-5~2027~CA393';
		await page.goto(`/search?vin=7YAKR4DA8VY083865&make=hyundai&ref=${ref}`);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('7YAKR4DA8VY083865');
		await expect(dialog).toContainText('MSRP');
		await expect(page.getByRole('button', { name: /Comparator \(/ })).toHaveCount(0);
		expect(inventoryCalls).toEqual([]);

		// A11Y-001 / URL-008: initial focus lands on the dialog container (tabindex="-1"), not a button.
		const activeInfo = await page.evaluate(() => ({
			role: document.activeElement?.getAttribute('role'),
			tabIndex: document.activeElement?.getAttribute('tabindex')
		}));
		expect(activeInfo.role).toBe('dialog');
		expect(activeInfo.tabIndex).toBe('-1');

		// Closing standalone Window Sticker ends at `/` via replaceState.
		await page.keyboard.press('Escape');
		await expect(dialog).toBeHidden();
		await expect(page).toHaveURL(/\/$/);

		// 2. Bare VIN link without make exercises WMI fallback -> 404 shows "This vehicle is no longer listed".
		await page.goto('/search?vin=KM8KRDDF0SU000404');
		await expect(page.getByRole('dialog')).toBeVisible();
		await expect(page.getByRole('dialog')).toContainText('This vehicle is no longer listed');
		await expect(page.getByRole('dialog').getByRole('link', { name: 'Start a search' })).toHaveAttribute(
			'href',
			'/'
		);
		expect(inventoryCalls).toEqual([]);

		// 3. Upstream 503 on VIN detail shows retryable error, NEVER "no longer listed" (URL-008, DET-005).
		await page.goto(`/search?vin=KM8KRDDF0SU000503&make=hyundai&ref=${ref}`);
		await expect(page.getByRole('dialog')).toBeVisible();
		await expect(page.getByRole('dialog').getByRole('button', { name: 'Retry' })).toBeVisible();
		await expect(page.getByRole('dialog')).not.toContainText('no longer listed');

		// 4. Malformed VIN redirects to `/`.
		await page.goto('/search?vin=BAD');
		await expect(page).toHaveURL(/\/$/);
	});

	test('no-inventory card (ZIP 00501), invalid links (zip=abc, radius=300), and legacy year URLs', async ({
		page
	}) => {
		await installOfflineRoutes(page);

		// 1. No-inventory state (RES-007): ZIP 00501 returns empty fixture -> radius action buttons.
		await page.goto('/inventory/hyundai/ioniq-5?zip=00501&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		const radiusGroup = page.getByRole('group', { name: 'Search radius in miles' });
		await expect(radiusGroup.getByRole('button', { name: '10', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '25', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '50', exact: true })).toBeEnabled();
		await expect(radiusGroup.getByRole('button', { name: '100', exact: true })).toBeEnabled();
		await expect(radiusGroup.getByRole('button', { name: '250', exact: true })).toBeEnabled();

		// Pressing 100 runs search at radius=100 and pushes history; Back returns to radius=25 (RES-007, URL-004).
		await radiusGroup.getByRole('button', { name: '100', exact: true }).click();
		await expect(page).toHaveURL(/zip=00501&radius=100/);
		await expect(radiusGroup.getByRole('button', { name: '100', exact: true })).toBeDisabled();
		await page.goBack();
		await expect(page).toHaveURL(/zip=00501&radius=25/);

		// 2. Invalid zip & radius in link (URL-002): shows both messages, makes 0 requests, keeps URL.
		const badRequests: string[] = [];
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) badRequests.push(req.url());
		});
		await page.goto('/inventory/hyundai/ioniq-5?zip=abc&radius=300');
		await expect(page.getByText('Please enter a valid US ZIP Code.')).toBeVisible();
		await expect(page.getByText('Choose a search radius.')).toBeVisible();
		expect(badRequests).toEqual([]);
		expect(page.url()).toContain('zip=abc&radius=300');

		// 3. Legacy in-window year URL with matching vehicles (2027) keeps years=2027 in canonical URL (URL-003).
		await page.goto('/inventory/2027/hyundai/ioniq-5?zipcode=90210&radius=25');
		await expect((await resultRows(page)).first()).toBeVisible();
		await expect(page).toHaveURL(/\/inventory\/hyundai\/ioniq-5\?zip=90210&radius=25.*years=2027/);
		await expect(page).toHaveTitle('Hyundai IONIQ 5 Inventory | The EV Finder');

		// 3b. Legacy in-window year URL with 0 matching vehicles (2026) prunes years=2026 with notice (FLT-006).
		await page.goto('/inventory/2026/hyundai/ioniq-5?zipcode=90210&radius=25');
		await expect(page.getByText('No 2026 listings were found; showing all model years.')).toBeVisible();
		await expect(page).toHaveURL(/\/inventory\/hyundai\/ioniq-5\?zip=90210&radius=25/);

		// 4. Legacy out-of-window year URL redirects 301 to yearless URL without years filter.
		await page.goto('/inventory/2023/hyundai/ioniq-5?zipcode=90210&radius=25');
		await expect(page).toHaveURL(/\/inventory\/hyundai\/ioniq-5\?zip=90210&radius=25/);
		expect(page.url()).not.toContain('years=2023');

		// 5. Legacy pre-path query URL (URL-006) redirects to canonical yearless URL.
		await page.goto('/?y=2027&m=Ioniq%25205&z=90210&r=25');
		await expect((await resultRows(page)).first()).toBeVisible();
		await expect(page).toHaveURL(/\/inventory\/hyundai\/ioniq-5\?zip=90210&radius=25.*years=2027/);

		// 6. Branded 404 returns real HTTP 404 (URL-007).
		const res404 = await page.goto('/does-not-exist');
		expect(res404?.status()).toBe(404);
		await expect(page.getByText(/wrong turn/i)).toBeVisible();
	});

	test('Comparator: star across views, floating bar + dismiss X, modal, Back close, Clear all, zero-ZIP localStorage', async ({
		page
	}) => {
		await installOfflineRoutes(page);

		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		const rows = await resultRows(page);
		await expect(rows.nth(2)).toBeVisible();

		// Star first two IONIQ 5 vehicles.
		await rows.nth(0).getByRole('button', { name: /Add to Comparator/ }).click();
		await rows.nth(1).getByRole('button', { name: /Add to Comparator/ }).click();

		const floatingCompBtn = page.locator('button.btn-volt', { hasText: 'Comparator (2)' });
		await expect(floatingCompBtn).toBeVisible();
		await expect(page).toHaveURL(/pins=/);

		// Verify NFR-004 / VIEW-006: localStorage evf.pins.v1 has ONLY 4 keys and ZERO ZIP anywhere.
		const storageAudit = await page.evaluate(() => {
			const pinsRaw = localStorage.getItem('evf.pins.v1');
			const allValues = Object.entries(localStorage)
				.map(([k, v]) => `${k}=${v}`)
				.join(';');
			return { pins: pinsRaw ? JSON.parse(pinsRaw) : null, allValues };
		});
		expect(Array.isArray(storageAudit.pins)).toBe(true);
		expect(storageAudit.pins).toHaveLength(2);
		for (const pin of storageAudit.pins) {
			expect(Object.keys(pin).sort()).toEqual(['makeSlug', 'modelSlug', 'savedAt', 'vin']);
		}
		expect(storageAudit.allValues).not.toContain('90210');

		// Dismiss floating bar via X -> bar hides, but starred vehicles remain starred!
		await page.getByRole('button', { name: /Hide Comparator bar/ }).click();
		await expect(floatingCompBtn).toBeHidden();
		await expect(rows.nth(0).getByRole('button', { name: /Remove from Comparator/ })).toBeVisible();

		// Starring a 3rd vehicle brings the floating bar back.
		await rows.nth(2).getByRole('button', { name: /Add to Comparator/ }).click();
		const floatingCompBtn3 = page.locator('button.btn-volt', { hasText: 'Comparator (3)' });
		await expect(floatingCompBtn3).toBeVisible();

		// Open Comparator modal and verify side-by-side table, URL-004 Back close, Share link, and Clear all.
		await floatingCompBtn3.click();
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('Compare 3 of 5 VINs');
		await expect(page).toHaveURL(/compare=1/);
		await expect(dialog.getByRole('button', { name: 'Share Comparator link' })).toBeVisible();

		// VIEW-006: VIN row uses site sans font at table size (not monospace), 17 contiguous chars,
		// per-VIN Copy button copies raw VIN, equal column widths, identical 16:10 media boxes,
		// responsive thumb srcset (480/960), and interior color swatches (no hatched disc).
		const thumbImg = dialog.locator('.media.thumb img.render').first();
		await expect(thumbImg).toHaveAttribute('src', /wid=480&fmt=webp-alpha/);
		await expect(thumbImg).toHaveAttribute('srcset', /wid=480.*1x.*wid=960.*2x/);

		const vinSpans = dialog.locator('[data-comparator-vin]');
		await expect(vinSpans).toHaveCount(3);
		const comparatorAudit = await dialog.evaluate((dlg) => {
			const vins = [...dlg.querySelectorAll('[data-comparator-vin]')];
			const firstVin = vins[0] as HTMLElement | undefined;
			const trimRow = [...dlg.querySelectorAll('tbody tr')].find(
				(tr) => tr.querySelector('th')?.textContent?.trim() === 'Trim'
			);
			const trimCell = trimRow?.querySelector('td') as HTMLElement | null;
			const vinStyle = firstVin ? getComputedStyle(firstVin) : null;
			const trimStyle = trimCell ? getComputedStyle(trimCell) : null;
			const colWidths = [...dlg.querySelectorAll('thead th.vcol')].map((el) =>
				Math.round(el.getBoundingClientRect().width)
			);
			const mediaBoxes = [...dlg.querySelectorAll('thead .media')].map((el) => {
				const r = el.getBoundingClientRect();
				return { w: Math.round(r.width), h: Math.round(r.height) };
			});
			const interiorRow = [...dlg.querySelectorAll('tbody tr')].find(
				(tr) => tr.querySelector('th')?.textContent?.trim() === 'Interior'
			);
			const hatchedInteriorChips = interiorRow?.querySelectorAll('.chip.none').length ?? -1;
			return {
				texts: vins.map((v) => v.textContent ?? ''),
				vinFont: vinStyle?.fontFamily ?? '',
				trimFont: trimStyle?.fontFamily ?? '',
				vinSize: vinStyle?.fontSize ?? '',
				trimSize: trimStyle?.fontSize ?? '',
				colWidths,
				mediaBoxes,
				hatchedInteriorChips
			};
		});
		for (const vinText of comparatorAudit.texts) {
			expect(vinText).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
		}
		expect(comparatorAudit.vinFont).toBe(comparatorAudit.trimFont);
		expect(comparatorAudit.vinFont.toLowerCase()).not.toContain('mono');
		expect(comparatorAudit.vinFont.toLowerCase()).not.toContain('inconsolata');
		expect(comparatorAudit.vinSize).toBe(comparatorAudit.trimSize);
		expect(Math.max(...comparatorAudit.colWidths) - Math.min(...comparatorAudit.colWidths)).toBeLessThanOrEqual(1);
		expect(
			Math.max(...comparatorAudit.mediaBoxes.map((b) => b.w)) -
				Math.min(...comparatorAudit.mediaBoxes.map((b) => b.w))
		).toBeLessThanOrEqual(1);
		expect(
			Math.max(...comparatorAudit.mediaBoxes.map((b) => b.h)) -
				Math.min(...comparatorAudit.mediaBoxes.map((b) => b.h))
		).toBeLessThanOrEqual(1);
		expect(comparatorAudit.hatchedInteriorChips).toBe(0);

		const firstVinText = comparatorAudit.texts[0];
		await page.evaluate(() => {
			(window as unknown as { __copiedVin?: string }).__copiedVin = '';
			Object.defineProperty(navigator, 'clipboard', {
				configurable: true,
				value: {
					writeText: async (text: string) => {
						(window as unknown as { __copiedVin?: string }).__copiedVin = text;
					}
				}
			});
		});
		await dialog.getByRole('button', { name: `Copy VIN ${firstVinText}` }).click();
		const copiedVin = await page.evaluate(
			() => (window as unknown as { __copiedVin?: string }).__copiedVin ?? ''
		);
		expect(copiedVin).toBe(firstVinText);

		// URL-004: Browser Back closes the Comparator and keeps the results + starred vehicles.
		await page.goBack();
		await expect(dialog).toBeHidden();
		await expect((await resultRows(page)).first()).toBeVisible();
		await expect(floatingCompBtn3).toBeVisible();

		// Re-open Comparator and Clear all.
		await floatingCompBtn3.click();
		await expect(dialog).toBeVisible();
		await dialog.getByRole('button', { name: 'Clear all' }).click();
		await expect(page.locator('button.btn-volt', { hasText: /Comparator \(/ })).toHaveCount(0);
	});

	test('native-viewport NFR-005 zero overflow & no focus zoom (real-device safe, no setViewportSize)', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		await page.goto('/');
		await expect(page.getByLabel('ZIP code')).toBeVisible();
		await assertZeroHorizontalOverflow(page, 'native-landing');

		const isMobile = await page.evaluate(() => window.innerWidth <= 430);
		if (isMobile) {
			await assertNoFocusZoomAndMinFontSize(page, 'native-landing');
		}

		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect((await resultRows(page)).first()).toBeVisible();
		await assertZeroHorizontalOverflow(page, 'native-results-compare');
		if (isMobile) {
			await assertNoFocusZoomAndMinFontSize(page, 'native-results-compare');
		}

		await openFirstVehicle(page);
		await expect(page.getByRole('dialog')).toBeVisible();
		await expect(page.getByRole('dialog')).toContainText('MSRP');
		await assertZeroHorizontalOverflow(page, 'native-window-sticker');
	});

	test('collapsible filter sections persist in sessionStorage across searches and Price shows range summary', async ({
		page,
		browser
	}) => {
		await installOfflineRoutes(page);

		const filtersRoot = async (target: Page): Promise<Locator> => {
			const toggle = target.locator('[data-filters-toggle]');
			if (await isWideLayout(target)) {
				if ((await toggle.getAttribute('aria-expanded')) !== 'true') {
					await toggle.click();
				}
				const aside = target.getByRole('complementary', { name: 'Filters' });
				await expect(aside).toBeVisible();
				return aside;
			}
			await toggle.click();
			const dlg = target.getByRole('dialog');
			await expect(dlg).toBeVisible();
			return dlg;
		};

		// 1. Price header shows range summary ("≤ $45,000" / "$42,000–$45,000"), never "1 on", even when collapsed.
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table&price=-45000');
		await expect((await resultRows(page)).first()).toBeVisible();
		const panel1 = await filtersRoot(page);

		const priceToggle = panel1.getByRole('button', { name: /^Price/i });
		await expect(priceToggle).toHaveAttribute('aria-expanded', 'true');
		await expect(priceToggle).toContainText('≤ $45,000');
		await expect(priceToggle).not.toContainText(/1\s*on/i);

		// Collapse Price -> range summary stays visible on the header while slider hides,
		// and aria-controls still resolves to a hidden element in the DOM (WAI-ARIA 1.2).
		await priceToggle.click();
		await expect(priceToggle).toHaveAttribute('aria-expanded', 'false');
		await expect(priceToggle).toContainText('≤ $45,000');
		await expect(panel1.getByRole('slider', { name: 'Maximum price' })).toHaveCount(0);
		const priceControlsId = await priceToggle.getAttribute('aria-controls');
		expect(priceControlsId).toBeTruthy();
		await expect(page.locator(`#${priceControlsId}`)).toHaveAttribute('hidden', '');

		// Re-expand Price and reset -> range summary disappears.
		await priceToggle.click();
		await expect(priceToggle).toHaveAttribute('aria-expanded', 'true');
		await panel1.getByRole('button', { name: 'Reset', exact: true }).click();
		await expect(priceToggle).not.toContainText('$');

		// Two-ended range shows "$42,000–$45,000".
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table&price=42000-45000');
		await expect((await resultRows(page)).first()).toBeVisible();
		const panel2 = await filtersRoot(page);
		await expect(panel2.getByRole('button', { name: /^Price/i })).toContainText('$42,000–$45,000');

		// 2. Select an exterior color, then collapse "Exterior color": selection stays active and persists across a new search.
		await panel2.getByRole('button', { name: /^Blue\s+\d+$/ }).click();
		const colorToggle = panel2.getByRole('button', { name: /^Exterior color/i });
		await expect(colorToggle).toContainText('1 on');
		await colorToggle.click();
		await expect(colorToggle).toHaveAttribute('aria-expanded', 'false');
		await expect(colorToggle).toContainText('1 on');
		await expect(page).toHaveURL(/color=BLUE/);

		const storedCollapse = await page.evaluate(() => ({
			session: sessionStorage.getItem('evf.facets.collapsed.v1'),
			local: localStorage.getItem('evf.facets.collapsed.v1')
		}));
		expect(JSON.parse(storedCollapse.session ?? '[]')).toContain('color');
		expect(storedCollapse.local).toBeNull();

		// Run a new search (radius=50) in the same tab session -> "Exterior color" stays collapsed!
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=50&view=table');
		await expect((await resultRows(page)).first()).toBeVisible();
		const panel3 = await filtersRoot(page);
		await expect(panel3.getByRole('button', { name: /^Exterior color/i })).toHaveAttribute(
			'aria-expanded',
			'false'
		);

		// 3. A fresh browser context starts a new session with "Exterior color" expanded.
		const vp = page.viewportSize();
		const freshContext = await browser.newContext(vp ? { viewport: vp } : undefined);
		try {
			const freshPage = await freshContext.newPage();
			await installOfflineRoutes(freshPage);
			await freshPage.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect((await resultRows(freshPage)).first()).toBeVisible();
			const freshPanel = await filtersRoot(freshPage);
			await expect(freshPanel.getByRole('button', { name: /^Exterior color/i })).toHaveAttribute(
				'aria-expanded',
				'true'
			);
		} finally {
			await freshContext.close();
		}
	});

	test('0-inventory model chip is selectable with ONLY, shows per-model empty message, and Clear filters resets it', async ({
		page
	}) => {
		await installOfflineRoutes(page);

		// Multi-model search: IONIQ 5 returns 14 vehicles; IONIQ 6 returns 0 vehicles from offline fixture server.
		await page.goto('/search?models=hyundai/ioniq-5,hyundai/ioniq-6&zip=90210&radius=25&view=table');
		await expect((await resultRows(page)).first()).toBeVisible();

		// Interior swatches are resolved server-side (no hatched disc on known Hyundai interior colors).
		if (await isWideLayout(page)) {
			const firstInteriorChip = page.locator('tbody tr').first().locator('td').nth(2).locator('.chip').nth(1);
			await expect(firstInteriorChip).not.toHaveClass(/\bnone\b/);
		}

		// The 0-vehicle IONIQ 6 chip is clickable for ONLY isolation.
		const zeroOnlyBtn = page.getByRole('button', { name: 'Show only Hyundai IONIQ 6' });
		await expect(zeroOnlyBtn).toBeVisible();
		await expect(zeroOnlyBtn).toHaveAttribute('aria-pressed', 'false');
		await zeroOnlyBtn.click();

		await expect(page).toHaveURL(/only=hyundai\/ioniq-6/);
		await expect(page.getByRole('button', { name: 'Show all models' })).toHaveAttribute('aria-pressed', 'true');
		await expect(page.getByText('No Hyundai IONIQ 6 vehicles within 25 miles')).toBeVisible();

		// Clear filters resets ONLY isolation and restores IONIQ 5 vehicles.
		await page.getByRole('button', { name: 'Clear filters' }).click();
		await expect(page).not.toHaveURL(/only=/);
		await expect((await resultRows(page)).first()).toBeVisible();
	});

	test('non-LA search (10001 NYC) renders Overture-resolved dealer pins and attribution with zero ZIP leakage', async ({
		page,
		browserName
	}) => {
		await installOfflineRoutes(page);

		const externalUrls: string[] = [];
		page.on('request', (req) => {
			const url = req.url();
			if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)) externalUrls.push(url);
		});

		await page.goto('/inventory/hyundai/ioniq-5?zip=10001&radius=50&view=map');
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
			const originMarker = page.locator('[data-origin-zip="10001"]');
			await expect(originMarker).toBeVisible();
			await expect(originMarker).toContainText('10001');

			// Multiple NYC/NJ/CT dealers resolved via offline Overture registry (zero LA overrides).
			const dealerPins = page.locator('button.evf-pin');
			await expect(dealerPins.first()).toBeVisible();
			expect(await dealerPins.count()).toBeGreaterThanOrEqual(5);
			await expect(dealerPins.first()).toHaveAttribute('data-precision', 'ADDRESS');

			// Map centers in NYC metro area (near 40.75, -74.00) and includes Overture Maps attribution.
			await expect(mapRegion).toHaveAttribute('data-map-center', /^-?\d+\.\d+,-?\d+\.\d+$/);
			const [centerLat, centerLng] = ((await mapRegion.getAttribute('data-map-center')) ?? '')
				.split(',')
				.map(Number);
			expect(centerLat).toBeGreaterThan(40.0);
			expect(centerLat).toBeLessThan(41.6);
			expect(centerLng).toBeGreaterThan(-75.2);
			expect(centerLng).toBeLessThan(-73.0);

			await expect(page.locator('.maplibregl-ctrl-attrib')).toContainText('Overture Maps');
		}

		// SRCH-007: search ZIP 10001 never sent to external tile/style/CDN hosts.
		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 10001: ${extUrl}`).not.toContain('10001');
		}
	});
});

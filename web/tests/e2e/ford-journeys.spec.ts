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

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test, type Locator, type Page } from '@playwright/test';
import {
	assertNoFocusZoomAndMinFontSize,
	assertZeroHorizontalOverflow,
	installOfflineRoutes
} from './helpers.ts';

/**
 * Ford (Mustang Mach-E) journey on the offline cassette fixture server:
 * landing picker -> search -> Compare / Builds / Map -> Window Sticker -> outbound links.
 * Ford disclosures surface through make-agnostic API fields only: meta.disclaimers next to MSRP,
 * meta.scopeLabel, the UPSTREAM_WINDOW_CAP notice, and the FordDirect window-sticker link.
 */

const FORD_RENDER_WEBP = readFileSync(
	resolve(import.meta.dirname, '../fixtures/2021-mustang-mache-3-480.webp')
);

const FORD_DISCLAIMER =
	'MSRP excludes destination/delivery charge, taxes, title, license, and dealer fees. Dealer sets actual price. See dealer for details.';

async function isWideLayout(page: Page): Promise<boolean> {
	return page.evaluate(() => window.innerWidth >= 1024);
}

async function resultRows(page: Page): Promise<Locator> {
	return (await isWideLayout(page))
		? page.locator('tbody tr')
		: page.getByRole('list', { name: 'Vehicles' }).locator('li');
}

/** Ford renders hotlink from build.ford.com (declared image host), served offline like the Hyundai CDN images. */
async function installFordOfflineRoutes(page: Page): Promise<string[]> {
	const externalHosts = await installOfflineRoutes(page);
	await page.route(/^https?:\/\/build\.ford\.com\//i, (route) =>
		route.fulfill({ status: 200, contentType: 'image/webp', body: FORD_RENDER_WEBP })
	);
	return externalHosts;
}

type CspWindow = Window & { __cspViolations?: string[] };

test.describe('Ford Mustang Mach-E journey', () => {
	test('landing picker -> search -> Compare / Builds / Map -> Window Sticker -> outbound links', async ({
		page,
		browserName
	}) => {
		const externalHosts = await installFordOfflineRoutes(page);

		const consoleErrors: string[] = [];
		page.on('console', (msg) => {
			if (msg.type() === 'error') consoleErrors.push(msg.text());
		});
		await page.addInitScript(() => {
			const cspWindow: CspWindow = window;
			const violations: string[] = [];
			cspWindow.__cspViolations = violations;
			document.addEventListener('securitypolicyviolation', (ev) => {
				violations.push(`${ev.violatedDirective}:${ev.blockedURI}`);
			});
		});

		const inventoryRequests: string[] = [];
		const externalUrls: string[] = [];
		page.on('request', (req) => {
			const url = req.url();
			if (url.includes('/api/v1/inventory/')) inventoryRequests.push(url);
			if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)) externalUrls.push(url);
		});

		// Landing: both Ford nameplates are selectable.
		await page.goto('/');
		await page.locator('[data-model-picker]').first().click();
		const catalogSearch = page.getByRole('searchbox', { name: 'Search the EV catalog' });
		await expect(catalogSearch).toBeVisible();
		await catalogSearch.fill('E-Transit');
		await expect(
			page.locator('li > button[aria-pressed]', { hasText: 'Ford E-Transit' })
		).toBeVisible();
		await catalogSearch.fill('Ford');
		// The catalog row carries aria-pressed; the selected-chip "Remove ..." button shares the same name.
		const macheRow = page.locator('li > button[aria-pressed]', { hasText: 'Ford Mustang Mach-E' });
		await expect(macheRow).toBeVisible();
		await macheRow.click();
		// The picker may close on a pick, and the landing default may still be selected alongside Ford;
		// end with Ford as the only selected vehicle, whatever the default is.
		const trigger = page.locator('[data-model-picker]').first();
		for (let attempt = 0; attempt < 3; attempt++) {
			if (await catalogSearch.isVisible()) {
				const removeOthers = page.getByRole('button', { name: /^Remove (?!Ford )/ });
				while ((await removeOthers.count()) > 0) await removeOthers.first().click();
				await page.getByRole('button', { name: /^Done/ }).last().click();
			}
			if ((await trigger.textContent())?.includes('1 of 5')) break;
			await trigger.click();
		}
		await expect(catalogSearch).toBeHidden();
		await expect(trigger).toContainText('1 of 5');
		await expect(trigger).toContainText('Mustang Mach-E');

		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search' }).click();

		// Search -> Ford Compare view served from cassettes with exactly one inventory request.
		await expect(page).toHaveURL(/\/inventory\/ford\/mustang-mach-e\?zip=90210&radius=\d+/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(0);
		expect(inventoryRequests.length).toBe(1);

		// Disclosures via make-agnostic fields: 50-vehicle window notice and the pricing disclaimer trigger next to MSRP.
		const capNotice = page.locator('[data-warning-code="UPSTREAM_WINDOW_CAP"]');
		await expect(capNotice).toBeVisible();
		await expect(capNotice).toContainText('Showing the nearest 50 vehicles.');
		// The scope label is disclosed in the Window Sticker footer, not as a top-of-results banner.
		await expect(page.locator('[data-notice="scope-label"]')).toHaveCount(0);
		const disclaimerBtn = page.getByRole('button', { name: 'Pricing disclaimer' }).first();
		await expect(disclaimerBtn).toBeVisible();
		await disclaimerBtn.click();
		await expect(page.getByText(FORD_DISCLAIMER).first()).toBeVisible();
		await page.keyboard.press('Escape');

		// Builds view: Ford renders hotlinked from build.ford.com only (never proxied: image_policy=hotlink_only).
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toHaveAttribute('src', /^https:\/\/build\.ford\.com\//);

		// Dealers + Map: Overture-resolved ADDRESS-precision dealer pins, origin marker, zero CSP violations.
		await page.getByRole('tab', { name: 'Dealers' }).click();
		await expect(page).toHaveURL(/view=dealers/);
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
			expect(await dealerPins.first().getAttribute('data-precision')).toBe('ADDRESS');
		}
		for (const extUrl of externalUrls) {
			// ZIP code is never sent to external tile/style/image hosts.
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		const cspViolations = await page.evaluate(() => (window as CspWindow).__cspViolations ?? []);
		expect(cspViolations).toEqual([]);

		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		expect(inventoryRequests.length).toBe(1);

		// Window Sticker: VIN, MSRP with the Ford disclaimer, FordDirect PDF link, dealer listing; never fetched server-side.
		if (await isWideLayout(page)) {
			await page.locator('tbody tr').first().click();
		} else {
			await page
				.getByRole('button', { name: /Open details/ })
				.first()
				.click();
		}
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(page).toHaveURL(/vin=[A-HJ-NPR-Z0-9]{17}/);
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^3FM[A-HJ-NPR-Z0-9]{14}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		await expect(dialog).toContainText(FORD_DISCLAIMER);
		await expect(dialog).toContainText('Scope: participating Ford dealers');
		await expect(dialog.getByRole('link', { name: 'Window sticker (PDF)' })).toHaveAttribute(
			'href',
			`https://www.windowsticker.forddirect.com/windowsticker.pdf?vin=${firstVin}`
		);
		const dealerLink = dialog.getByRole('link', { name: 'Dealer listing' });
		await expect(dealerLink).toHaveAttribute(
			'href',
			new RegExp(`^https://www\\.ford\\.com/inventory/details/mach-e/vin/${firstVin}/`)
		);
		await expect(dialog.getByRole('link', { name: 'Online purchase' })).toHaveCount(0);
		// Every footer CTA link must wrap cleanly rather than crushing text past its button border.
		const footerOverflows = await dialog.locator('a.btn-volt, a.btn-ghost').evaluateAll((els) =>
			els
				.filter((el) => el.scrollWidth > el.clientWidth + 1)
				.map((el) => ({
					text: el.textContent?.trim(),
					scrollWidth: el.scrollWidth,
					clientWidth: el.clientWidth
				}))
		);
		expect(footerOverflows, 'Window Sticker footer button text overflowed its box').toEqual([]);
		// The sticker drawer and the Ford Compare rows never overflow the viewport or zoom on focus.
		await assertZeroHorizontalOverflow(page, 'ford-window-sticker');
		const isPhone = (page.viewportSize()?.width ?? 1280) <= 430;
		if (isPhone) await assertNoFocusZoomAndMinFontSize(page, 'ford-window-sticker');

		// Back keeps the results and no refetch.
		await page.goBack();
		await expect(dialog).toBeHidden();
		await expect((await resultRows(page)).first()).toBeVisible();
		expect(inventoryRequests.length).toBe(1);
		await assertZeroHorizontalOverflow(page, 'ford-results-compare');
		expect(consoleErrors).toEqual([]);

		// Only analytics, the declared Ford image host, and the configured basemap are contacted.
		for (const host of externalHosts) {
			expect(
				host === 'build.ford.com' ||
					host.includes('plausible.io') ||
					host === 'basemaps.cartocdn.com' ||
					host.endsWith('.basemaps.cartocdn.com'),
				`Unexpected third-party host: ${host}`
			).toBe(true);
		}
	});
});

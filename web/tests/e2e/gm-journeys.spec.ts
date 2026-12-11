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
import { installOfflineRoutes, openFirstVehicle, resultRows } from './helpers.ts';

interface GmMake {
	make: string;
	slug: string;
	model: string;
	modelSlug: string;
	/** Hotlinked configurator render host for the brand ([UPS-010], image_policy hotlink_only). */
	imageHost: string;
	/** Catalog text of a disabled model that must not be offered. */
	held?: string;
}

const GM_MAKES: GmMake[] = [
	{
		make: 'Chevrolet',
		slug: 'chevrolet',
		model: 'Equinox EV',
		modelSlug: 'equinox-ev',
		imageHost: 'cgi.chevrolet.com',
		held: 'Brightdrop'
	},
	{
		make: 'GMC',
		slug: 'gmc',
		model: 'Sierra EV',
		modelSlug: 'sierra-ev',
		imageHost: 'cgi.gmc.com'
	},
	{
		make: 'Cadillac',
		slug: 'cadillac',
		model: 'LYRIQ',
		modelSlug: 'lyriq',
		imageHost: 'cgi.cadillac.com'
	}
];

// GM dealers carry only a ZIP+4, so pins come from the offline ZCTA registry (UPS-011).
const GM_PRECISION = 'ZIP';

for (const gm of GM_MAKES) {
	test.describe(`${gm.make} journey (GM AEC, offline cassettes)`, () => {
		test('picker -> search -> Builds · Map · Compare -> Window Sticker -> outbound links', async ({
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
			page.on('request', (req) => {
				if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
			});

			// Landing picker: pick the GM model, then drop every other preselected vehicle.
			await page.goto('/');
			const pickerSearch = page.getByRole('searchbox', { name: 'Search the EV catalog' });
			await page.locator('[data-model-picker]').click();
			await pickerSearch.fill(gm.model);
			await page
				.getByRole('button', { pressed: false, name: new RegExp(`^${gm.make} ${gm.model}(?!-)\\b`) })
				.first()
				.click();
			// Drop every preselected vehicle except the one under test (the default model may share the make).
			const target = `${gm.make} ${gm.model}`;
			const otherPicks = page.getByRole('button', { name: new RegExp(`^Remove (?!${target}$)`) });
			while (await otherPicks.count()) {
				const before = await otherPicks.count();
				await otherPicks.first().click();
				if ((await otherPicks.count()) === before) break;
			}
			await expect(page.getByRole('button', { name: /^Remove / })).toHaveCount(1);
			await expect(page.getByRole('button', { name: `Remove ${target}` })).toBeVisible();
			if (gm.held) {
				await pickerSearch.fill(gm.held);
				await expect(page.getByText(`No EVs match “${gm.held}”.`)).toBeVisible();
			}
			await page.keyboard.press('Escape');
			await expect(pickerSearch).toBeHidden();

			await page.getByLabel('ZIP code').fill('90210');
			await page.getByRole('button', { name: 'Search' }).click();
			await expect(page).toHaveURL(
				new RegExp(`/inventory/${gm.slug}/${gm.modelSlug}\\?zip=90210&radius=25(&|$)`)
			);
			const rows = await resultRows(page);
			await expect(rows.first()).toBeVisible();
			expect(await rows.count()).toBeGreaterThan(0);
			expect(inventoryRequests).toHaveLength(1);

			// Builds view renders the brand's hotlinked configurator image.
			await page.getByRole('tab', { name: 'Builds' }).click();
			await expect(page).toHaveURL(/view=builds/);
			const cardImg = page.locator('.media.card img.render').first();
			await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${gm.imageHost.replace(/\./g, '\\.')}/`));

			// Map view: origin marker and ZIP-precision dealer pins (UPS-011).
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
				await expect(page.locator('[data-origin-zip="90210"]')).toBeVisible();
				const pins = page.locator('button.evf-pin');
				await expect(pins.first()).toBeVisible();
				await expect(pins.first()).toHaveAttribute('data-precision', GM_PRECISION);
			}

			await page.getByRole('tab', { name: 'Compare' }).click();
			await expect(page).toHaveURL(/view=table/);
			await expect((await resultRows(page)).first()).toBeVisible();
			expect(inventoryRequests).toHaveLength(1);

			// Window Sticker: GM AEC detail (EPA range, dealer) plus outbound links that leave the app safely.
			await openFirstVehicle(page);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			const vin = new URL(page.url()).searchParams.get('vin') ?? '';
			expect(vin).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
			await expect(dialog).toContainText(vin);
			await expect(dialog).toContainText('MSRP');
			await expect(dialog.getByRole('heading', { name: 'Drivetrain & range' })).toBeVisible();
			await expect(dialog.getByRole('heading', { name: 'Dealer', exact: true })).toBeVisible();
			const outbound = dialog.getByRole('link', { name: /Directions|Dealer listing/ }).first();
			await expect(outbound).toHaveAttribute('target', '_blank');
			await expect(outbound).toHaveAttribute('rel', 'noopener noreferrer');

			await page.goBack();
			await expect(dialog).toBeHidden();
			await expect((await resultRows(page)).first()).toBeVisible();

			const csp = await page.evaluate(
				() => (window as unknown as { __cspViolations: string[] }).__cspViolations
			);
			expect(csp).toEqual([]);
			expect(consoleErrors).toEqual([]);
			for (const host of externalHosts) {
				expect(
					host === gm.imageHost ||
						host === 'plausible.io' ||
						host === 'basemaps.cartocdn.com' ||
						host.endsWith('.basemaps.cartocdn.com'),
					`Unexpected third-party host: ${host}`
				).toBe(true);
			}
		});
	});
}

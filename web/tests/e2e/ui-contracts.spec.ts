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
import { installOfflineRoutes } from './helpers.ts';

/**
 * Make-agnostic UI contract tests:
 * - meta.disclaimers rendered next to MSRP with interactive popover
 * - meta.scopeLabel and UPSTREAM_WINDOW_CAP notices
 * - links.windowSticker (PDF label) and links.onlineSales in Window Sticker drawer
 * - per-make partial-failure notice with working Retry in multi-make searches
 */
test.describe('Make-agnostic UI contracts', () => {
	test('renders meta.disclaimers next to MSRP, scopeLabel, UPSTREAM_WINDOW_CAP, windowSticker & onlineSales links', async ({
		page
	}) => {
		const vin = '7YAKR4DA8VY083865';
		const disclaimerText = 'Dealer sets actual price. Excludes destination, tax, and title.';
		const scopeText = 'Participating online sales dealers';
		const stickerUrl = 'https://cdn.example.test/monroney/7YAKR4DA8VY083865.pdf';
		const onlineUrl = 'https://buy.example.test/checkout/7YAKR4DA8VY083865';
		const vdpUrl = 'https://dealer.example.test/vdp/7YAKR4DA8VY083865';

		await page.route('**/api/v1/inventory/hyundai/ioniq-5*', async (route) => {
			const res = await route.fetch();
			const json = await res.json();
			json.meta.disclaimers = [disclaimerText];
			json.meta.scopeLabel = scopeText;
			json.meta.totalsAllowed = false;
			json.meta.totalReported = null;
			json.meta.warnings = [
				{
					code: 'UPSTREAM_WINDOW_CAP',
					message: `Showing the nearest ${json.vehicles.length} vehicles.`,
					params: { returned: json.vehicles.length, cap: 12 }
				}
			];
			// Exercise MSRP-only row with all three outbound link types, placed first by distance.
			if (json.vehicles.length > 0) {
				json.vehicles[0].id = vin;
				json.vehicles[0].vin = vin;
				json.vehicles[0].distanceMiles = 0.1;
				json.vehicles[0].pricing = { advertised: null };
				json.vehicles[0].links = {
					dealerVehiclePage: vdpUrl,
					windowSticker: stickerUrl,
					onlineSales: onlineUrl
				};
				json.vehicles[0].attribution = null;
			}
			await route.fulfill({ response: res, json });
		});

		await page.route(`**/api/v1/vin/hyundai/${vin}*`, async (route) => {
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({
					id: vin,
					vin,
					listing: {
						id: vin,
						vin,
						make: 'Hyundai',
						makeSlug: 'hyundai',
						model: 'IONIQ 5',
						modelSlug: 'ioniq-5',
						modelVariant: null,
						modelYear: 2027,
						trim: 'Limited',
						exteriorColor: 'Atlas White',
						exteriorColorFamily: 'WHITE',
						exteriorSwatchHex: '#f2f2ef',
						interiorColor: 'Black',
						interiorSwatchHex: '#1c1d20',
						drivetrain: 'AWD',
						drivetrainLabel: 'All Wheel Drive',
						msrp: 56000,
						pricing: { advertised: null },
						availability: { status: 'IN_STOCK', label: 'Dealer Stock', date: null },
						seller: { type: 'DEALER' },
						dealerCode: 'hyundai:CA393',
						upstreamDaysOnLot: null,
						media: { primary: null, hotlinkOnly: true },
						links: {
							dealerVehiclePage: vdpUrl,
							windowSticker: stickerUrl,
							onlineSales: onlineUrl
						},
						attribution: {
							disclaimer: disclaimerText,
							sourceLabel: scopeText
						},
						dealer: {
							name: 'Keyes Hyundai Of Van Nuys',
							code: 'CA393',
							address: '5746 Van Nuys Blvd',
							city: 'Van Nuys',
							state: 'CA',
							zip: '91401',
							geo: { lat: 34.17473, lon: -118.44861, precision: 'ADDRESS' }
						},
						retrievedAt: '2026-12-08T12:00:00Z'
					},
					items: [{ section: 'Pricing', label: 'MSRP', value: '$56,000' }],
					links: {
						dealerVehiclePage: vdpUrl,
						windowSticker: stickerUrl,
						onlineSales: onlineUrl
					}
				})
			});
		});

		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');

		// 1. UPSTREAM_WINDOW_CAP notice renders without make-specific branches; meta.scopeLabel is not a banner.
		const capNotice = page.locator('[data-warning-code="UPSTREAM_WINDOW_CAP"]');
		await expect(capNotice).toBeVisible();
		await expect(capNotice).toContainText('Showing the nearest');

		await expect(page.locator('[data-notice="scope-label"]')).toHaveCount(0);

		// 2. Pricing disclaimer trigger sits next to MSRP and opens popover with full disclaimer text.
		const disclaimerBtn = page.getByRole('button', { name: 'Pricing disclaimer' }).first();
		await expect(disclaimerBtn).toBeVisible();
		await disclaimerBtn.click();
		await expect(page.getByText(disclaimerText)).toBeVisible();
		await page.keyboard.press('Escape');

		// 3. Window Sticker drawer renders distinct Dealer listing, Online purchase, and Window sticker (PDF) links.
		const isDesktop = (page.viewportSize()?.width ?? 1280) >= 768;
		if (isDesktop) {
			await page.locator('tbody tr td.col-vehicle button').first().click();
		} else {
			await page
				.getByRole('button', { name: /Open details/ })
				.first()
				.click();
		}
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog.getByText(disclaimerText)).toBeVisible();
		// meta.scopeLabel is still disclosed in the Window Sticker footer.
		await expect(dialog).toContainText(`Scope: ${scopeText}`);

		const dealerLink = dialog.getByRole('link', { name: 'Dealer listing' });
		await expect(dealerLink).toHaveAttribute('href', vdpUrl);

		const onlineLink = dialog.getByRole('link', { name: 'Online purchase' });
		await expect(onlineLink).toHaveAttribute('href', onlineUrl);

		const stickerLink = dialog.getByRole('link', { name: 'Window sticker (PDF)' });
		await expect(stickerLink).toHaveAttribute('href', stickerUrl);
	});

	test('shows per-make partial-failure notice with working Retry in multi-make searches', async ({
		page
	}) => {
		let secondModelCalls = 0;
		let recovered = false;

		await page.route('**/api/v1/catalog', async (route) => {
			const res = await route.fetch();
			const json = await res.json();
			const kia = json.makes.find((m: { slug: string }) => m.slug === 'kia');
			if (kia) {
				kia.enabled = true;
				delete kia.notice;
				const ev6 = kia.models.find((m: { slug: string }) => m.slug === 'ev6');
				if (ev6) {
					ev6.enabled = true;
					delete ev6.notice;
				}
			} else {
				json.makes.push({
					slug: 'kia',
					name: 'Kia',
					brandColor: '#05141F',
					enabled: true,
					models: [
						{
							slug: 'ev6',
							displayName: 'EV6',
							bodyStyle: 'SUV',
							lifecycle: 'active',
							commercial: false,
							supportedYears: [2026],
							aliases: [],
							showcase: [],
							capabilities: {
								hasDetail: false,
								hasWindowSticker: false,
								hasDealerVdp: true,
								needsGeo: false
							},
							enabled: true
						}
					]
				});
			}
			await route.fulfill({ response: res, json });
		});

		await page.route('**/api/v1/inventory/kia/ev6*', async (route) => {
			secondModelCalls += 1;
			// Fail every call until Retry is pressed: the server's Link preload hint (WebKit sends it as
			// a separate request) and the app's own fetch both see the outage.
			if (!recovered) {
				await route.fulfill({
					status: 502,
					contentType: 'application/json',
					body: JSON.stringify({
						error: {
							code: 'UPSTREAM_ERROR',
							message: 'Kia inventory service returned an error.',
							requestId: 'req-kia-502'
						}
					})
				});
				return;
			}
			await route.fulfill({
				status: 200,
				contentType: 'application/json',
				body: JSON.stringify({
					query: { make: 'kia', model: 'ev6', zip: '90210', radius: 25 },
					vehicles: [],
					dealers: {},
					meta: {
						years: [2026],
						totalReported: 0,
						returned: 0,
						complete: true,
						warnings: [],
						unreportedFields: [],
						totalsAllowed: true,
						disclaimers: [],
						fetchedAt: '2026-12-08T12:00:00Z',
						source: 'kia',
						origin: { zip: '90210', lat: 34.10052, lng: -118.41463 }
					}
				})
			});
		});

		await page.goto('/search?models=hyundai/ioniq-5,kia/ev6&zip=90210&radius=25&view=table');

		// Hyundai results load while Kia shows a per-model partial-failure alert banner with Retry.
		const partialBanner = page.locator('[data-notice="partial-error"][data-model-key="kia/ev6"]');
		await expect(partialBanner).toBeVisible();
		await expect(partialBanner).toHaveAttribute('role', 'alert');
		await expect(partialBanner).toContainText('Kia EV6');
		await expect(partialBanner).toContainText('Kia inventory service returned an error.');

		const retryBtn = partialBanner.getByRole('button', { name: /Retry loading Kia EV6/i });
		const box = await retryBtn.boundingBox();
		expect(box).not.toBeNull();
		expect(box!.height).toBeGreaterThanOrEqual(44);

		const callsBeforeRetry = secondModelCalls;
		recovered = true;
		await retryBtn.click();
		await expect(partialBanner).toBeHidden();
		expect(secondModelCalls).toBe(callsBeforeRetry + 1);
	});

	test('model picker opens on the searched make, not the first alphabetical one', async ({
		page
	}) => {
		// The two-pane picker only renders at the desktop breakpoint; the phone sheet groups every make.
		test.skip(
			(page.viewportSize()?.width ?? 0) < 768,
			'Two-pane picker requires the desktop layout'
		);
		await installOfflineRoutes(page);

		const cases = [
			{
				path: '/inventory/hyundai/ioniq-5?zip=90210&radius=25',
				make: 'Hyundai',
				model: /IONIQ 5 N/i
			},
			{ path: '/inventory/kia/ev6?zip=90210&radius=25', make: 'Kia', model: /EV9|Niro EV/i }
		] as const;

		for (const { path, make, model } of cases) {
			await page.goto(path);
			await page.getByRole('button', { name: /^Edit search:/ }).click();
			await page
				.getByRole('dialog', { name: /Edit search/i })
				.locator('[data-model-picker]')
				.click();

			const picker = page.locator('[data-model-picker-dialog]');
			await expect(picker).toBeVisible();

			// The pane beside the Make rail (ul[aria-label="Makes"] + div) already lists the searched
			// make's models; no make is clicked, even though Audi, BMW, Cadillac, Chevrolet, Ford and
			// Genesis sort before Hyundai.
			const modelsPane = picker.locator('ul[aria-label="Makes"] + div');
			await expect(modelsPane.getByRole('button', { name: model }).first()).toBeVisible();
			await expect(modelsPane.getByRole('button').first()).toContainText(make);
			await expect(modelsPane).not.toContainText('Audi');
		}
	});

	test('a disabled commercial model renders its notice and sends zero inventory requests', async ({
		page
	}) => {
		const inventoryRequests: string[] = [];
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
		});

		await page.goto('/inventory/chevrolet/brightdrop-400?zip=90210&radius=25');

		await expect(
			page.getByRole('heading', { name: 'Commercial inventory not searchable online' })
		).toBeVisible();
		expect(inventoryRequests).toEqual([]);
	});

	test('desktop multi-vehicle landing keeps vertical filmstrip slices and desktop captions', async ({
		page
	}) => {
		const vp = page.viewportSize();
		test.skip((vp?.width ?? 0) < 768 || (vp?.height ?? 0) <= 500, 'Desktop/tablet tall viewport');
		await installOfflineRoutes(page);

		await page.goto(
			'/search?models=subaru/trailseeker,audi/a6-sportback-etron,audi/s6-sportback-etron,audi/etron-gt'
		);

		const slices = page.locator('section.stage figure.slice');
		await expect(slices).toHaveCount(4);
		await expect(page.locator('section.stage .multi-titles')).toBeVisible();
		await expect(page.locator('section.stage .mobile-kicker')).toHaveCount(0);
		await expect(page.locator('section.stage .tile-caption').first()).toBeHidden();

		const boxes = await slices.evaluateAll((els) =>
			els.map((el) => {
				const r = el.getBoundingClientRect();
				return { x: r.x, y: r.y, h: r.height };
			})
		);
		for (let i = 1; i < boxes.length; i++) {
			expect(Math.abs(boxes[i].y - boxes[0].y)).toBeLessThanOrEqual(2);
			expect(Math.abs(boxes[i].h - boxes[0].h)).toBeLessThanOrEqual(2);
			expect(boxes[i].x).toBeGreaterThan(boxes[i - 1].x);
		}
	});
});

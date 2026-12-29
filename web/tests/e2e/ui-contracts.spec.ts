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

	test('multi-vehicle landing mosaic fills desktop and tablet in both orientations with nothing buried or scrolling', async ({
		page
	}) => {
		const vp = page.viewportSize();
		test.skip((vp?.width ?? 0) < 768 || (vp?.height ?? 0) <= 500, 'Desktop/tablet tall viewport');
		await installOfflineRoutes(page);
		const models = [
			'subaru/trailseeker',
			'audi/a6-sportback-etron',
			'audi/s6-sportback-etron',
			'audi/etron-gt',
			'audi/rs-etron-gt'
		];

		for (const size of [
			{ width: 1280, height: 800, orientation: 'landscape' },
			{ width: 1440, height: 900, orientation: 'landscape' },
			{ width: 1920, height: 1080, orientation: 'landscape' },
			{ width: 1180, height: 820, orientation: 'landscape' },
			{ width: 820, height: 1180, orientation: 'portrait' },
			{ width: 768, height: 1024, orientation: 'portrait' }
		] as const) {
			await page.setViewportSize({ width: size.width, height: size.height });

			for (const count of [2, 3, 4, 5] as const) {
				const at = `${count} EVs @${size.width}x${size.height}`;
				await page.goto(`/search?models=${models.slice(0, count).join(',')}`);
				const stage = page.locator('section.stage');
				const slices = stage.locator('figure.slice');
				await expect(slices).toHaveCount(count);
				await expect(stage).toHaveAttribute('data-mosaic-orientation', size.orientation);
				await expect(stage.locator('.multi-titles')).toHaveCount(0);
				await expect(stage.locator('.tile-caption')).toHaveCount(count);

				const m = await page.evaluate(() => {
					const media = document.querySelector('section.stage .media')!.getBoundingClientRect();
					const form = document.querySelector('form.console')!.getBoundingClientRect();
					const footer = document.querySelector('footer')!;
					const footerRect = footer.getBoundingClientRect();
					const tiles = [...document.querySelectorAll('section.stage figure.slice')].map((el) => {
						const r = el.getBoundingClientRect();
						const name = el.querySelector('.tile-name')!.getBoundingClientRect();
						return { x: r.x, y: r.y, w: r.width, h: r.height, nameBottom: name.bottom };
					});
					const root = document.documentElement;
					return {
						media: { top: media.top, bottom: media.bottom, width: media.width },
						formTop: form.top,
						footerTop: footerRect.top,
						footerBottom: footerRect.bottom,
						footerPosition: getComputedStyle(footer).position,
						scrollHeight: root.scrollHeight,
						scrollWidth: root.scrollWidth,
						innerHeight: window.innerHeight,
						innerWidth: window.innerWidth,
						tiles
					};
				});

				// Desktop & tablet landscape (>= 1024px) keep the mosaic full-bleed all the way to the
				// bottom of the viewport behind the floating SearchConsole and overlay SiteFooter; tablet
				// portrait (< 1024px, taller multi-row console) stacks the mosaic above a grounded footer.
				expect(m.scrollHeight, at).toBeLessThanOrEqual(m.innerHeight + 1);
				expect(m.scrollWidth, at).toBeLessThanOrEqual(m.innerWidth);
				expect(m.footerBottom, at).toBeLessThanOrEqual(m.innerHeight + 1);
				expect(m.footerTop, at).toBeGreaterThan(m.formTop);
				expect(m.media.top, at).toBeLessThanOrEqual(1);
				if (size.width >= 1024) {
					expect(m.footerPosition, at).toBe('absolute');
					expect(m.media.bottom, at).toBeGreaterThanOrEqual(m.innerHeight - 1);
				} else {
					expect(m.footerPosition, at).toBe('static');
					expect(m.formTop, at).toBeGreaterThan(m.media.bottom - 30);
					expect(m.formTop, at).toBeLessThan(m.media.bottom - 18);
				}
				// Every tile's model label clears the floating SearchConsole.
				for (const t of m.tiles) {
					expect(t.nameBottom, at).toBeLessThanOrEqual(m.formTop + 2);
				}

				const t = m.tiles;
				if (size.orientation === 'landscape') {
					if (count === 2) {
						expect(Math.abs(t[0].y - t[1].y), at).toBeLessThanOrEqual(2);
						expect(t[1].x, at).toBeGreaterThan(t[0].x + 200);
					} else if (count === 3) {
						expect(t[0].h, at).toBeGreaterThan(t[1].h * 1.6);
						expect(Math.abs(t[1].x - t[2].x), at).toBeLessThanOrEqual(2);
						expect(t[2].y, at).toBeGreaterThan(t[1].y + 80);
					} else if (count === 4) {
						expect(t[0].w, at).toBeGreaterThan(t[1].w * 2.2);
						expect(t[0].h, at).toBeGreaterThan(t[1].h * 2.4);
						expect(t[1].y, at).toBeLessThan(t[2].y);
						expect(t[2].y, at).toBeLessThan(t[3].y);
					} else {
						expect(t[0].h, at).toBeGreaterThan(t[1].h * 1.6);
						expect(Math.abs(t[1].y - t[2].y), at).toBeLessThanOrEqual(2);
						expect(Math.abs(t[3].y - t[4].y), at).toBeLessThanOrEqual(2);
						expect(t[3].y, at).toBeGreaterThan(t[1].y + 80);
					}
				} else if (count === 2) {
					expect(t[0].w, at).toBeGreaterThan(size.width - 4);
					expect(t[1].y, at).toBeGreaterThan(t[0].y + 200);
				} else if (count === 3) {
					expect(t[0].w, at).toBeGreaterThan(size.width - 4);
					expect(Math.abs(t[1].y - t[2].y), at).toBeLessThanOrEqual(2);
					expect(t[2].x, at).toBeGreaterThan(t[1].x + 200);
				} else if (count === 4) {
					expect(t[0].w, at).toBeGreaterThan(size.width - 4);
					expect(Math.abs(t[1].y - t[2].y), at).toBeLessThanOrEqual(2);
					expect(Math.abs(t[2].y - t[3].y), at).toBeLessThanOrEqual(2);
					expect(t[1].y, at).toBeGreaterThan(t[0].y + 200);
				} else {
					expect(t[0].w, at).toBeGreaterThan(t[1].w * 1.8);
					expect(Math.abs(t[1].x - t[2].x), at).toBeLessThanOrEqual(2);
					expect(Math.abs(t[3].y - t[4].y), at).toBeLessThanOrEqual(2);
					expect(t[3].y, at).toBeGreaterThan(t[0].y + 200);
				}
			}
		}
	});

	test('a single-vehicle landing keeps the full-bleed hero behind an overlay footer on desktop', async ({
		page
	}) => {
		const vp = page.viewportSize();
		test.skip((vp?.width ?? 0) < 768 || (vp?.height ?? 0) <= 500, 'Desktop/tablet tall viewport');
		await installOfflineRoutes(page);
		await page.goto('/search?models=subaru/trailseeker');

		const stage = page.locator('section.stage');
		await expect(stage.locator('figure.slice')).toHaveCount(1);
		await expect(stage).not.toHaveAttribute('data-multi', '');
		const g = await page.evaluate(() => {
			const media = document.querySelector('section.stage .media')!.getBoundingClientRect();
			return {
				mediaTop: media.top,
				mediaBottom: media.bottom,
				innerHeight: window.innerHeight,
				footerPosition: getComputedStyle(document.querySelector('footer')!).position
			};
		});
		expect(g.footerPosition).toBe('absolute');
		expect(g.mediaTop).toBeLessThanOrEqual(1);
		expect(g.mediaBottom).toBeGreaterThanOrEqual(g.innerHeight - 1);
	});

	test('desktop multi-vehicle mosaic morphs through 1 → 5 → 1 vehicles and settles with clean styles', async ({
		page
	}) => {
		const vp = page.viewportSize();
		test.skip((vp?.width ?? 0) < 768 || (vp?.height ?? 0) <= 500, 'Desktop/tablet tall viewport');
		await installOfflineRoutes(page);
		await page.emulateMedia({ reducedMotion: 'no-preference' });
		await page.setViewportSize({ width: 1440, height: 900 });
		await page.goto('/search?models=subaru/trailseeker');

		const slices = page.locator('section.stage figure.slice');
		await expect(slices).toHaveCount(1);
		const animCount = () =>
			page.evaluate(() =>
				[...document.querySelectorAll('section.stage figure.slice')].reduce(
					(sum, el) => sum + el.getAnimations().length,
					0
				)
			);
		const settle = () => expect.poll(animCount).toBe(0);

		await page.locator('[data-model-picker]').click();
		const picker = page.locator('[data-popover-content]');
		await expect(picker).toBeVisible();

		await picker.getByPlaceholder(/Search \d+ EVs by make or model/).fill('Audi');

		// 1 → 5: each pick morphs the surviving tiles and fades the new one in while the header
		// scrim stays strictly above the isolated .slices stacking context throughout the morph.
		for (let count = 2; count <= 5; count++) {
			await picker.locator('button[aria-pressed="false"]').first().click();
			await expect(slices).toHaveCount(count);
			await expect(page.locator('section.stage')).toHaveAttribute('data-slices', String(count));
			if (count === 2) {
				expect(await animCount()).toBeGreaterThan(0);
				const stacking = await page.evaluate(() => {
					const slicesEl = document.querySelector('section.stage .slices')!;
					const scrimEl = document.querySelector('section.stage .scrim')!;
					return {
						slicesIsolation: getComputedStyle(slicesEl).isolation,
						slicesZ: Number(getComputedStyle(slicesEl).zIndex),
						scrimZ: Number(getComputedStyle(scrimEl).zIndex)
					};
				});
				expect(stacking.slicesIsolation).toBe('isolate');
				expect(stacking.scrimZ).toBeGreaterThan(stacking.slicesZ);
			}
			await settle();
		}

		// 5 → 1: exiting tiles are pinned and fade out; the survivor grows back to the full-bleed hero.
		for (let count = 4; count >= 1; count--) {
			await picker
				.getByRole('button', { name: /^Remove / })
				.first()
				.click();
			await settle();
			await expect(slices).toHaveCount(count);
			await expect(page.locator('section.stage')).toHaveAttribute('data-slices', String(count));
		}
		await expect(slices).toHaveCount(1);
		const settled = await page.evaluate(() =>
			[...document.querySelectorAll('section.stage figure.slice')].map((el) => ({
				exiting: (el as HTMLElement).dataset.exiting ?? '',
				inlineCss: el.getAttribute('style') ?? ''
			}))
		);
		for (const tile of settled) {
			expect(tile.exiting).toBe('');
			expect(tile.inlineCss).toBe('');
		}
		await expect(page.locator('section.stage')).not.toHaveAttribute('data-multi', '');
	});
});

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

import { expect, test, type Page } from '@playwright/test';
import percySnapshot from '@percy/playwright';
import { openFirstVehicle, prepVisualPage, resultRows } from './helpers.ts';

interface Viewport {
	label: 'desktop' | 'tablet' | 'tablet-landscape' | 'phone' | 'phone-landscape';
	width: number;
	height: number;
}

const DESKTOP: Viewport = { label: 'desktop', width: 1280, height: 800 };
const TABLET: Viewport = { label: 'tablet', width: 820, height: 1180 };
const TABLET_LANDSCAPE: Viewport = { label: 'tablet-landscape', width: 1180, height: 820 };
const PHONE: Viewport = { label: 'phone', width: 390, height: 844 };
const PHONE_LANDSCAPE: Viewport = { label: 'phone-landscape', width: 844, height: 390 };

const CROSS_SHOP_MODELS = [
	'subaru/trailseeker',
	'audi/a6-sportback-etron',
	'audi/s6-sportback-etron',
	'audi/etron-gt',
	'audi/rs-etron-gt'
] as const;

/**
 * Decoupled from Playwright `toHaveScreenshot` baselines (`visual.spec.ts`) so intentional UI
 * changes never abort a test before Percy receives the new snapshot.
 *
 * EVFinder swaps component trees via Svelte `MediaQuery` (`desktop` >= 768px, `wide` >= 1024px,
 * `compactTable` 768–1023px / landscape), and Percy replays static DOM with JavaScript disabled.
 * Resizing Playwright before navigation and passing a single explicit `widths: [vp.width]` ensures
 * each Percy render gets the real DOM for that breakpoint and avoids billing 3× quota on states
 * that only exist at one width.
 */
async function prepPercyPage(
	page: Page,
	vp: Viewport,
	theme: 'light' | 'dark' = 'light'
): Promise<void> {
	await page.setViewportSize({ width: vp.width, height: vp.height });
	await prepVisualPage(page, theme);
}

async function waitForStableVisual(page: Page): Promise<void> {
	await page.evaluate(async () => {
		await document.fonts.ready;
		// Yield a frame so newly mounted CSS animations/transitions appear in getAnimations().
		await new Promise<void>((r) => requestAnimationFrame(() => r()));
		const finite = document
			.getAnimations()
			.filter((a) => Number.isFinite(a.effect?.getComputedTiming().iterations ?? 1));
		await Promise.allSettled(finite.map((a) => a.finished));

		// Wait for in-viewport images (including lazy ModelThumb thumbnails) to load and decode.
		const imgs = [...document.querySelectorAll('img')].filter((img) => {
			const r = img.getBoundingClientRect();
			return (
				r.width > 0 &&
				r.height > 0 &&
				r.bottom > 0 &&
				r.top < window.innerHeight &&
				r.right > 0 &&
				r.left < window.innerWidth
			);
		});
		await Promise.allSettled(
			imgs.map(async (img) => {
				if (!img.complete) {
					await new Promise<void>((resolve) => {
						const timer = window.setTimeout(resolve, 4000);
						const done = () => {
							window.clearTimeout(timer);
							resolve();
						};
						img.addEventListener('load', done, { once: true });
						img.addEventListener('error', done, { once: true });
					});
				}
				if (img.naturalWidth > 0 && typeof img.decode === 'function') {
					await img.decode().catch(() => {});
				}
			})
		);

		await new Promise<void>((r) => requestAnimationFrame(() => r()));
		await new Promise<void>((r) => requestAnimationFrame(() => r()));
	});
}

async function capturePercy(
	page: Page,
	name: string,
	vp: Viewport,
	extra?: { percyCSS?: string }
): Promise<void> {
	await waitForStableVisual(page);
	if (!process.env.PERCY_SERVER_ADDRESS && !process.env.PERCY_TOKEN) return;
	await percySnapshot(page, `${name} [${vp.label}]`, {
		widths: [vp.width],
		minHeight: vp.height,
		...(extra ?? {})
	});
}

test.describe('Percy visual review snapshots (chromium)', () => {
	test.beforeEach(({}, testInfo) => {
		test.skip(
			testInfo.project.name !== 'chromium',
			'Percy snapshots run on chromium only (explicit viewports match Svelte MediaQuery branches)'
		);
	});

	for (const vp of [DESKTOP, PHONE] as const) {
		for (const theme of ['light', 'dark'] as const) {
			test(`Landing (${theme}) [${vp.label}]`, async ({ page }) => {
				await prepPercyPage(page, vp, theme);
				await page.goto('/');
				await expect(page.getByLabel('ZIP code')).toBeVisible();
				await capturePercy(page, `Landing (${theme})`, vp);
			});
		}

		test(`Model Picker (light) [${vp.label}]`, async ({ page }) => {
			await prepPercyPage(page, vp, 'light');
			await page.goto('/');
			await expect(page.getByLabel('ZIP code')).toBeVisible();
			await waitForStableVisual(page);
			await page.locator('[data-model-picker]').click();
			const searchInput = page.getByPlaceholder(/Search \d+ EVs by make or model/);
			await expect(searchInput).toBeVisible();
			// Wait for the vaul-svelte phone sheet / desktop popover to settle at its final geometry.
			await expect
				.poll(async () =>
					searchInput.evaluate(async (el) => {
						const overlay =
							el.closest('[data-vaul-drawer], [role="dialog"], [data-popover-content]') ?? el;
						const snap = () => {
							const r = overlay.getBoundingClientRect();
							const t = getComputedStyle(overlay).transform;
							return `${Math.round(r.left)},${Math.round(r.top)},${Math.round(r.width)},${Math.round(r.height)}|${t}`;
						};
						const samples: string[] = [];
						for (let i = 0; i < 3; i++) {
							await new Promise<void>((r) => requestAnimationFrame(() => r()));
							samples.push(snap());
						}
						return samples.every((s) => s === samples[0]);
					})
				)
				.toBe(true);
			await capturePercy(page, 'Model Picker (light)', vp);
		});
	}

	for (const count of [2, 3, 4, 5] as const) {
		test(`Landing Cross-Shop ${count} EVs (light) [phone]`, async ({ page }) => {
			await prepPercyPage(page, PHONE, 'light');
			await page.goto(`/search?models=${CROSS_SHOP_MODELS.slice(0, count).join(',')}`);
			await expect(page.locator('section.stage figure.slice')).toHaveCount(count);
			await expect(page.locator('section.stage .tile-caption')).toHaveCount(count);
			await expect(page.locator('section.stage .multi-titles')).toHaveCount(0);
			await expect(page.getByLabel('ZIP code')).toBeVisible();
			await capturePercy(page, `Landing Cross-Shop ${count} EVs (light)`, PHONE);
		});
	}

	test('Landing Cross-Shop 4 EVs (dark) [phone]', async ({ page }) => {
		await prepPercyPage(page, PHONE, 'dark');
		await page.goto(`/search?models=${CROSS_SHOP_MODELS.slice(0, 4).join(',')}`);
		await expect(page.locator('section.stage figure.slice')).toHaveCount(4);
		await expect(page.locator('section.stage .tile-caption')).toHaveCount(4);
		await expect(page.locator('section.stage .multi-titles')).toHaveCount(0);
		await expect(page.getByLabel('ZIP code')).toBeVisible();
		await capturePercy(page, 'Landing Cross-Shop 4 EVs (dark)', PHONE);
	});

	for (const count of [2, 3, 4, 5] as const) {
		test(`Landing Cross-Shop ${count} EVs (light) [phone-landscape]`, async ({ page }) => {
			await prepPercyPage(page, PHONE_LANDSCAPE, 'light');
			await page.goto(`/search?models=${CROSS_SHOP_MODELS.slice(0, count).join(',')}`);
			const stage = page.locator('section.stage');
			const slices = stage.locator('figure.slice');
			await expect(stage).toHaveAttribute('data-phone-landscape', '');
			await expect(slices).toHaveCount(count);
			await expect(stage.locator('.tile-caption')).toHaveCount(count);
			await expect(stage.locator('.multi-titles')).toHaveCount(0);
			await expect(page.getByLabel('ZIP code')).toBeVisible();
			const tiles = await slices.evaluateAll((els) =>
				els.map((el) => {
					const r = el.getBoundingClientRect();
					return { x: r.x, y: r.y, w: r.width, h: r.height };
				})
			);
			if (count === 2) {
				expect(Math.abs(tiles[0].y - tiles[1].y)).toBeLessThanOrEqual(2);
				expect(tiles[1].x).toBeGreaterThan(tiles[0].x + 200);
			} else if (count === 3) {
				expect(tiles[0].h).toBeGreaterThan(tiles[1].h * 1.6);
				expect(tiles[2].y).toBeGreaterThan(tiles[1].y + 80);
			} else if (count === 4) {
				// 4 EVs landscape: 1 large left + 3 stacked vertically right.
				expect(tiles[0].w).toBeGreaterThan(tiles[1].w * 2.2);
				expect(tiles[1].y).toBeLessThan(tiles[2].y);
				expect(tiles[2].y).toBeLessThan(tiles[3].y);
			} else {
				// 5 EVs: left hero + 2x2 grid on right.
				expect(tiles[0].h).toBeGreaterThan(tiles[1].h * 1.6);
				expect(Math.abs(tiles[1].y - tiles[2].y)).toBeLessThanOrEqual(2);
				expect(tiles[3].y).toBeGreaterThan(tiles[1].y + 80);
			}
			await capturePercy(page, `Landing Cross-Shop ${count} EVs (light)`, PHONE_LANDSCAPE);
		});
	}

	// Desktop and tablet share the full-bleed mosaic extending behind the floating SearchConsole and
	// overlay footer: landscape tiles left-hero + right stack, portrait tiles top-hero + bottom row.
	for (const { vp, counts, themes } of [
		{ vp: DESKTOP, counts: [2, 3, 4, 5], themes: ['light'] },
		{ vp: DESKTOP, counts: [4, 5], themes: ['dark'] },
		{ vp: TABLET, counts: [4, 5], themes: ['light'] },
		{ vp: TABLET_LANDSCAPE, counts: [4], themes: ['light'] }
	] as const) {
		for (const theme of themes) {
			for (const count of counts) {
				test(`Landing Cross-Shop ${count} EVs (${theme}) [${vp.label}]`, async ({ page }) => {
					await prepPercyPage(page, vp, theme);
					await page.goto(`/search?models=${CROSS_SHOP_MODELS.slice(0, count).join(',')}`);
					const stage = page.locator('section.stage');
					await expect(stage.locator('figure.slice')).toHaveCount(count);
					await expect(stage.locator('.tile-caption')).toHaveCount(count);
					await expect(stage.locator('.multi-titles')).toHaveCount(0);
					await expect(stage).toHaveAttribute(
						'data-mosaic-orientation',
						vp.width > vp.height ? 'landscape' : 'portrait'
					);
					await expect(page.getByLabel('ZIP code')).toBeVisible();
					await capturePercy(page, `Landing Cross-Shop ${count} EVs (${theme})`, vp);
				});
			}
		}
	}

	for (const theme of ['light', 'dark'] as const) {
		test(`IONIQ 5 Compare (${theme}) [desktop]`, async ({ page }) => {
			await prepPercyPage(page, DESKTOP, theme);
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(page.locator('table tbody tr').first()).toBeVisible();
			await expect(page.getByRole('button', { name: /Add to Comparator/ }).first()).toBeVisible();
			await capturePercy(page, `IONIQ 5 Compare (${theme})`, DESKTOP);
		});
	}

	test('IONIQ 5 Compare (light) [tablet]', async ({ page }) => {
		await prepPercyPage(page, TABLET, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		await capturePercy(page, 'IONIQ 5 Compare (light)', TABLET);
	});

	test('IONIQ 5 Compare (light) [phone]', async ({ page }) => {
		await prepPercyPage(page, PHONE, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect(page.getByRole('list', { name: 'Vehicles' }).locator('li').first()).toBeVisible();
		await capturePercy(page, 'IONIQ 5 Compare (light)', PHONE);
	});

	test('Filters Sidebar with active filter (light) [desktop]', async ({ page }) => {
		await prepPercyPage(page, DESKTOP, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		const toggle = page.locator('[data-filters-toggle]');
		await toggle.click();
		await expect(page.locator('#filters-sidebar')).toBeVisible();
		await page.getByRole('button', { name: 'On lot', exact: true }).click();
		await expect(toggle).toContainText('Filters · 1');
		await capturePercy(page, 'Filters Sidebar (light)', DESKTOP);
	});

	test('Filters Sheet (light) [phone]', async ({ page }) => {
		await prepPercyPage(page, PHONE, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect(page.getByRole('list', { name: 'Vehicles' }).locator('li').first()).toBeVisible();
		await page.locator('[data-filters-toggle]').click();
		await expect(page.locator('#filters-sheet')).toBeVisible();
		await capturePercy(page, 'Filters Sheet (light)', PHONE);
	});

	for (const vp of [DESKTOP, PHONE] as const) {
		test(`IONIQ 5 Builds Grouped (light) [${vp.label}]`, async ({ page }) => {
			await prepPercyPage(page, vp, 'light');
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=builds');
			await expect(page.getByRole('tab', { name: 'Builds' })).toHaveAttribute(
				'aria-selected',
				'true'
			);
			await expect(page.getByText(/Group identical builds/i)).toBeVisible();
			await expect(page.getByText(/from \d+ vehicles?/i)).toBeVisible();
			await capturePercy(page, 'IONIQ 5 Builds Grouped (light)', vp);
		});
	}

	test('IONIQ 5 Builds Ungrouped (light) [desktop]', async ({ page }) => {
		await prepPercyPage(page, DESKTOP, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=builds');
		await expect(page.getByRole('tab', { name: 'Builds' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		const groupSwitch = page.getByRole('switch', { name: 'Group identical builds' });
		await expect(groupSwitch).toHaveAttribute('aria-checked', 'true');
		await groupSwitch.click();
		await expect(groupSwitch).toHaveAttribute('aria-checked', 'false');
		await expect(page.getByText(/Every VIN · \d+ vehicles?/i)).toBeVisible();
		await expect(page.getByRole('img', { name: /identical builds$/ })).toHaveCount(0);
		await expect(page.getByRole('button', { name: /Add to Comparator/ }).first()).toBeVisible();
		await capturePercy(page, 'IONIQ 5 Builds Ungrouped (light)', DESKTOP);
	});

	for (const vp of [DESKTOP, PHONE] as const) {
		test(`Window Sticker Standalone (light) [${vp.label}]`, async ({ page }) => {
			await prepPercyPage(page, vp, 'light');
			const ref = 'ioniq-5~2027~CA393';
			await page.goto(`/search?vin=7YAKR4DA8VY083865&make=hyundai&ref=${ref}`);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			await expect(dialog).toContainText('MSRP');
			await capturePercy(page, 'Window Sticker Standalone (light)', vp);
		});
	}

	test('Audi Q6 e-tron Window Sticker (light) [desktop]', async ({ page }) => {
		await prepPercyPage(page, DESKTOP, 'light');
		await page.goto('/inventory/audi/q6-etron?zip=90210&radius=25&view=table');
		await expect((await resultRows(page)).first()).toBeVisible();
		await openFirstVehicle(page);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		await expect(dialog).toContainText('MSRP');
		await expect(dialog.getByRole('heading', { name: 'Options & packages' })).toBeVisible();
		await expect(dialog.getByRole('button', { name: 'Next photo' })).toBeVisible();
		const exteriorChip = dialog.locator('.swatch .chip').first();
		await expect(exteriorChip).toBeVisible();
		await expect(exteriorChip).not.toHaveClass(/\bnone\b/);
		await capturePercy(page, 'Audi Q6 e-tron Window Sticker (light)', DESKTOP);
	});

	for (const vp of [DESKTOP, PHONE] as const) {
		test(`Comparator (light) [${vp.label}]`, async ({ page }) => {
			await prepPercyPage(page, vp, 'light');
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			const addButtons = page.getByRole('button', { name: /Add to Comparator/ });
			await expect(addButtons.first()).toBeVisible();
			await addButtons.nth(0).click();
			await addButtons.nth(1).click();
			const floatingComp = page.locator('button.btn-volt', { hasText: 'Comparator (2)' });
			await expect(floatingComp).toBeVisible();
			// Wait for both per-VIN detail fetches to finish transferring before capturing so EPA range
			// and horsepower cells cannot race between "Not listed" and hydrated values.
			const hydratedVins = new Set<string>();
			page.on('requestfinished', (req) => {
				if (req.url().includes('/api/v1/vin/')) hydratedVins.add(req.url());
			});
			await floatingComp.click();
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			await expect(dialog.locator('[data-comparator-vin]')).toHaveCount(2);
			await expect.poll(() => hydratedVins.size).toBe(2);
			await capturePercy(page, 'Comparator (light)', vp);
		});
	}

	test('Dealers View (light) [desktop]', async ({ page }) => {
		await prepPercyPage(page, DESKTOP, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=dealers');
		await expect(page.getByRole('radiogroup', { name: 'Rank dealers by' })).toBeVisible();
		await expect(page.locator('ol li.card').first()).toBeVisible();
		await capturePercy(page, 'Dealers View (light)', DESKTOP);
	});

	for (const vp of [DESKTOP, PHONE] as const) {
		test(`Map View with Dealers Panel (light) [${vp.label}]`, async ({ page }) => {
			await prepPercyPage(page, vp, 'light');
			await page.goto('/inventory/hyundai/ioniq-5?zip=10001&radius=50&view=map');
			const mapHost = page.getByRole('region', { name: 'Dealer map' });
			await expect(mapHost).toBeVisible();
			await expect(mapHost).toHaveAttribute('data-map-zoom', /.+/);
			await expect(page.locator('button.evf-pin').first()).toBeVisible();
			await expect(page.locator('.evf-center[data-origin-zip]')).toBeVisible();
			await waitForStableVisual(page);

			const stage = page.locator('[data-map-stage]');
			const preStageBox = (await stage.boundingBox())!;
			const preOriginBox = (await page.locator('.evf-center[data-origin-zip]').boundingBox())!;
			const preCamera = `${await mapHost.getAttribute('data-map-zoom')}|${await mapHost.getAttribute('data-map-center')}`;

			const toggle = page.locator('[data-map-dealers-toggle]');
			await toggle.click();
			const panel = page.locator('#map-dealers-panel');
			await expect(panel).toBeVisible();
			await expect(panel.locator('button.dealer-row').first()).toBeVisible();
			await page.evaluate(() => document.fonts.ready);

			// Wait for the stage to resize, MapLibre's canvas to match it, fit() + marker projection
			// to reposition the origin/pins into the smaller stage, and everything to stay identical
			// across 3 consecutive animation frames.
			await expect
				.poll(async () =>
					page.evaluate(
						async ({ isDesktop, preWidth, preHeight, preOriginX, preOriginY, preCam }) => {
							const stageEl = document.querySelector('[data-map-stage]');
							const canvasEl = document.querySelector('.maplibregl-canvas');
							const hostEl = document.querySelector('[role="region"][aria-label="Dealer map"]');
							if (!stageEl || !canvasEl || !hostEl) return false;

							const snap = () => {
								const sr = stageEl.getBoundingClientRect();
								const cr = canvasEl.getBoundingClientRect();
								const shrunk = isDesktop ? sr.width < preWidth - 20 : sr.height < preHeight - 20;
								const canvasMatches =
									Math.abs(cr.width - sr.width) <= 1 && Math.abs(cr.height - sr.height) <= 1;
								const cam = `${hostEl.getAttribute('data-map-zoom') ?? ''}|${hostEl.getAttribute('data-map-center') ?? ''}`;
								const pins = [...document.querySelectorAll('button.evf-pin')];
								const centerEl = document.querySelector('.evf-center[data-origin-zip]');
								if (!shrunk || !canvasMatches || pins.length === 0 || !centerEl) {
									return null;
								}
								const oc = centerEl.getBoundingClientRect();
								// Desktop bounds can stay height-constrained (same zoom/center), so verify the
								// projected origin shifted horizontally; phone height shrinks so zoom also changes.
								const repositioned = isDesktop
									? Math.abs(oc.left - preOriginX) > 20
									: Math.abs(oc.top - preOriginY) > 20 && cam !== preCam;
								if (!repositioned) return null;

								const runningFinite = document
									.getAnimations()
									.some(
										(a) =>
											a.playState === 'running' &&
											Number.isFinite(a.effect?.getComputedTiming().iterations ?? 1)
									);
								if (runningFinite) return null;

								const pinSnap = pins
									.map((el) => {
										const r = el.getBoundingClientRect();
										return `${el.getAttribute('data-dealer-pin')}:${Math.round(r.left)},${Math.round(r.top)},${(el as HTMLElement).style.transform}`;
									})
									.join('|');
								return `${Math.round(sr.width)}x${Math.round(sr.height)}|${cam}|${Math.round(oc.left)},${Math.round(oc.top)}|${pinSnap}`;
							};

							const samples: (string | null)[] = [];
							for (let i = 0; i < 3; i++) {
								await new Promise<void>((r) => requestAnimationFrame(() => r()));
								samples.push(snap());
							}
							return samples[0] !== null && samples.every((s) => s === samples[0]);
						},
						{
							isDesktop: vp.label === 'desktop',
							preWidth: preStageBox.width,
							preHeight: preStageBox.height,
							preOriginX: preOriginBox.x,
							preOriginY: preOriginBox.y,
							preCam: preCamera
						}
					)
				)
				.toBe(true);
			// Hide the WebGL canvas in Percy so toDataURL blank-buffer differences cannot flake;
			// the DOM pins, origin marker, and dealers panel are what this snapshot verifies.
			await capturePercy(page, 'Map View with Dealers Panel (light)', vp, {
				percyCSS: '.maplibregl-canvas { visibility: hidden !important; }'
			});
		});
	}

	for (const vp of [DESKTOP, PHONE] as const) {
		test(`Models Directory (light) [${vp.label}]`, async ({ page }) => {
			await prepPercyPage(page, vp, 'light');
			await page.goto('/models');
			await expect(
				page.getByRole('heading', { name: 'Supported electric vehicles' })
			).toBeVisible();
			await expect(page.locator('main a[href^="/inventory/"]').first()).toBeVisible();
			await capturePercy(page, 'Models Directory (light)', vp);
		});
	}

	test('No Inventory Empty State (light) [desktop]', async ({ page }) => {
		await prepPercyPage(page, DESKTOP, 'light');
		await page.goto('/inventory/hyundai/ioniq-5?zip=00501&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		const radiusGroup = page.getByRole('group', { name: 'Search radius in miles' });
		await expect(radiusGroup.getByRole('button', { name: '25', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '50', exact: true })).toBeEnabled();
		await expect(radiusGroup.getByRole('button', { name: '100', exact: true })).toBeEnabled();
		await expect(radiusGroup.getByRole('button', { name: '250', exact: true })).toBeEnabled();
		await capturePercy(page, 'No Inventory Empty State (light)', DESKTOP);
	});
});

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
import { assertZeroHorizontalOverflow, installOfflineRoutes } from './helpers.ts';

test.describe('Map view full-width default and Dealers · N toggle (VIEW-004, §9 Q38)', () => {
	test('map fills container by default, toggles right on desktop / below on iPhone, resizes & refits, persists in-session, resets on new session', async ({
		page,
		browser,
		browserName
	}) => {
		await installOfflineRoutes(page);
		const vp = page.viewportSize()!;
		const isDesktop = vp.width >= 768;

		await page.goto('/inventory/hyundai/ioniq-5?zip=10001&radius=50&view=map');

		const body = page.locator('[data-map-body]');
		const stage = page.locator('[data-map-stage]');
		const mapRegion = page.getByRole('region', { name: 'Dealer map' });
		const toggle = page.locator('[data-map-dealers-toggle]');
		const panel = page.locator('#map-dealers-panel');
		const canvas = page.locator('.maplibregl-canvas');

		await expect(mapRegion).toBeVisible();
		await expect(toggle).toBeVisible();

		// 1. Default OFF on a new session: toggle is 44px+, ARIA wired, panel hidden, storage empty.
		await expect(toggle).toHaveAttribute('aria-expanded', 'false');
		await expect(toggle).toHaveAttribute('aria-controls', 'map-dealers-panel');
		await expect(toggle).toContainText(/Dealers\s*·\s*\d+/);
		const toggleBox = await toggle.boundingBox();
		expect(toggleBox, 'Dealers toggle bounding box').not.toBeNull();
		expect(toggleBox!.height, 'Dealers toggle target height >= 44px').toBeGreaterThanOrEqual(44);
		await expect(panel).toBeHidden();

		const initialStorage = await page.evaluate(() => ({
			session: sessionStorage.getItem('evf.map.dealers.open.v1'),
			local: localStorage.getItem('evf.map.dealers.open.v1')
		}));
		expect(initialStorage).toEqual({ session: null, local: null });

		if (browserName !== 'firefox') {
			await expect(canvas).toBeVisible();
			await expect(page.locator('button.evf-pin').first()).toBeVisible();
		} else {
			await expect(
				canvas.or(page.getByText('Map unavailable. Use the Dealers view instead.'))
			).toBeVisible();
		}
		const hasCanvas = await canvas.isVisible();

		// 2. Map fills the entire map-body width and available height by default (no left dealer list).
		const bodyBoxClosed = (await body.boundingBox())!;
		const stageBoxClosed = (await stage.boundingBox())!;
		expect(
			Math.abs(stageBoxClosed.width - bodyBoxClosed.width),
			`Map stage (${stageBoxClosed.width}px) should fill map body (${bodyBoxClosed.width}px) by default`
		).toBeLessThanOrEqual(2);
		expect(stageBoxClosed.height, 'Map stage keeps full usable height').toBeGreaterThanOrEqual(300);

		if (hasCanvas) {
			const canvasBoxClosed = (await canvas.boundingBox())!;
			expect(
				Math.abs(canvasBoxClosed.width - bodyBoxClosed.width),
				`MapLibre canvas (${canvasBoxClosed.width}px) should fill container (${bodyBoxClosed.width}px)`
			).toBeLessThanOrEqual(4);
		}
		await assertZeroHorizontalOverflow(page, `map-default-closed@${vp.width}x${vp.height}`);

		// 3. Toggle ON: docks on the RIGHT (~320px) at >= 768px, or BELOW the map on phones (< 768px).
		await toggle.click();
		await expect(toggle).toHaveAttribute('aria-expanded', 'true');
		await expect(panel).toBeVisible();
		await expect(panel.locator('button.dealer-row').first()).toBeVisible();

		const openStorage = await page.evaluate(() => ({
			session: sessionStorage.getItem('evf.map.dealers.open.v1'),
			local: localStorage.getItem('evf.map.dealers.open.v1')
		}));
		expect(openStorage).toEqual({ session: '1', local: null });

		// Wait one frame for MapLibre resize + refit to settle after DOM update.
		await page.evaluate(() => new Promise<void>((r) => requestAnimationFrame(() => r())));

		const bodyBoxOpen = (await body.boundingBox())!;
		const stageBoxOpen = (await stage.boundingBox())!;
		const panelBoxOpen = (await panel.boundingBox())!;

		if (isDesktop) {
			// Right-docked ~320px panel, map shrinks to remaining width, no overlay.
			expect(
				panelBoxOpen.x,
				`Dealer panel x=${panelBoxOpen.x} should be on the RIGHT of map right=${stageBoxOpen.x + stageBoxOpen.width}`
			).toBeGreaterThanOrEqual(stageBoxOpen.x + stageBoxOpen.width - 2);
			expect(panelBoxOpen.width).toBeGreaterThanOrEqual(310);
			expect(panelBoxOpen.width).toBeLessThanOrEqual(330);
			expect(
				Math.abs(stageBoxOpen.width - (bodyBoxOpen.width - panelBoxOpen.width)),
				`Map stage (${stageBoxOpen.width}px) should shrink to body (${bodyBoxOpen.width}px) - panel (${panelBoxOpen.width}px)`
			).toBeLessThanOrEqual(2);
			expect(stageBoxOpen.width).toBeLessThan(stageBoxClosed.width - 280);
			if (hasCanvas) {
				await expect
					.poll(async () => Math.round((await canvas.boundingBox())?.width ?? 0))
					.toBeCloseTo(Math.round(stageBoxOpen.width), -1);
			}
		} else {
			// Below-map panel on phones, map retains usable min height (>= 260px), not obscured by overlay.
			expect(
				panelBoxOpen.y,
				`Dealer panel y=${panelBoxOpen.y} should be BELOW map bottom=${stageBoxOpen.y + stageBoxOpen.height}`
			).toBeGreaterThanOrEqual(stageBoxOpen.y + stageBoxOpen.height - 2);
			expect(stageBoxOpen.height, 'Phone map keeps usable height >= 260px').toBeGreaterThanOrEqual(260);
			expect(Math.abs(stageBoxOpen.width - bodyBoxOpen.width)).toBeLessThanOrEqual(2);
			if (hasCanvas) {
				await expect
					.poll(async () => Math.round((await canvas.boundingBox())?.height ?? 0))
					.toBeCloseTo(Math.round(stageBoxOpen.height), -1);
			}
		}

		// MapLibre refit keeps pins + origin in NYC bounds after resize.
		if (hasCanvas) {
			await expect(page.locator('[data-origin-zip="10001"]')).toBeVisible();
			const rawCenter = (await mapRegion.getAttribute('data-map-center')) ?? '';
			const [lat, lng] = rawCenter.split(',').map(Number);
			expect(lat).toBeGreaterThan(40.0);
			expect(lat).toBeLessThan(41.6);
			expect(lng).toBeGreaterThan(-75.2);
			expect(lng).toBeLessThan(-73.0);
		}
		await assertZeroHorizontalOverflow(page, `map-dealers-open@${vp.width}x${vp.height}`);

		// 4. List <-> pin interaction: clicking a dealer row focuses its vehicles; "All dealers" resets.
		const firstRow = panel.locator('button.dealer-row').first();
		if (isDesktop && hasCanvas) {
			await firstRow.hover();
			await expect(page.locator('button.evf-pin.hot')).toHaveCount(1);
		}
		await firstRow.click();
		const allDealersBtn = panel.getByRole('button', { name: 'All dealers' });
		await expect(allDealersBtn).toBeVisible();
		await allDealersBtn.click();
		await expect(panel.locator('button.dealer-row').first()).toBeVisible();

		// Escape inside dealer panel closes it and restores focus to the toggle button; re-open for persistence check.
		await firstRow.focus();
		await page.keyboard.press('Escape');
		await expect(panel).toBeHidden();
		await expect(toggle).toHaveAttribute('aria-expanded', 'false');
		await expect(toggle).toBeFocused();
		await toggle.click();
		await expect(panel).toBeVisible();

		// 5. Persists ON across a new search in the same session.
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=map');
		await expect(toggle).toHaveAttribute('aria-expanded', 'true');
		await expect(panel).toBeVisible();
		await expect(panel.locator('button.dealer-row').first()).toBeVisible();
		await assertZeroHorizontalOverflow(page, `map-dealers-persisted@${vp.width}x${vp.height}`);

		// 6. Resets to OFF on a brand-new session (fresh browser context with empty sessionStorage).
		const freshCtx = await browser.newContext({
			viewport: vp,
			hasTouch: !isDesktop
		});
		try {
			const freshPage = await freshCtx.newPage();
			await installOfflineRoutes(freshPage);
			await freshPage.goto('/inventory/hyundai/ioniq-5?zip=10001&radius=50&view=map');
			const freshToggle = freshPage.locator('[data-map-dealers-toggle]');
			const freshPanel = freshPage.locator('#map-dealers-panel');
			const freshBody = freshPage.locator('[data-map-body]');
			const freshStage = freshPage.locator('[data-map-stage]');

			await expect(freshToggle).toHaveAttribute('aria-expanded', 'false');
			await expect(freshPanel).toBeHidden();
			const fb = (await freshBody.boundingBox())!;
			const fs = (await freshStage.boundingBox())!;
			expect(Math.abs(fs.width - fb.width)).toBeLessThanOrEqual(2);

			// Clicking a dealer pin while list is OFF opens the list showing that dealer's vehicles.
			const freshCanvas = freshPage.locator('.maplibregl-canvas');
			if (browserName !== 'firefox') {
				await expect(freshCanvas).toBeVisible();
			}
			if (await freshCanvas.isVisible()) {
				const firstPin = freshPage.locator('button.evf-pin').first();
				await expect(firstPin).toBeVisible();
				await firstPin.click();
				await expect(freshPanel).toBeVisible();
				await expect(freshToggle).toHaveAttribute('aria-expanded', 'true');
				await expect(freshPanel.getByRole('button', { name: 'All dealers' })).toBeVisible();
			}
		} finally {
			await freshCtx.close();
		}
	});
});

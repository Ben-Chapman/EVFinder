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

/**
 * CompareTable & default-closed Filters verification:
 * - VIN sits in its own far-right column (13px site sans, nowrap, selectable, never inside Vehicle).
 *   Drivetrain column is narrowed to content ("Drive" heading with full "Drivetrain" aria-label/title, <= 60px).
 *   All 7 column headings stay strictly single-line at 14px Barlow Semi Condensed across all sort states, with
 *   zero cell wrap, full VIN visible, and zero horizontal page overflow at 1024, 1280, and 1440 px.
 *   When the container cannot fit all columns natively (e.g. Filters sidebar open at 1024 or 1280 px), the table
 *   scrolls cleanly inside `.wrap` with sticky Star + Vehicle columns.
 * - At >= 768 px (desktop + tablet), Filters starts closed on a fresh session so results take full width;
 *   toggle in ControlRail is >= 44 px tall, exposes active filter count ("Filters · N"), aria-expanded,
 *   aria-controls, focus management (moves to sidebar on open, Escape closes and returns focus to toggle),
 *   and persists open/closed strictly in sessionStorage (evf.filters.open.v1), never localStorage.
 */

// Page width the table leaves to padding (closed) or padding plus the Filters sidebar (open). Measured
// from the page's client width, so classic and overlay scrollbars give the same result.
const DESKTOP_WIDTH_BASELINES = [
	{
		width: 1024,
		height: 800,
		closedGutter: 26,
		openScrolls: true
	},
	{
		width: 1280,
		height: 800,
		closedGutter: 34,
		openScrolls: true
	},
	{
		width: 1440,
		height: 900,
		closedGutter: 34,
		openScrolls: false,
		openGutter: 338
	}
] as const;

test.describe('CompareTable VIN column, narrow Drive, and default-closed Filters', () => {
	for (const vp of DESKTOP_WIDTH_BASELINES) {
		test(`${vp.width}x${vp.height}: single-line 14px headings (all 7 sort states), full VIN visible, zero overflow (closed & open Filters)`, async ({
			page
		}) => {
			await installOfflineRoutes(page);
			await page.setViewportSize({ width: vp.width, height: vp.height });
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');

			const table = page.locator('table');
			await expect(table).toBeVisible();
			await expect(table.locator('tbody tr').first()).toBeVisible();
			await page.evaluate(() => document.fonts.ready);
			await assertZeroHorizontalOverflow(page, `compare-desktop-closed@${vp.width}x${vp.height}`);

			// Filters sidebar starts closed on fresh session so results span full width.
			const filtersToggle = page.locator('[data-filters-toggle]');
			await expect(filtersToggle).toHaveAttribute('aria-expanded', 'false');
			await expect(page.locator('#filters-sidebar')).toBeHidden();

			const sortButtons = table.locator('thead th button.th-sort');
			const count = await sortButtons.count();
			expect(count).toBe(6);

			// Click through every sortable column so we verify single-line geometry across all 7 headings even with active sort arrows.
			for (let i = 0; i < count; i++) {
				await sortButtons.nth(i).click();
				const metrics = await page.evaluate(() => {
					const wrap = document.querySelector('.wrap') as HTMLElement;
					const tbl = document.querySelector('table') as HTMLElement;
					const wrapR = wrap.getBoundingClientRect();
					const headers = [...tbl.querySelectorAll('thead th')].slice(1).map((th) => {
						const btn = th.querySelector('button.th-sort') as HTMLElement | null;
						const lbl = th.querySelector('.th-label') as HTMLElement;
						const cs = getComputedStyle(lbl);
						const lh = parseFloat(cs.lineHeight);
						const r = lbl.getBoundingClientRect();
						const thR = th.getBoundingClientRect();
						const btnR = btn?.getBoundingClientRect();
						return {
							label: lbl.textContent?.trim() ?? '',
							ariaLabel: btn?.getAttribute('aria-label') ?? null,
							title: btn?.getAttribute('title') ?? null,
							width: Math.round(thR.width),
							fontSize: parseFloat(cs.fontSize),
							height: r.height,
							lineHeight: lh,
							thScrollWidth: th.scrollWidth,
							thClientWidth: th.clientWidth,
							btnOverflowRight: btnR ? btnR.right - thR.right : 0
						};
					});
					const firstRow = tbl.querySelector('tbody tr') as HTMLTableRowElement;
					const vinEl = firstRow.querySelector('td.col-vin [data-table-vin]') as HTMLElement;
					const vinR = vinEl.getBoundingClientRect();
					const vinCs = getComputedStyle(vinEl);
					const priceSub = firstRow.querySelector('td.col-price .mt-0\\.5') as HTMLElement | null;
					return {
						pageClientWidth: document.documentElement.clientWidth,
						wrapClientWidth: wrap.clientWidth,
						wrapScrollWidth: wrap.scrollWidth,
						tableClientWidth: tbl.clientWidth,
						tableScrollWidth: tbl.scrollWidth,
						vinFullyVisible: vinR.left >= wrapR.left - 1 && vinR.right <= wrapR.right + 1,
						vinClipped: vinEl.scrollWidth > vinEl.clientWidth + 1,
						vinHeightDelta: Math.abs(vinR.height - parseFloat(vinCs.lineHeight)),
						priceSubHeight: priceSub ? priceSub.getBoundingClientRect().height : 0,
						headers
					};
				});

				// With Filters closed (default), all 8 columns including VIN fit natively with zero table scroll.
				expect(metrics.tableScrollWidth).toBe(metrics.tableClientWidth);
				expect(metrics.tableClientWidth).toBe(metrics.wrapClientWidth);
				expect(metrics.wrapScrollWidth).toBe(metrics.wrapClientWidth);
				expect(metrics.tableClientWidth).toBe(metrics.pageClientWidth - vp.closedGutter);

				expect(metrics.vinFullyVisible, `VIN fully visible @${vp.width}`).toBe(true);
				expect(metrics.vinClipped, `VIN not clipped @${vp.width}`).toBe(false);
				expect(metrics.vinHeightDelta, `VIN stays single-line @${vp.width}`).toBeLessThanOrEqual(2);
				expect(
					metrics.priceSubHeight,
					`Price sub-line stays single-line @${vp.width}`
				).toBeLessThanOrEqual(26);

				// Drive heading is narrowed to content with full Drivetrain a11y metadata.
				const driveHeader = metrics.headers.find((h) => h.label === 'Drive');
				expect(driveHeader, `Drive heading exists @${vp.width}`).toBeDefined();
				expect(driveHeader!.ariaLabel).toBe('Drivetrain');
				expect(driveHeader!.title).toBe('Drivetrain');
				expect(driveHeader!.width, `Drive col narrowed @${vp.width}`).toBeLessThanOrEqual(60);

				// All 7 data columns are present, with VIN as the far-right column.
				expect(metrics.headers.length).toBe(7);
				expect(metrics.headers[metrics.headers.length - 1].label).toBe('VIN');

				for (const h of metrics.headers) {
					expect(h.fontSize, `heading "${h.label}" font-size @${vp.width}`).toBeCloseTo(14, 1);
					expect(
						Math.abs(h.height - h.lineHeight),
						`heading "${h.label}" stays single-line (h=${h.height}, lh=${h.lineHeight}) @${vp.width}`
					).toBeLessThanOrEqual(1.5);
					expect(
						h.thScrollWidth,
						`heading "${h.label}" does not horizontally clip @${vp.width}`
					).toBeLessThanOrEqual(h.thClientWidth + 1);
					expect(
						h.btnOverflowRight,
						`heading "${h.label}" button stays within th bounds @${vp.width}`
					).toBeLessThanOrEqual(1);
				}
			}

			// Open Filters sidebar and verify zero page overflow + graceful container scroll when narrow.
			await filtersToggle.click();
			await expect(filtersToggle).toHaveAttribute('aria-expanded', 'true');
			await expect(page.locator('#filters-sidebar')).toBeVisible();
			await assertZeroHorizontalOverflow(page, `compare-desktop-open@${vp.width}x${vp.height}`);

			const openMetrics = await page.evaluate(() => {
				const wrap = document.querySelector('.wrap') as HTMLElement;
				const tbl = document.querySelector('table') as HTMLElement;
				const vehicleTd = tbl.querySelector('tbody td.col-vehicle') as HTMLElement;
				const colorTd = tbl.querySelector('tbody td.col-color') as HTMLElement;
				const vinEl = tbl.querySelector('tbody td.col-vin [data-table-vin]') as HTMLElement;
				const stickyPos = getComputedStyle(vehicleTd).position;
				const beforeVehLeft = vehicleTd.getBoundingClientRect().left;
				const beforeColLeft = colorTd.getBoundingClientRect().left;
				wrap.scrollLeft = 400;
				const afterScrollLeft = wrap.scrollLeft;
				const afterVehLeft = vehicleTd.getBoundingClientRect().left;
				const afterColLeft = colorTd.getBoundingClientRect().left;
				const wrapR = wrap.getBoundingClientRect();
				const vinR = vinEl.getBoundingClientRect();
				return {
					pageCW: document.documentElement.clientWidth,
					wrapCW: wrap.clientWidth,
					wrapSW: wrap.scrollWidth,
					tblCW: tbl.clientWidth,
					stickyPos,
					afterScrollLeft,
					vehDelta: Math.abs(afterVehLeft - beforeVehLeft),
					colShift: beforeColLeft - afterColLeft,
					vinInWrapAfterScroll: vinR.left >= wrapR.left - 1 && vinR.right <= wrapR.right + 1
				};
			});

			if (vp.openScrolls) {
				expect(openMetrics.wrapSW).toBeGreaterThan(openMetrics.wrapCW);
				expect(openMetrics.stickyPos).toBe('sticky');
				expect(openMetrics.afterScrollLeft).toBeGreaterThan(20);
				expect(openMetrics.vehDelta).toBeLessThanOrEqual(1);
				expect(openMetrics.colShift).toBeGreaterThan(20);
				expect(openMetrics.vinInWrapAfterScroll).toBe(true);
			} else {
				expect(openMetrics.wrapSW).toBe(openMetrics.wrapCW);
				expect(openMetrics.stickyPos).toBe('static');
				expect(openMetrics.vinInWrapAfterScroll).toBe(true);
				expect(openMetrics.tblCW).toBe(openMetrics.pageCW - vp.openGutter);
			}
		});
	}

	// Six-figure MSRPs (e.g. HUMMER EV) with five-figure savings once pushed the delta badge past the Price cell.
	// Without a disclaimer the sub-line stays on one line; with one (e.g. Mercedes-Benz) the badge may wrap.
	for (const width of [900, 1024, 1280, 1440]) {
		for (const disclaimer of [false, true]) {
			test(`${width}px: six-figure MSRP and delta badge fit inside the Price cell${disclaimer ? ' with a disclaimer' : ''}`, async ({
				page
			}) => {
				await installOfflineRoutes(page);
				await page.route(/\/api\/v1\/inventory\//, async (route) => {
					const res = await route.fetch();
					const body = await res.json();
					body.vehicles.forEach(
						(v: { msrp: number; pricing: { advertised: number | null } }, i: number) => {
							v.msrp = 100_390 + i;
							v.pricing.advertised = i % 2 ? 85_448 : 95_448;
						}
					);
					if (disclaimer) body.meta.disclaimers = ['MSRP excludes destination and dealer fees.'];
					await route.fulfill({ response: res, json: body });
				});
				await page.setViewportSize({ width, height: 900 });
				await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
				await expect(page.locator('table tbody tr').first()).toBeVisible();
				await page.evaluate(() => document.fonts.ready);

				const cells = await page.evaluate(() =>
					[...document.querySelectorAll('tbody td.col-price')].map((td) => {
						const sub = (td.querySelector('.badge') as HTMLElement).closest(
							'.mt-0\\.5'
						) as HTMLElement;
						const tdR = td.getBoundingClientRect();
						const contentRight = tdR.right - parseFloat(getComputedStyle(td).paddingRight);
						const rights = [...sub.children].map((c) => c.getBoundingClientRect().right);
						return {
							text: sub.textContent?.replace(/\s+/g, ' ').trim() ?? '',
							hasDisclaimer: !!sub.querySelector('button'),
							overflow: Math.max(...rights) - contentRight,
							height: sub.getBoundingClientRect().height
						};
					})
				);
				expect(cells.length).toBeGreaterThan(0);
				for (const c of cells) {
					expect(c.hasDisclaimer, `"${c.text}" disclaimer shown @${width}`).toBe(disclaimer);
					expect(c.overflow, `"${c.text}" fits @${width}`).toBeLessThanOrEqual(0.5);
					if (!disclaimer)
						expect(c.height, `"${c.text}" stays on one line @${width}`).toBeLessThanOrEqual(26);
				}
			});
		}
	}

	test('1280x800: EXT/INT parity grid, far-right selectable sans VIN, body-size audit, left-aligned Price', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		await page.setViewportSize({ width: 1280, height: 800 });
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');

		const table = page.locator('table');
		await expect(table.locator('tbody tr').first()).toBeVisible();
		await page.evaluate(() => document.fonts.ready);

		// VIN is in its own far-right .col-vin column, NOT inside Vehicle cell.
		await expect(table.locator('thead th.col-vin')).toHaveCount(1);
		await expect(table.locator('td.col-vehicle [data-table-vin]')).toHaveCount(0);
		await expect(table.locator('td.col-vin [data-table-vin]').first()).toBeVisible();

		const audit = await page.evaluate(() => {
			const row = document.querySelector('tbody tr') as HTMLTableRowElement;
			const vehicleTd = row.querySelector('td.col-vehicle') as HTMLElement;
			const vehicleLines = [...vehicleTd.querySelectorAll('span.block')].map(
				(el) => el.textContent?.trim() ?? ''
			);
			const vinTd = row.querySelector('td.col-vin') as HTMLElement;
			const vinEl = vinTd.querySelector('[data-table-vin]') as HTMLElement;
			const vinCs = getComputedStyle(vinEl);

			const colorTd = row.querySelector('td.col-color') as HTMLElement;
			const colorGrid = colorTd.querySelector('.color-grid') as HTMLElement;
			const microLabels = [...colorGrid.querySelectorAll('.label-micro')].map((el) =>
				el.textContent?.trim()
			);
			const chips = [...colorGrid.querySelectorAll('.chip')].map((el) => {
				const r = el.getBoundingClientRect();
				return { w: Math.round(r.width), h: Math.round(r.height), left: r.left };
			});
			const colorTexts = [...colorGrid.querySelectorAll('span.truncate')].map((el) => {
				const cs = getComputedStyle(el);
				return {
					text: el.textContent?.trim(),
					fontSize: parseFloat(cs.fontSize),
					fontWeight: cs.fontWeight,
					color: cs.color
				};
			});

			const driveTd = row.querySelector('td.col-drive') as HTMLElement;
			const driveFs = parseFloat(getComputedStyle(driveTd).fontSize);
			const driveText = driveTd.textContent?.trim() ?? '';

			const priceTh = document.querySelector('thead th.col-price') as HTMLElement;
			const priceTd = row.querySelector('td.col-price') as HTMLElement;
			const pricePrimary = priceTd.querySelector('span.num.block') as HTMLElement;
			const priceSubRow = pricePrimary.nextElementSibling as HTMLElement;
			const msrpSpan = [...priceSubRow.querySelectorAll('span')].find((s) =>
				(s.textContent ?? '').includes('MSRP')
			) as HTMLElement | undefined;
			const badgeEl = priceTd.querySelector('.badge') as HTMLElement | null;

			// Audit every non-.label-micro, non-.sr-only leaf text node in the row for undersized text (< 13px).
			const undersized: { text: string; fontSize: number }[] = [];
			for (const el of row.querySelectorAll('td, td *')) {
				if (el.children.length > 0) continue;
				const txt = el.textContent?.trim();
				if (!txt) continue;
				if (
					el.closest('.label-micro') ||
					el.closest('.sr-only') ||
					el.classList.contains('sr-only')
				)
					continue;
				const fs = parseFloat(getComputedStyle(el).fontSize);
				if (fs < 12.9) {
					undersized.push({ text: txt, fontSize: fs });
				}
			}

			return {
				bodyFontSize: parseFloat(getComputedStyle(document.querySelector('table')!).fontSize),
				vehicleLines,
				vinText: vinEl.textContent?.trim() ?? '',
				vinFontFamily: vinCs.fontFamily,
				vinFontSize: parseFloat(vinCs.fontSize),
				vinWhiteSpace: vinCs.whiteSpace,
				vinUserSelect:
					vinCs.userSelect ||
					(vinCs as CSSStyleDeclaration & { webkitUserSelect?: string }).webkitUserSelect ||
					'',
				vinInsideButton: !!vinEl.closest('button'),
				vinHasCopyButton: !!vinTd.querySelector('button'),
				microLabels,
				chips,
				colorTexts,
				driveFs,
				driveText,
				priceThAlign: getComputedStyle(priceTh).textAlign,
				priceTdAlign: getComputedStyle(priceTd).textAlign,
				priceLeftDelta: Math.abs(
					pricePrimary.getBoundingClientRect().left - priceSubRow.getBoundingClientRect().left
				),
				msrpFs: msrpSpan ? parseFloat(getComputedStyle(msrpSpan).fontSize) : null,
				badgeFs: badgeEl ? parseFloat(getComputedStyle(badgeEl).fontSize) : null,
				undersized
			};
		});

		// 1. Vehicle cell shows Year+Model line 1 + Trim line 2 (no VIN).
		expect(audit.vehicleLines.length).toBeGreaterThanOrEqual(2);
		expect(audit.vehicleLines[0]).toMatch(/^20\d{2}\s+/);
		expect(audit.vehicleLines.join(' ')).not.toMatch(/\b[A-HJ-NPR-Z0-9]{17}\b/);

		// 2. Interior vs Exterior parity & grid alignment.
		expect(audit.microLabels).toEqual(['EXT', 'INT']);
		expect(audit.chips).toHaveLength(2);
		expect(audit.chips[0].w).toBe(14);
		expect(audit.chips[0].h).toBe(14);
		expect(audit.chips[1].w).toBe(audit.chips[0].w);
		expect(audit.chips[1].h).toBe(audit.chips[0].h);
		expect(Math.abs(audit.chips[0].left - audit.chips[1].left)).toBeLessThanOrEqual(1);
		expect(audit.colorTexts).toHaveLength(2);
		expect(audit.colorTexts[1].fontSize).toBe(audit.colorTexts[0].fontSize);
		expect(audit.colorTexts[1].fontWeight).toBe(audit.colorTexts[0].fontWeight);
		expect(audit.colorTexts[1].color).toBe(audit.colorTexts[0].color);

		// 3. Far-right VIN column: 17 contiguous chars, site sans (not monospace), 13px, nowrap, selectable, no button.
		expect(audit.vinText).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
		expect(audit.vinFontFamily.toLowerCase()).not.toContain('mono');
		expect(audit.vinFontFamily.toLowerCase()).not.toContain('inconsolata');
		expect(audit.vinFontSize).toBeCloseTo(audit.bodyFontSize, 1);
		expect(audit.vinWhiteSpace).toBe('nowrap');
		expect(audit.vinUserSelect).not.toBe('none');
		expect(audit.vinInsideButton).toBe(false);
		expect(audit.vinHasCopyButton).toBe(false);

		// Clicking the VIN does NOT open the detail drawer (stays selectable without accidental navigation).
		await table.locator('td.col-vin [data-table-vin]').first().click();
		await expect(page.getByRole('dialog')).toHaveCount(0);

		// 4. Drivetrain short code & full-row body size audit (zero undersized cells).
		expect(audit.driveText).toMatch(/^(AWD|RWD|FWD|4WD|—)$/);
		expect(audit.driveFs).toBeCloseTo(audit.bodyFontSize, 1);
		if (audit.msrpFs != null) expect(audit.msrpFs).toBeCloseTo(audit.bodyFontSize, 1);
		if (audit.badgeFs != null) expect(audit.badgeFs).toBeCloseTo(audit.bodyFontSize, 1);
		expect(audit.undersized, 'no undersized data cells in CompareTable row').toEqual([]);

		// 5. Price header & cells left-aligned, including MSRP/delta sub-line.
		expect(audit.priceThAlign).toBe('left');
		expect(audit.priceTdAlign).toBe('left');
		expect(audit.priceLeftDelta).toBeLessThanOrEqual(1);
	});

	test('Filters hidden by default at >= 768px, 44px toggle with active count, focus/Escape a11y, sessionStorage-only persistence', async ({
		page,
		browser
	}) => {
		await installOfflineRoutes(page);
		await page.setViewportSize({ width: 1280, height: 800 });
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await expect(page.locator('table tbody tr').first()).toBeVisible();

		const toggle = page.locator('[data-filters-toggle]');
		const sidebar = page.locator('#filters-sidebar');

		// 1. Fresh session starts closed, toggle is >= 44px tall, aria-controls points to #filters-sidebar.
		await expect(toggle).toHaveAttribute('aria-expanded', 'false');
		await expect(toggle).toHaveAttribute('aria-controls', 'filters-sidebar');
		await expect(sidebar).toBeHidden();
		await expect(sidebar).toHaveAttribute('hidden', '');
		const toggleBox = await toggle.boundingBox();
		expect(toggleBox?.height ?? 0).toBeGreaterThanOrEqual(44);
		await expect(toggle).toHaveText('Filters');

		// 2. Opening moves focus to #filters-sidebar and sets sessionStorage ONLY (never localStorage).
		await toggle.click();
		await expect(toggle).toHaveAttribute('aria-expanded', 'true');
		await expect(sidebar).toBeVisible();
		const focusedOpenId = await page.evaluate(() => document.activeElement?.id ?? '');
		expect(focusedOpenId).toBe('filters-sidebar');

		const storageOpen = await page.evaluate(() => ({
			session: sessionStorage.getItem('evf.filters.open.v1'),
			local: localStorage.getItem('evf.filters.open.v1')
		}));
		expect(storageOpen.session).toBe('1');
		expect(storageOpen.local).toBeNull();

		// 3. Apply 2 filters -> toggle shows active filter count ("Filters · 2"), even after closing via Escape!
		await sidebar.getByRole('button', { name: /^Blue\s+\d+$/ }).click();
		await page.getByRole('button', { name: 'On lot', exact: true }).click();
		await expect(toggle).toContainText('Filters · 2');

		// Focus inside sidebar and press Escape -> closes sidebar and returns focus to toggle.
		await sidebar.focus();
		await page.keyboard.press('Escape');
		await expect(toggle).toHaveAttribute('aria-expanded', 'false');
		await expect(sidebar).toBeHidden();
		const focusedAfterEsc = await page.evaluate(() =>
			document.activeElement?.hasAttribute('data-filters-toggle')
		);
		expect(focusedAfterEsc).toBe(true);
		await expect(toggle).toContainText('Filters · 2');

		const storageClosed = await page.evaluate(() => ({
			session: sessionStorage.getItem('evf.filters.open.v1'),
			local: localStorage.getItem('evf.filters.open.v1')
		}));
		expect(storageClosed.session).toBeNull();
		expect(storageClosed.local).toBeNull();

		// 4. Open again, reload in same session -> stays open!
		await toggle.click();
		await expect(sidebar).toBeVisible();
		await page.reload();
		await expect(page.locator('table tbody tr').first()).toBeVisible();
		await expect(toggle).toHaveAttribute('aria-expanded', 'true');
		await expect(sidebar).toBeVisible();

		// 5. Fresh browser context (new session) starts closed!
		const freshCtx = await browser.newContext({ viewport: { width: 1280, height: 800 } });
		try {
			const freshPage = await freshCtx.newPage();
			await installOfflineRoutes(freshPage);
			await freshPage.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(freshPage.locator('table tbody tr').first()).toBeVisible();
			await expect(freshPage.locator('[data-filters-toggle]')).toHaveAttribute(
				'aria-expanded',
				'false'
			);
			await expect(freshPage.locator('#filters-sidebar')).toBeHidden();
		} finally {
			await freshCtx.close();
		}

		// 6. Tablet width (820x1180) opens FilterSheet with aria-controls="filters-sheet" and persists in sessionStorage.
		const tabletCtx = await browser.newContext({ viewport: { width: 820, height: 1180 } });
		try {
			const tPage = await tabletCtx.newPage();
			await installOfflineRoutes(tPage);
			await tPage.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(tPage.locator('table tbody tr').first()).toBeVisible();
			const tToggle = tPage.locator('[data-filters-toggle]');
			await expect(tToggle).toHaveAttribute('aria-expanded', 'false');
			const tBox = await tToggle.boundingBox();
			expect(tBox?.height ?? 0).toBeGreaterThanOrEqual(44);

			await tToggle.click();
			await expect(tToggle).toHaveAttribute('aria-expanded', 'true');
			await expect(tToggle).toHaveAttribute('aria-controls', 'filters-sheet');
			await expect(tPage.locator('#filters-sheet')).toBeVisible();
			expect(await tPage.evaluate(() => sessionStorage.getItem('evf.filters.open.v1'))).toBe('1');
			expect(await tPage.evaluate(() => localStorage.getItem('evf.filters.open.v1'))).toBeNull();
		} finally {
			await tabletCtx.close();
		}

		// 7. Phone (< 768px, 390x844) behavior unchanged: starts closed, never writes evf.filters.open.v1.
		const phoneCtx = await browser.newContext({ viewport: { width: 390, height: 844 } });
		try {
			const pPage = await phoneCtx.newPage();
			await installOfflineRoutes(pPage);
			await pPage.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
			await expect(
				pPage.getByRole('list', { name: 'Vehicles' }).locator('li').first()
			).toBeVisible();
			const pToggle = pPage.locator('[data-filters-toggle]');
			await expect(pToggle).toHaveAttribute('aria-expanded', 'false');
			await pToggle.click();
			await expect(pPage.locator('#filters-sheet')).toBeVisible();
			expect(await pPage.evaluate(() => sessionStorage.getItem('evf.filters.open.v1'))).toBeNull();
			expect(await pPage.evaluate(() => localStorage.getItem('evf.filters.open.v1'))).toBeNull();
		} finally {
			await phoneCtx.close();
		}
	});
});

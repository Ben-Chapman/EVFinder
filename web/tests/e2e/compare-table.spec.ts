import { expect, test } from '@playwright/test';
import { assertZeroHorizontalOverflow, installOfflineRoutes } from './helpers.ts';

/**
 * Q35 CompareTable desktop verification:
 * - Column headings at 14px (0.875rem) Barlow Semi Condensed stay strictly single-line (height == line-height)
 *   with zero horizontal clipping across 1024, 1280, and 1440 px desktop widths even when sorting any column.
 * - Table scrollWidth and clientWidth stay pixel-identical to the pre-Q35 measurements at each width.
 * - Interior colour matches exterior chip size (14px), font size (13px), weight, and ink, prefixed by EXT/INT
 *   .label-micro labels aligned in a CSS grid so exterior & interior chips share identical left coordinates.
 * - VIN renders as a second line inside the Vehicle cell (no extra column) in selectable site sans at body size.
 * - Drivetrain, MSRP, PriceDelta badges, and all other body data match >= 13px table body size.
 * - Price header and cells (including MSRP + delta sub-line) are left-aligned.
 */

const DESKTOP_WIDTH_BASELINES = [
	{ width: 1024, height: 800, chromiumWidth: 679, webkitWidth: 694 },
	{ width: 1280, height: 800, chromiumWidth: 927, webkitWidth: 942 },
	{ width: 1440, height: 900, chromiumWidth: 1087, webkitWidth: 1102 }
] as const;

test.describe('CompareTable desktop typography, alignment, and empirical heading geometry (Q35)', () => {
	for (const vp of DESKTOP_WIDTH_BASELINES) {
		test(`${vp.width}x${vp.height}: single-line 14px headings (all sort states) and unchanged table scrollWidth/clientWidth`, async ({
			page,
			browserName
		}) => {
			await installOfflineRoutes(page);
			await page.setViewportSize({ width: vp.width, height: vp.height });
			await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');

			const table = page.locator('table');
			await expect(table).toBeVisible();
			await expect(table.locator('tbody tr').first()).toBeVisible();
			await page.evaluate(() => document.fonts.ready);
			await assertZeroHorizontalOverflow(page, `compare-desktop@${vp.width}x${vp.height}`);

			const sortButtons = table.locator('thead th button.th-sort');
			const count = await sortButtons.count();
			expect(count).toBe(6);

			// Click through every sortable column so we verify single-line geometry even with the active sort arrow.
			for (let i = 0; i < count; i++) {
				await sortButtons.nth(i).click();
				const metrics = await page.evaluate(() => {
					const wrap = document.querySelector('.wrap') as HTMLElement;
					const tbl = document.querySelector('table') as HTMLElement;
					const headers = [...tbl.querySelectorAll('thead th')].slice(1).map((th) => {
						const btn = th.querySelector('button.th-sort') as HTMLElement;
						const lbl = th.querySelector('.th-label') as HTMLElement;
						const cs = getComputedStyle(lbl);
						const lh = parseFloat(cs.lineHeight);
						const r = lbl.getBoundingClientRect();
						const thR = th.getBoundingClientRect();
						const btnR = btn.getBoundingClientRect();
						return {
							label: lbl.textContent?.trim() ?? '',
							fontSize: parseFloat(cs.fontSize),
							height: r.height,
							lineHeight: lh,
							thScrollWidth: th.scrollWidth,
							thClientWidth: th.clientWidth,
							btnOverflowRight: btnR.right - thR.right
						};
					});
					return {
						wrapClientWidth: wrap.clientWidth,
						tableClientWidth: tbl.clientWidth,
						tableScrollWidth: tbl.scrollWidth,
						headers
					};
				});

				// Table width must never grow beyond its container or its pre-Q35 desktop measurement.
				expect(metrics.tableScrollWidth).toBe(metrics.tableClientWidth);
				expect(metrics.tableClientWidth).toBe(metrics.wrapClientWidth);
				if (browserName === 'chromium') {
					expect(metrics.tableClientWidth).toBe(vp.chromiumWidth);
					expect(metrics.tableScrollWidth).toBe(vp.chromiumWidth);
				} else if (browserName === 'webkit') {
					expect(metrics.tableClientWidth).toBe(vp.webkitWidth);
					expect(metrics.tableScrollWidth).toBe(vp.webkitWidth);
				} else {
					expect(metrics.tableClientWidth).toBeLessThanOrEqual(vp.webkitWidth);
					expect(metrics.tableClientWidth).toBeGreaterThanOrEqual(vp.chromiumWidth);
				}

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
		});
	}

	test('1280x800: EXT/INT parity grid, selectable sans VIN in Vehicle cell, body-size audit, left-aligned Price', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		await page.setViewportSize({ width: 1280, height: 800 });
		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');

		const table = page.locator('table');
		await expect(table.locator('tbody tr').first()).toBeVisible();
		await page.evaluate(() => document.fonts.ready);

		// No separate VIN column — VIN lives inside Vehicle cell as line 2.
		await expect(table.locator('.col-vin')).toHaveCount(0);

		const audit = await page.evaluate(() => {
			const row = document.querySelector('tbody tr') as HTMLTableRowElement;
			const vehicleTd = row.querySelector('td.col-vehicle') as HTMLElement;
			const vinEl = vehicleTd.querySelector('[data-table-vin]') as HTMLElement;
			const vinCs = getComputedStyle(vinEl);

			const colorTd = row.querySelector('td.col-color') as HTMLElement;
			const colorGrid = colorTd.querySelector('.color-grid') as HTMLElement;
			const microLabels = [...colorGrid.querySelectorAll('.label-micro')].map((el) => el.textContent?.trim());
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
				if (el.closest('.label-micro') || el.closest('.sr-only') || el.classList.contains('sr-only')) continue;
				const fs = parseFloat(getComputedStyle(el).fontSize);
				if (fs < 12.9) {
					undersized.push({ text: txt, fontSize: fs });
				}
			}

			return {
				bodyFontSize: parseFloat(getComputedStyle(document.querySelector('table')!).fontSize),
				vinText: vinEl.textContent?.trim() ?? '',
				vinFontFamily: vinCs.fontFamily,
				vinFontSize: parseFloat(vinCs.fontSize),
				vinUserSelect: vinCs.userSelect || (vinCs as CSSStyleDeclaration & { webkitUserSelect?: string }).webkitUserSelect || '',
				vinInsideButton: !!vinEl.closest('button'),
				microLabels,
				chips,
				colorTexts,
				driveFs,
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

		// 1. Interior vs Exterior parity & grid alignment.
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

		// 2. VIN in Vehicle cell: 17 contiguous chars, site sans (not monospace), body size (13px), selectable, not inside button.
		expect(audit.vinText).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
		expect(audit.vinFontFamily.toLowerCase()).not.toContain('mono');
		expect(audit.vinFontFamily.toLowerCase()).not.toContain('inconsolata');
		expect(audit.vinFontSize).toBeCloseTo(audit.bodyFontSize, 1);
		expect(audit.vinUserSelect).not.toBe('none');
		expect(audit.vinInsideButton).toBe(false);

		// Clicking the VIN does NOT open the detail drawer (stays selectable without accidental navigation).
		await table.locator('[data-table-vin]').first().click();
		await expect(page.getByRole('dialog')).toHaveCount(0);

		// 3. Drivetrain & full-row body size audit (zero undersized cells).
		expect(audit.driveFs).toBeCloseTo(audit.bodyFontSize, 1);
		if (audit.msrpFs != null) expect(audit.msrpFs).toBeCloseTo(audit.bodyFontSize, 1);
		if (audit.badgeFs != null) expect(audit.badgeFs).toBeCloseTo(audit.bodyFontSize, 1);
		expect(audit.undersized, 'no undersized data cells in CompareTable row').toEqual([]);

		// 4. Price header & cells left-aligned, including MSRP/delta sub-line.
		expect(audit.priceThAlign).toBe('left');
		expect(audit.priceTdAlign).toBe('left');
		expect(audit.priceLeftDelta).toBeLessThanOrEqual(1);
	});
});

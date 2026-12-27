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
import { expect, type Locator, type Page } from '@playwright/test';

export const FIXED_BROWSER_TIME = new Date('2026-12-07T15:05:00Z');

/**
 * Installs a fixed browser clock, offline route stubs, and deterministic theme for visual specs.
 * Offline routes (incl. the landing-model pin init script) go first: WebKit bundles init scripts
 * into one, and the theme script below throws before `<html>` exists, which would skip any script
 * registered after it.
 */
export async function prepVisualPage(page: Page, theme: 'light' | 'dark' = 'light'): Promise<void> {
	await page.clock.install({ time: FIXED_BROWSER_TIME });
	await installOfflineRoutes(page);
	await page.addInitScript((mode) => {
		localStorage.setItem('evf.theme', mode);
		document.documentElement.dataset.theme = mode;
	}, theme);
}

const LOCAL_VEHICLE_WEBP = readFileSync(
	resolve(import.meta.dirname, '../fixtures/2023-ioniq5-2-480.webp')
);

/** GM AEC hotlinked configurator renders (Chevrolet, GMC, Cadillac). */
const GM_IMAGE_HOST_RE = /^cgi\.(?:chevrolet|gmc|gm|cadillac)\.com$/;

const OFFLINE_MAP_STYLE = JSON.stringify({
	version: 8,
	name: 'offline-test-style',
	sources: {
		carto: {
			type: 'vector',
			tiles: [
				'https://tiles.basemaps.cartocdn.com/v/test/{z}/{x}/{y}.mvt',
				'https://a.basemaps.cartocdn.com/v/test/{z}/{x}/{y}.mvt'
			],
			minzoom: 0,
			maxzoom: 14
		}
	},
	layers: [{ id: 'bg', type: 'background', paint: { 'background-color': '#f4f6f8' } }]
});

interface CatalogProbe {
	makes: {
		enabled: boolean;
		models: { slug: string; enabled: boolean; commercial: boolean; showcase: unknown[] }[];
		slug: string;
	}[];
}

/**
 * `/` opens on a random selectable EV (`catalog.pickRandomModelKey`). Pin `Math.random` to the slot of
 * `modelKey` in the same pool the app draws from (enabled models with showcase photos, catalog order)
 * so E2E and visual baselines always land on it.
 */
export async function pinLandingModel(page: Page, modelKey = 'hyundai/ioniq-5'): Promise<void> {
	const res = await page.request.get('/api/v1/catalog');
	expect(res.ok()).toBe(true);
	const catalog = (await res.json()) as CatalogProbe;
	const pool: string[] = [];
	for (const make of catalog.makes) {
		for (const m of [...make.models].sort((a, b) => Number(a.commercial) - Number(b.commercial))) {
			if (make.enabled && m.enabled && m.showcase.length > 0) pool.push(`${make.slug}/${m.slug}`);
		}
	}
	const idx = pool.indexOf(modelKey);
	expect(idx, `${modelKey} is a selectable model with photos`).toBeGreaterThanOrEqual(0);
	// Pinned only while the document is on `/` (the landing draw); every other route keeps the real
	// Math.random so libraries that rely on it (maplibre) behave normally.
	await page.addInitScript(
		(r) => {
			const real = Math.random.bind(Math);
			Math.random = () => (location.pathname === '/' ? r : real());
		},
		(idx + 0.5) / pool.length
	);
}

/**
 * Intercepts external manufacturer CDN images, configured basemap hosts, and analytics so Playwright
 * runs 100% offline while still exercising real browser CSP enforcement.
 * Also pins the random landing model to Hyundai IONIQ 5 (see {@link pinLandingModel}) unless
 * `pinLanding` is false, which leaves the real `Math.random` in place for specs that seed it.
 */
export async function installOfflineRoutes(
	page: Page,
	{ pinLanding = true }: { pinLanding?: boolean } = {}
): Promise<string[]> {
	if (pinLanding) await pinLandingModel(page);
	const externalHosts: string[] = [];

	await page.route(/^https?:\/\/(?!127\.0\.0\.1|localhost)/i, async (route) => {
		const url = route.request().url();
		const host = new URL(url).hostname;
		externalHosts.push(host);

		if (host.includes('plausible.io')) {
			await route.fulfill({ status: 200, contentType: 'application/javascript', body: '' });
			return;
		}
		// Browser CSP has already filtered image requests, so any manufacturer render reaching this
		// route is an allowed img-src host.
		if (
			(route.request().resourceType() === 'image' && !host.endsWith('cartocdn.com')) ||
			host.includes('scene7.com') ||
			host.includes('hyundaiusa.com') ||
			GM_IMAGE_HOST_RE.test(host)
		) {
			await route.fulfill({
				status: 200,
				contentType: 'image/webp',
				body: LOCAL_VEHICLE_WEBP
			});
			return;
		}
		if (host === 'basemaps.cartocdn.com' || host.endsWith('.basemaps.cartocdn.com')) {
			if (url.endsWith('.json')) {
				await route.fulfill({
					status: 200,
					contentType: 'application/json',
					headers: { 'access-control-allow-origin': '*' },
					body: OFFLINE_MAP_STYLE
				});
			} else {
				await route.fulfill({
					status: 204,
					headers: { 'access-control-allow-origin': '*' },
					body: ''
				});
			}
			return;
		}
		// Any other unexpected third-party request fails immediately.
		await route.abort('blockedbyclient');
	});

	return externalHosts;
}

export interface OverflowOffender {
	tag: string;
	position: string;
	left: number;
	right: number;
	vw: number;
	text: string;
}

/**
 * Zero-horizontal-overflow check that cannot be bypassed by `overflow-x: clip/hidden`:
 * 1. Injects `html, body { overflow-x: visible !important }` and checks document/body scrollWidth.
 * 2. Walks every rendered element (including `position: fixed`, `position: sticky`, and portals)
 *    and asserts `left >= -0.5` and `right <= visualViewport.width + 0.5`.
 *    Only non-fixed elements inside a declared horizontal scroller (`overflow-x: auto | scroll`
 *    whose own box fits within `[0, vw + 0.5]`) are exempt, plus transformed elements (e.g. a thumbnail
 *    photo zoomed with `transform: scale()`) inside an `overflow-x: hidden | clip` box that fits the same
 *    bounds: the box clips what the transform enlarges. Untransformed content cut off by a clipping box is
 *    still reported.
 */
export async function findHorizontalOverflow(page: Page): Promise<{
	docOverflow: number;
	bodyOverflow: number;
	vw: number;
	offenders: OverflowOffender[];
}> {
	return page.evaluate(() => {
		const style = document.createElement('style');
		style.id = 'evf-overflow-check';
		style.textContent = 'html, body { overflow-x: visible !important; }';
		document.head.appendChild(style);

		try {
			const vw = window.visualViewport?.width ?? document.documentElement.clientWidth;
			const docOverflow =
				document.documentElement.scrollWidth - document.documentElement.clientWidth;
			const bodyOverflow = document.body.scrollWidth - document.body.clientWidth;
			const offenders: OverflowOffender[] = [];

			const SCROLLERS = ['auto', 'scroll'];
			const CLIPPERS = ['hidden', 'clip'];
			/** Any ancestor below body whose overflow-x is one of `kinds` and whose box fits the viewport. */
			const isInsideFittingAncestor = (el: Element, kinds: string[]): boolean => {
				let cur = el.parentElement;
				while (cur && cur !== document.documentElement && cur !== document.body) {
					const cs = getComputedStyle(cur);
					if (kinds.includes(cs.overflowX)) {
						const r = cur.getBoundingClientRect();
						if (r.left >= -0.5 && r.right <= vw + 0.5) return true;
					}
					cur = cur.parentElement;
				}
				return false;
			};

			for (const el of document.querySelectorAll('*')) {
				if (el === document.documentElement || el === document.body) continue;
				const cs = getComputedStyle(el);
				if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity) === 0) {
					continue;
				}
				if (el.classList.contains('sr-only')) continue;
				const rect = el.getBoundingClientRect();
				if (rect.width === 0 || rect.height === 0) continue;

				const isFixed = cs.position === 'fixed';
				if (!isFixed && isInsideFittingAncestor(el, SCROLLERS)) continue;
				const isTransformed = [cs.transform, cs.scale, cs.translate, cs.rotate].some(
					(v) => v && v !== 'none'
				);
				if (!isFixed && isTransformed && isInsideFittingAncestor(el, CLIPPERS)) continue;

				if (rect.left < -0.5 || rect.right > vw + 0.5) {
					offenders.push({
						tag: `${el.tagName.toLowerCase()}${el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.') : ''}`,
						position: cs.position,
						left: Math.round(rect.left * 10) / 10,
						right: Math.round(rect.right * 10) / 10,
						vw: Math.round(vw * 10) / 10,
						text: (el.textContent ?? '').trim().slice(0, 40)
					});
					if (offenders.length >= 10) break;
				}
			}

			return { docOverflow, bodyOverflow, vw, offenders };
		} finally {
			style.remove();
		}
	});
}

export async function assertZeroHorizontalOverflow(page: Page, context: string): Promise<void> {
	// Wait for finite enter/exit animations (e.g. sheet slide-in) to settle before measuring rects.
	await page.evaluate(async () => {
		const finite = document
			.getAnimations()
			.filter((a) => Number.isFinite(a.effect?.getComputedTiming().iterations ?? 1));
		await Promise.allSettled(finite.map((a) => a.finished));
		await new Promise<void>((r) => requestAnimationFrame(() => r()));
	});
	const result = await findHorizontalOverflow(page);
	expect(
		result.docOverflow,
		`${context}: documentElement.scrollWidth overflow (${result.docOverflow}px at vw=${result.vw})`
	).toBeLessThanOrEqual(0.5);
	expect(
		result.bodyOverflow,
		`${context}: body.scrollWidth overflow (${result.bodyOverflow}px at vw=${result.vw})`
	).toBeLessThanOrEqual(0.5);
	expect(
		result.offenders,
		`${context}: element(s) exceeded viewport width ${result.vw}px: ${JSON.stringify(result.offenders)}`
	).toEqual([]);
}

/**
 * No-focus-zoom and WCAG 1.4.4 viewport meta checks:
 * - Viewport meta never disables user zoom (`maximum-scale`, `user-scalable=no`).
 * - Every visible text-entry control computes `font-size >= 16px`.
 * - Focusing each visible text-entry control keeps `visualViewport.scale === 1` and `scrollX === 0`.
 */
export async function assertNoFocusZoomAndMinFontSize(page: Page, context: string): Promise<void> {
	const meta = await page.locator('meta[name="viewport"]').getAttribute('content');
	expect(meta ?? '', `${context}: viewport meta present`).toContain('width=device-width');
	expect(meta ?? '', `${context}: no maximum-scale`).not.toMatch(/maximum-scale/i);
	expect(meta ?? '', `${context}: no user-scalable=no`).not.toMatch(/user-scalable\s*=\s*no/i);

	const selector =
		'input:not([type="checkbox"]):not([type="radio"]):not([type="range"]):not([type="button"]):not([type="submit"]):not([type="hidden"]), select, textarea, [contenteditable]:not([contenteditable="false"])';
	const controls = page.locator(selector);
	const count = await controls.count();
	for (let i = 0; i < count; i++) {
		const el = controls.nth(i);
		if (!(await el.isVisible())) continue;
		const fontSize = await el.evaluate((node) => parseFloat(getComputedStyle(node).fontSize));
		expect(fontSize, `${context}: control #${i} font-size >= 16px`).toBeGreaterThanOrEqual(16);

		await el.focus();
		const vp = await page.evaluate(() => ({
			scale: window.visualViewport?.scale ?? 1,
			scrollX: window.scrollX
		}));
		expect(vp.scale, `${context}: visualViewport.scale stays 1 after focusing control #${i}`).toBe(
			1
		);
		expect(vp.scrollX, `${context}: scrollX stays 0 after focusing control #${i}`).toBe(0);
		await assertZeroHorizontalOverflow(page, `${context}:focused-control#${i}`);
	}
}

/** Desktop (>= 1024px) renders results as a table; narrower layouts render the Vehicles list. */
export async function isWideLayout(page: Page): Promise<boolean> {
	return page.evaluate(() => window.innerWidth >= 1024);
}

export async function resultRows(page: Page): Promise<Locator> {
	return (await isWideLayout(page))
		? page.locator('tbody tr')
		: page.getByRole('list', { name: 'Vehicles' }).locator('li');
}

export async function openFirstVehicle(page: Page): Promise<void> {
	if (await isWideLayout(page)) {
		await page.locator('tbody tr').first().click();
	} else {
		await page
			.getByRole('button', { name: /Open details/ })
			.first()
			.click();
	}
}

/**
 * Landing picker (desktop two-pane and phone sheet alike): replace the preselected default model
 * (Hyundai IONIQ 5, `catalog/config.yaml` `defaultModel`) with the model matching `rowName`, found
 * through the picker search box, then close the picker.
 */
export async function chooseModelOnLanding(
	page: Page,
	search: string,
	rowName: RegExp
): Promise<void> {
	const picker = page.locator('[data-model-picker]');
	await picker.click();
	const pickerSearch = page.getByPlaceholder(/Search \d+ EVs by make or model/);
	await pickerSearch.fill(search);
	const row = page.getByRole('button', { name: rowName }).first();
	await expect(row).toHaveAttribute('aria-pressed', 'false');
	await row.click();
	await expect(row).toHaveAttribute('aria-pressed', 'true');
	await pickerSearch.fill('IONIQ 5');
	const defaultRow = page.getByRole('button', { name: /^Hyundai IONIQ 5(?! N)/ }).first();
	await expect(defaultRow).toHaveAttribute('aria-pressed', 'true');
	await defaultRow.click();
	await expect(defaultRow).toHaveAttribute('aria-pressed', 'false');
	await expect(picker).not.toHaveAttribute('aria-label', /Hyundai IONIQ 5/);
	await page.getByRole('button', { name: /^Done/ }).click();
	await expect(pickerSearch).toBeHidden();
	await expect(picker).not.toContainText('IONIQ 5');
}

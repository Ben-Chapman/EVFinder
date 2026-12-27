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
import { installOfflineRoutes, openFirstVehicle, resultRows } from './helpers.ts';

/**
 * High-value edge cases the make-specific journeys and the visual baselines do not cover:
 * the random landing draw, invalid and missing ZIPs, unknown/retired/over-limit/malformed URLs, the
 * 5-model picker cap with the hero filmstrip, theme persistence, multi-make cross-shopping, and the
 * desktop Escape affordances. 100% offline through {@link installOfflineRoutes}.
 */

const ZIP_MESSAGE = 'Please enter a valid US ZIP Code.';
const MODELS_MAX_MESSAGE = 'You can search up to 5 vehicles. Remove one to add another.';
const THREE_MAKES = 'hyundai/ioniq-5,ford/mustang-mach-e,audi/q6-etron';
const SIX_MODELS =
	'hyundai/ioniq-5,kia/ev6,ford/mustang-mach-e,bmw/i5,audi/q6-etron,volkswagen/id.4';
const UNKNOWN_INVENTORY_PATHS = [
	'/inventory/fake-make/fake-model?zip=90210&radius=25',
	'/inventory/hyundai/nonexistent?zip=90210&radius=25'
];
// Retired nameplates remain recognized server-side (noindex) and absent from the catalog, so they fall back to `/`.
const RETIRED_INVENTORY_PATHS = [
	'/inventory/ford/f-150-lightning?zip=90210&radius=25',
	'/inventory/chevrolet/bolt-ev?zip=90210&radius=25'
];

interface PageProbe {
	consoleErrors: string[];
	pageErrors: string[];
	inventoryRequests: string[];
}

/** Firefox logs a font download that a navigation cancels (NS_BINDING_ABORTED) as a console error. */
const ABORTED_FONT_LOAD = /downloadable font: download failed .*status=2152398850\b/;

/** Console errors, uncaught page errors, and inventory API calls one page makes. */
function probePage(page: Page): PageProbe {
	const probe: PageProbe = { consoleErrors: [], pageErrors: [], inventoryRequests: [] };
	page.on('console', (msg) => {
		if (msg.type() === 'error' && !ABORTED_FONT_LOAD.test(msg.text()))
			probe.consoleErrors.push(msg.text());
	});
	page.on('pageerror', (err) => probe.pageErrors.push(err.message));
	page.on('request', (req) => {
		if (req.url().includes('/api/v1/inventory/')) probe.inventoryRequests.push(req.url());
	});
	return probe;
}

/** md breakpoint (768px): popovers and side drawers above, bottom sheets below. */
const isDesktop = (page: Page): boolean => (page.viewportSize()?.width ?? 0) >= 768;

test.describe('edge cases', () => {
	test('landing draws a different random EV per load, each with a rendered hero photo', async ({
		browser
	}) => {
		const baseURL = test.info().project.use.baseURL;
		const draws: { heading: string; chip: string; hero: string }[] = [];
		const consoleErrors: string[] = [];

		for (const seed of [0, 0.55]) {
			const context = await browser.newContext({ baseURL });
			try {
				const page = await context.newPage();
				page.on('console', (msg) => {
					if (msg.type() === 'error') consoleErrors.push(`${seed}: ${msg.text()}`);
				});
				await installOfflineRoutes(page, { pinLanding: false });
				// A constant draw: 0 -> the first catalog model, 0.55 -> a different slot of the same pool.
				await page.addInitScript((value: number) => {
					Math.random = () => value;
				}, seed);

				await page.goto('/');
				await expect(page.getByText('Find your new', { exact: true })).toBeVisible();
				const hero = page
					.locator('section.stage [aria-label="Selected vehicles"] figure img')
					.first();
				await expect(hero).toBeVisible();
				await expect
					.poll(() => hero.evaluate((img: HTMLImageElement) => img.naturalWidth))
					.toBeGreaterThan(0);

				// Desktop landing never scrolls: no hidden touch-target pseudo-element may stretch the document.
				const viewport = page.viewportSize();
				if (viewport && viewport.width >= 768 && viewport.height >= 700) {
					const overflow = await page.evaluate(() => ({
						x: document.documentElement.scrollWidth - document.documentElement.clientWidth,
						y: document.documentElement.scrollHeight - document.documentElement.clientHeight
					}));
					expect(overflow, `seed ${seed}: landing overflows the desktop viewport`).toEqual({
						x: 0,
						y: 0
					});
				}

				const trigger = page.locator('[data-model-picker]');
				draws.push({
					heading: (await page.getByRole('heading', { level: 1 }).innerText()).trim(),
					chip: `${(await trigger.getAttribute('aria-label')) ?? ''} ${(await trigger.innerText()).replace(/\s+/g, ' ').trim()}`,
					hero: (await hero.getAttribute('src')) ?? ''
				});
			} finally {
				await context.close();
			}
		}

		expect(draws[0].heading).not.toBe('');
		expect(draws[1].heading, 'two seeds draw two different EVs').not.toBe(draws[0].heading);
		expect(draws[1].chip, 'the search console chip follows the draw').not.toBe(draws[0].chip);
		expect(draws[1].hero, 'the hero photo follows the draw').not.toBe(draws[0].hero);
		expect(consoleErrors).toEqual([]);
	});

	test('invalid or missing ZIPs are reported inline and never run a search', async ({ page }) => {
		const probe = probePage(page);
		await installOfflineRoutes(page);
		await page.goto('/');

		const zip = page.getByLabel('ZIP code');
		const search = page.getByRole('button', { name: 'Search', exact: true }).first();

		// Search/Update are aria-disabled while the form is invalid but stay operable by design: a submit
		// shows the inline message and focuses the field instead of searching.
		for (const invalid of ['', '902', 'abcde']) {
			await zip.fill(invalid);
			await search.click({ force: true });
			await expect(page.getByText(ZIP_MESSAGE), `"${invalid}" is rejected`).toBeVisible();
			expect(new URL(page.url()).pathname, `"${invalid}" stays on the landing`).toBe('/');
		}
		expect(probe.inventoryRequests).toEqual([]);

		await zip.fill('90210');
		await expect(page.getByText(ZIP_MESSAGE)).toHaveCount(0);
		await search.click();
		await expect(page).toHaveURL(/\/inventory\/hyundai\/ioniq-5\?zip=90210&radius=25/);
		expect(probe.inventoryRequests.length).toBe(1);

		// A direct link with no ZIP renders the landing form, neutral and idle.
		probe.inventoryRequests.length = 0;
		await page.goto('/inventory/hyundai/ioniq-5');
		await expect(page.locator('form[aria-label="Search EV inventory"]')).toBeVisible();
		await expect(page.getByText(ZIP_MESSAGE)).toHaveCount(0);
		expect(probe.inventoryRequests).toEqual([]);
		// Hydrating never duplicates server-injected <title> or <meta name="description"> tags.
		expect(await page.locator('head title').count()).toBe(1);
		expect(await page.locator('head meta[name="description"]').count()).toBe(1);

		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();
		await expect(page).toHaveURL(/\/inventory\/hyundai\/ioniq-5\?zip=90210&radius=25/);
		expect(probe.inventoryRequests.length).toBe(1);
		expect(await page.locator('head title').count()).toBe(1);
		expect(await page.locator('head meta[name="description"]').count()).toBe(1);

		// Edit search: an invalid ZIP shows the same inline message and runs nothing.
		probe.inventoryRequests.length = 0;
		await page.getByRole('button', { name: /^Edit search:/ }).click();
		const editDialog = page.getByRole('dialog', { name: 'Edit search' });
		await expect(editDialog).toBeVisible();
		const editZip = editDialog.getByLabel('ZIP code');
		for (const invalid of ['', '123']) {
			await editZip.fill(invalid);
			await editDialog.getByRole('button', { name: /^Update/ }).click({ force: true });
			await expect(editDialog.getByText(ZIP_MESSAGE), `"${invalid}" is rejected`).toBeVisible();
			await expect(editDialog).toBeVisible();
		}
		expect(probe.inventoryRequests).toEqual([]);
		expect(probe.consoleErrors).toEqual([]);
	});

	test('unknown, retired, over-limit, and malformed search URLs fall back cleanly', async ({
		page
	}) => {
		const probe = probePage(page);
		await installOfflineRoutes(page);

		// Unknown /inventory/* paths return a real HTTP 404 (never a 301-to-home soft 404).
		for (const path of UNKNOWN_INVENTORY_PATHS) {
			const res = await page.goto(path);
			expect(res?.status(), `${path} returns 404`).toBe(404);
			await expect(page.getByText(/wrong turn/i)).toBeVisible();
		}
		// Browsers log a console error for each intentional 404 document navigation; clear those
		// expected entries before checking the remaining SPA journeys for unexpected console errors.
		probe.consoleErrors.length = 0;

		// Retired models return 200 noindex and fall back to the landing without querying inventory.
		for (const path of RETIRED_INVENTORY_PATHS) {
			await page.goto(path);
			await expect(page.locator('form[aria-label="Search EV inventory"]')).toBeVisible();
			expect(new URL(page.url()).pathname, `${path} falls back to the landing`).toBe('/');
		}
		expect(probe.inventoryRequests).toEqual([]);

		// A sixth model is dropped rather than searched: MAX_MODELS = 5.
		await page.goto(`/search?models=${SIX_MODELS}&zip=90210&radius=25`);
		await expect(page.getByText('Showing the first 5')).toBeVisible();
		await expect(page.locator('section[aria-label="Selected models"] .card')).toHaveCount(5);
		// WebKit re-issues the in-cap requests on a cold load (10 for 5 models), so pin the distinct set of
		// searched models rather than the request count.
		const searched = [
			...new Set(
				probe.inventoryRequests.map((url) =>
					new URL(url).pathname.replace('/api/v1/inventory/', '')
				)
			)
		].sort();
		expect(searched).toEqual([
			'audi/q6-etron',
			'bmw/i5',
			'ford/mustang-mach-e',
			'hyundai/ioniq-5',
			'kia/ev6'
		]);

		// Bogus filter/view/sort values fall back to the defaults and still render vehicles.
		probe.inventoryRequests.length = 0;
		await page.goto(
			'/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=bogus&sort=bogus&minPrice=abc&maxPrice=-100'
		);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(0);
		await expect(page.getByRole('tab', { name: 'Compare' })).toHaveAttribute(
			'aria-selected',
			'true'
		);
		// Only the valid params reach the API, and the bogus ones never turn into a second model's search.
		const requested = new Set(
			probe.inventoryRequests.map((url) => `${new URL(url).pathname}${new URL(url).search}`)
		);
		expect([...requested]).toEqual(['/api/v1/inventory/hyundai/ioniq-5?zip=90210&radius=25']);
		expect(probe.pageErrors).toEqual([]);
		expect(probe.consoleErrors).toEqual([]);
	});

	test('model picker caps at five EVs and the hero filmstrip follows the selection', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		await page.goto('/');

		const trigger = page.locator('[data-model-picker]');
		await trigger.click();
		// Desktop popover, or the phone sheet's dialog.
		const picker = isDesktop(page)
			? page.locator('[data-popover-content]')
			: page.getByRole('dialog');
		await expect(picker).toBeVisible();

		const counter = picker.getByRole('group', { name: 'Selected vehicles' }).locator('span.num');
		await expect(counter).toHaveText('1/5');

		for (let selected = 1; selected < 5; selected++) {
			await picker.locator('button[aria-pressed="false"]').first().click();
			await expect(counter).toHaveText(`${selected + 1}/5`);
		}
		await expect(picker.getByText(MODELS_MAX_MESSAGE)).toBeVisible();

		// At the cap every unselected model is disabled, in every make's list.
		const pickerSearch = picker.getByPlaceholder(/Search \d+ EVs by make or model/);
		await pickerSearch.fill('Audi');
		const unselected = picker.locator('button[aria-pressed="false"]');
		expect(await unselected.count()).toBeGreaterThan(0);
		await expect(unselected.first()).toBeDisabled();
		await pickerSearch.fill('');

		await picker.getByRole('button', { name: /^Done/ }).click();
		await expect(picker).toBeHidden();
		// The hero filmstrip renders one slice per selected model.
		await expect(page.locator('section.stage [aria-label="Selected vehicles"] figure')).toHaveCount(
			5
		);

		// Removing a chip frees the cap again.
		await trigger.click();
		await expect(picker).toBeVisible();
		await picker.getByRole('button', { name: 'Remove Hyundai IONIQ 5', exact: true }).click();
		await expect(counter).toHaveText('4/5');
		await expect(picker.getByText(MODELS_MAX_MESSAGE)).toHaveCount(0);
		await expect(picker.locator('button[aria-pressed="false"]').first()).toBeEnabled();
	});

	test('the last pick can be removed, Done stays disabled at 0/5, and a new pick re-enables it', async ({
		page
	}) => {
		await installOfflineRoutes(page);
		await page.goto('/');

		const trigger = page.locator('[data-model-picker]');
		await trigger.click();
		const picker = isDesktop(page)
			? page.locator('[data-popover-content]')
			: page.getByRole('dialog');
		await expect(picker).toBeVisible();
		const counter = picker.getByRole('group', { name: 'Selected vehicles' }).locator('span.num');
		const done = picker.getByRole('button', { name: /^Done/ });
		await expect(counter).toHaveText('1/5');
		await expect(done).toBeEnabled();

		// The pre-selected vehicle's remove button is operable from the first open.
		const remove = picker.getByRole('button', { name: /^Remove / });
		const showcase = page.locator('.stage .slice img');
		const showcaseSrc = await showcase.getAttribute('src');
		expect(showcaseSrc).toBeTruthy();
		await expect(remove).toBeEnabled();
		await remove.click();
		await expect(counter).toHaveText('0/5');
		await expect(picker.getByText('Select at least 1 vehicle')).toBeVisible();
		// The stage keeps the previous photo instead of falling to a black background.
		await expect(showcase).toHaveCount(1);
		await expect(showcase).toBeVisible();
		await expect(showcase).toHaveAttribute('src', showcaseSrc!);
		await expect(done).toBeDisabled();
		// A forced click on the disabled button must not close the picker.
		await done.click({ force: true });
		await expect(picker).toBeVisible();

		// Picking a replacement re-enables Done and commits the new selection.
		await picker.locator('button[aria-pressed="false"]').first().click();
		await expect(counter).toHaveText('1/5');
		await expect(done).toBeEnabled();
		const pickedName = ((await remove.getAttribute('aria-label')) ?? '').replace(/^Remove /, '');
		expect(pickedName).not.toBe('');
		// The stage switches to the newly picked vehicle's photo.
		await expect(showcase).toHaveCount(1);
		await expect(showcase).toHaveAttribute('alt', pickedName);
		await done.click();
		await expect(picker).toBeHidden();
		await expect(trigger).toContainText('1 of 5');
		if (isDesktop(page)) {
			await expect(trigger).toHaveAttribute('aria-label', new RegExp(`Vehicles: ${pickedName}\\.`));
		} else {
			await expect(trigger).not.toContainText('Select EVs');
		}
	});

	test('long vehicle names truncate inside the phone search console without overflowing it', async ({
		page
	}) => {
		test.skip(isDesktop(page), 'the single-column console layout is a phone layout');
		await installOfflineRoutes(page);
		await page.goto('/');

		const trigger = page.locator('[data-model-picker]');
		await trigger.click();
		const sheet = page.getByRole('dialog');
		await expect(sheet).toBeVisible();
		await sheet.getByRole('button', { name: /^Remove / }).click();
		for (const name of ['A6 Sportback e-tron', 'S6 Sportback e-tron']) {
			await sheet
				.locator('button[aria-pressed="false"]', { hasText: `Audi ${name}` })
				.first()
				.click();
		}
		await expect(
			sheet.getByRole('group', { name: 'Selected vehicles' }).locator('span.num')
		).toHaveText('2/5');
		await sheet.getByRole('button', { name: /^Done/ }).click();
		await expect(sheet).toBeHidden();
		await expect(trigger).toContainText('A6 Sportback e-tron, S6 Sportback e-tron');

		const geometry = await page.evaluate(() => {
			const form = document.querySelector('form.console')!.getBoundingClientRect();
			const button = document.querySelector('[data-model-picker]')!.getBoundingClientRect();
			const root = document.documentElement;
			return {
				scrollOverflow: root.scrollWidth - root.clientWidth,
				formLeft: form.left,
				formRight: form.right,
				buttonRight: button.right,
				innerWidth: window.innerWidth
			};
		});
		expect(geometry.scrollOverflow).toBeLessThanOrEqual(0);
		expect(geometry.formLeft).toBeGreaterThanOrEqual(0);
		expect(geometry.formRight).toBeLessThanOrEqual(geometry.innerWidth);
		expect(geometry.buttonRight, 'the Vehicles field stays inside the console').toBeLessThanOrEqual(
			geometry.formRight
		);
	});

	test('on phones the search console is pinned to the footer and the photo reaches it', async ({
		page
	}) => {
		test.skip(isDesktop(page), 'the pinned stage is a phone layout');
		await installOfflineRoutes(page);
		await page.goto('/');
		await expect(page.locator('.slice img').first()).toBeVisible();

		const g = await page.evaluate(() => {
			const rect = (s: string) => document.querySelector(s)!.getBoundingClientRect();
			const root = document.documentElement;
			return {
				consoleTop: rect('form.console').top,
				consoleBottom: rect('form.console').bottom,
				mediaBottom: rect('.stage .media').bottom,
				footerTop: rect('footer').top,
				overflowX: root.scrollWidth - root.clientWidth,
				overflowY: root.scrollHeight - root.clientHeight
			};
		});
		expect(
			g.footerTop - g.consoleBottom,
			'no dead band between console and footer'
		).toBeLessThanOrEqual(16);
		expect(g.mediaBottom, 'photo meets the console top').toBeGreaterThanOrEqual(g.consoleTop - 1);
		expect(g.overflowX).toBeLessThanOrEqual(0);
		expect(g.overflowY).toBeLessThanOrEqual(0);
	});

	test('theme toggle persists across reloads and follows the system preference', async ({
		page,
		browser
	}) => {
		const baseURL = test.info().project.use.baseURL;
		await installOfflineRoutes(page);
		await page.goto('/');
		const appliedTheme = (target: Page): Promise<string | undefined> =>
			target.evaluate(() => document.documentElement.dataset.theme);

		expect(await appliedTheme(page)).toBe('light');
		await page.getByRole('button', { name: 'Switch to dark theme' }).click();
		expect(await appliedTheme(page)).toBe('dark');
		await expect(page.getByRole('button', { name: 'Switch to light theme' })).toBeVisible();
		await page.reload();
		expect(await appliedTheme(page), 'an explicit theme survives a reload').toBe('dark');

		// No stored choice: the first paint follows prefers-color-scheme.
		const darkContext = await browser.newContext({ baseURL, colorScheme: 'dark' });
		try {
			const darkPage = await darkContext.newPage();
			await installOfflineRoutes(darkPage);
			await darkPage.goto('/');
			expect(await appliedTheme(darkPage), 'dark system preference paints dark').toBe('dark');
			expect(await darkPage.evaluate(() => localStorage.getItem('evf.theme'))).toBeNull();
		} finally {
			await darkContext.close();
		}
	});

	test('cross-shops three makes, toggles build grouping, and groups Audi option categories', async ({
		page
	}) => {
		const probe = probePage(page);
		await installOfflineRoutes(page);
		await page.goto(`/search?models=${THREE_MAKES}&zip=90210&radius=25`);
		expect(probe.inventoryRequests.length).toBe(3);

		const strip = page.locator('section[aria-label="Selected models"]');
		for (const make of ['Audi', 'Ford', 'Hyundai']) {
			await expect(strip, `${make} is cross-shopped`).toContainText(make);
		}
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		for (const make of ['Audi', 'Ford', 'Hyundai']) {
			expect(await rows.filter({ hasText: make }).count(), `${make} rows render`).toBeGreaterThan(
				0
			);
		}

		await page.getByRole('tab', { name: 'Builds' }).click();
		const builds = page.getByRole('list', { name: 'Builds' });
		await expect(builds).toBeVisible();
		for (const make of ['Audi', 'Ford', 'Hyundai']) {
			await expect(builds, `${make} build cards render`).toContainText(make);
		}
		await expect(page.getByText(/matching vehicles/).first()).toBeVisible();
		await expect(page.getByText(/matching VIN/)).toHaveCount(0);

		// Grouping OFF: every VIN gets its own card with a Dealer · Distance · Price-delta ribbon, and the
		// choice survives a reload.
		const groupSwitch = page.getByRole('switch', { name: 'Group identical builds' });
		await expect(groupSwitch).toHaveAttribute('aria-checked', 'true');
		await groupSwitch.click();
		await expect(groupSwitch).toHaveAttribute('aria-checked', 'false');
		await expect(page.getByText(/Every VIN · \d+ vehicles?/).first()).toBeVisible();
		await expect(
			page.getByRole('list', { name: 'Vehicles' }).locator('li .ribbon').first()
		).toBeVisible();

		await page.reload();
		await expect(page.getByRole('switch', { name: 'Group identical builds' })).toHaveAttribute(
			'aria-checked',
			'false'
		);
		const ungrouped = page.getByRole('list', { name: 'Vehicles' });
		await expect(ungrouped.locator('li .ribbon').first()).toBeVisible();

		// Non-Hyundai paint: Ford and Audi swatches carry a real color, never the hatched "none" chip.
		for (const make of ['Audi', 'Ford']) {
			const card = ungrouped
				.locator('li.card', { has: page.getByText(make, { exact: true }) })
				.first();
			await expect(card).toBeVisible();
			await expect(card.locator('.chip').first()).not.toHaveClass(/\bnone\b/);
		}

		// Audi Window Sticker: Options & packages groups one option per line under category subheadings.
		await page.getByRole('button', { name: 'Show only Audi Q6 e-tron' }).click();
		await ungrouped.locator('li.card button').first().click();
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const options = dialog.locator('section[aria-label="Options & packages"]');
		await expect(options.locator('h3.sec-h')).toHaveText('Options & packages');
		expect(await options.locator('h4.sub-h').count()).toBeGreaterThan(0);
		await expect(options.locator('h4.sub-h', { hasText: 'Safety and Security' })).toHaveCount(1);
		expect(await options.locator('ul.opt-list li').count()).toBeGreaterThan(0);
		expect(probe.consoleErrors).toEqual([]);
	});

	test('Escape closes the Window Sticker, Edit search, and the model picker on desktop', async ({
		page
	}) => {
		test.skip(!isDesktop(page), 'Keyboard Escape affordances are desktop-only (>= 768px)');
		await installOfflineRoutes(page);

		await page.goto('/inventory/hyundai/ioniq-5?zip=90210&radius=25&view=table');
		await openFirstVehicle(page);
		const sticker = page.getByRole('dialog');
		await expect(sticker).toBeVisible();
		await page.keyboard.press('Escape');
		await expect(sticker).toBeHidden();

		await page.getByRole('button', { name: /^Edit search:/ }).click();
		const editDialog = page.getByRole('dialog', { name: 'Edit search' });
		await expect(editDialog).toBeVisible();
		await page.keyboard.press('Escape');
		await expect(editDialog).toBeHidden();

		await page.goto('/');
		await page.locator('[data-model-picker]').click();
		const popover = page.locator('[data-popover-content]');
		await expect(popover).toBeVisible();
		await page.keyboard.press('Escape');
		await expect(popover).toBeHidden();
	});

	test('prerendered /models directory renders visible EV links and body-style filters', async ({
		page
	}) => {
		const probe = probePage(page);
		await installOfflineRoutes(page);

		await page.goto('/models');
		await expect(
			page.getByRole('heading', { level: 1, name: 'Supported electric vehicles' })
		).toBeVisible();
		await expect(page).toHaveTitle('Supported Electric Vehicles | The EV Finder');
		expect(await page.locator('head title').count()).toBe(1);
		expect(await page.locator('head meta[name="description"]').count()).toBe(1);

		const modelLinks = page.locator(
			'nav[aria-label="Electric vehicles by manufacturer"] a[href^="/inventory/"]'
		);
		const totalCount = await modelLinks.count();
		expect(totalCount).toBeGreaterThanOrEqual(60);

		// Body-style filter narrows the list; clicking All restores every model link.
		await page
			.getByRole('group', { name: 'Filter by body style' })
			.getByRole('button', { name: /^Pickup\b/ })
			.click();
		expect(await modelLinks.count()).toBeLessThan(totalCount);
		await page
			.getByRole('group', { name: 'Filter by body style' })
			.getByRole('button', { name: /^All\b/ })
			.click();
		expect(await modelLinks.count()).toBe(totalCount);

		// Zero horizontal overflow at current viewport width.
		const overflowX = await page.evaluate(
			() => document.documentElement.scrollWidth - document.documentElement.clientWidth
		);
		expect(overflowX).toBeLessThanOrEqual(0);
		expect(probe.pageErrors).toEqual([]);
		expect(probe.consoleErrors).toEqual([]);
	});
});

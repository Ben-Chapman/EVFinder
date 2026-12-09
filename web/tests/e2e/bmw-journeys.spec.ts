import { expect, test } from '@playwright/test';
import {
	assertNoFocusZoomAndMinFontSize,
	assertZeroHorizontalOverflow,
	chooseModelOnLanding,
	installOfflineRoutes,
	isWideLayout,
	openFirstVehicle,
	resultRows
} from './helpers.ts';

/**
 * BMW E2E journeys (MFR-BMW) on the offline fixture server: landing picker → search → Builds / Map /
 * Compare → Window Sticker → outbound dealer link, the CAT-005 "Coming soon" card for the models
 * still waiting on photography, the empty state, and NFR-005 phone-width overflow (TST-005, TST-006).
 */

const BMW_IMAGE_HOST = 'prod.cosy.bmw.cloud';
const ALLOWED_EXTERNAL_HOSTS = ['plausible.io', 'cartocdn.com', BMW_IMAGE_HOST];
const PHONE_WIDTHS = [320, 390] as const;

test.describe('BMW core E2E journeys', () => {
	test('landing picker -> BMW i5 search -> Builds, Map, Compare -> Window Sticker -> dealer listing', async ({
		page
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
		const externalUrls: string[] = [];
		page.on('request', (req) => {
			const url = req.url();
			if (url.includes('/api/v1/inventory/')) inventoryRequests.push(url);
			if (/^https?:\/\/(?!127\.0\.0\.1|localhost)/i.test(url)) externalUrls.push(url);
		});

		// Landing picker: swap the preselected default model for BMW i5 (SRCH-001).
		await page.goto('/');
		await chooseModelOnLanding(page, 'BMW i5', /^BMW i5/);
		await page.getByLabel('ZIP code').fill('90210');
		await page.getByRole('button', { name: 'Search', exact: true }).first().click();

		await expect(page).toHaveURL(/\/inventory\/bmw\/i5\?zip=90210&radius=25/);
		await expect(page).toHaveTitle(/BMW i5.*Inventory \| The EV Finder/);
		const rows = await resultRows(page);
		await expect(rows.first()).toBeVisible();
		expect(await rows.count()).toBeGreaterThan(0);
		expect(inventoryRequests.length).toBe(1);

		// Builds: BMW studio renders are hotlinked from the adapter's declared image host (NFR-003).
		await page.getByRole('tab', { name: 'Builds' }).click();
		await expect(page).toHaveURL(/view=builds/);
		const cardImg = page.locator('.media.card img.render').first();
		await expect(cardImg).toBeVisible();
		await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${BMW_IMAGE_HOST}/`));

		// Map: BMW reports dealer coordinates, so pins carry EXACT precision without a registry (UPS-011).
		await page.getByRole('tab', { name: 'Map' }).click();
		await expect(page).toHaveURL(/view=map/);
		await expect(page.getByRole('region', { name: 'Dealer map' })).toBeVisible();
		if (await page.locator('.maplibregl-canvas').isVisible()) {
			await expect(page.locator('[data-origin-zip="90210"]')).toContainText('90210');
			const dealerPins = page.locator('button.evf-pin');
			await expect(dealerPins.first()).toBeVisible();
			expect(
				await dealerPins.evaluateAll((pins) =>
					pins.every((pin) => pin.getAttribute('data-precision') === 'EXACT')
				)
			).toBe(true);
		}
		for (const extUrl of externalUrls) {
			expect(extUrl, `External request leaked ZIP 90210: ${extUrl}`).not.toContain('90210');
		}
		expect(
			await page.evaluate(
				() => (window as unknown as { __cspViolations?: string[] }).__cspViolations ?? []
			)
		).toEqual([]);
		expect(consoleErrors).toEqual([]);

		// Compare: sorting and filtering never refetch (URL-004).
		await page.getByRole('tab', { name: 'Compare' }).click();
		await expect(page).toHaveURL(/view=table/);
		if (await isWideLayout(page)) {
			await page.getByRole('table').getByRole('button', { name: 'Price' }).click();
		} else {
			await page.getByLabel('Sort by').selectOption('price:1');
		}
		await expect(page).toHaveURL(/sort=price/);
		expect(inventoryRequests.length).toBe(1);

		// Window Sticker: VIN, MSRP and the outbound dealer listing (DET-004).
		await openFirstVehicle(page);
		const dialog = page.getByRole('dialog');
		await expect(dialog).toBeVisible();
		const firstVin = new URL(page.url()).searchParams.get('vin') ?? '';
		expect(firstVin).toMatch(/^[A-HJ-NPR-Z0-9]{17}$/);
		await expect(dialog).toContainText(firstVin);
		await expect(dialog).toContainText('MSRP');
		const dealerListing = dialog.getByRole('link', { name: /Dealer listing/ });
		await expect(dealerListing).toHaveAttribute('href', /^https:\/\/[^/]+\/inventory\//);
		await expect(dealerListing).toHaveAttribute('rel', 'noopener noreferrer');
		await expect(dialog.locator('.media.hero img.render').first()).toHaveAttribute(
			'src',
			new RegExp(`^https://${BMW_IMAGE_HOST}/`)
		);

		// NFR-004: only analytics, basemap tiles and the BMW media host were contacted.
		for (const host of externalHosts) {
			expect(
				ALLOWED_EXTERNAL_HOSTS.some((allowed) => host === allowed || host.endsWith(`.${allowed}`)),
				`BMW journey: unexpected third-party host ${host}`
			).toBe(true);
		}
	});

	test('catalog-disabled "Coming soon" models show the CAT-005 card with zero upstream search', async ({
		page
	}) => {
		await installOfflineRoutes(page);

		const inventoryRequests: string[] = [];
		page.on('request', (req) => {
			if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
		});

		for (const [slug, name] of [
			['i3', 'i3'],
			['ix3', 'iX3']
		] as const) {
			await page.goto(`/inventory/bmw/${slug}?zip=90210&radius=25`);
			const card = page.getByRole('status').filter({ hasText: 'Coming soon' });
			await expect(card).toBeVisible();
			await expect(card).toContainText(`${name} inventory is coming soon.`);
			await expect(page.getByRole('table')).toHaveCount(0);
		}
		// CAT-005: a catalog-disabled model costs zero inventory fetches.
		expect(inventoryRequests).toEqual([]);
	});

	test('no-inventory ZIP shows the empty state and widens the radius action', async ({ page }) => {
		await installOfflineRoutes(page);

		await page.goto('/inventory/bmw/i5?zip=99701&radius=25');
		await expect(page.getByRole('heading', { name: /No Inventory Available/i })).toBeVisible();
		const radiusGroup = page.getByRole('group', { name: 'Search radius in miles' });
		await expect(radiusGroup.getByRole('button', { name: '25', exact: true })).toBeDisabled();
		await expect(radiusGroup.getByRole('button', { name: '50', exact: true })).toBeEnabled();
	});

	test('NFR-005: BMW results and Window Sticker never overflow phone widths', async ({ page }) => {
		test.slow(); // two widths x three pages; Firefox and software-rendered WebKit need the headroom
		await installOfflineRoutes(page);

		for (const width of PHONE_WIDTHS) {
			await page.setViewportSize({ width, height: 844 });
			await page.goto('/inventory/bmw/i5?zip=90210&radius=25&view=table');
			await expect((await resultRows(page)).first()).toBeVisible();
			await assertZeroHorizontalOverflow(page, `${width}px: bmw i5 compare`);

			await openFirstVehicle(page);
			const dialog = page.getByRole('dialog');
			await expect(dialog).toBeVisible();
			await expect(dialog).toContainText('MSRP');
			await assertZeroHorizontalOverflow(page, `${width}px: bmw window sticker`);
			await assertNoFocusZoomAndMinFontSize(page, `${width}px: bmw window sticker`);
		}
	});
});

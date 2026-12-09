import { expect, test, type Page } from '@playwright/test';
import { installOfflineRoutes } from './helpers.ts';

interface GmMake {
	make: string;
	slug: string;
	model: string;
	modelSlug: string;
	/** Hotlinked configurator render host for the brand ([UPS-010], image_policy hotlink_only). */
	imageHost: string;
	/** Catalog text of a model held at "Coming soon" (no showcase yet); it must not be offered. */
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

async function resultRows(page: Page) {
	const wide = await page.evaluate(() => window.innerWidth >= 1024);
	return wide ? page.locator('tbody tr') : page.getByRole('list', { name: 'Vehicles' }).locator('li');
}

for (const gm of GM_MAKES) {
	test.describe(`${gm.make} journey (GM AEC, offline cassettes)`, () => {
		test('picker -> search -> Builds · Map · Compare -> Window Sticker -> outbound links', async ({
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
			page.on('request', (req) => {
				if (req.url().includes('/api/v1/inventory/')) inventoryRequests.push(req.url());
			});

			// Landing picker: pick the GM model, then drop every other preselected vehicle.
			await page.goto('/');
			const pickerSearch = page.getByRole('searchbox', { name: 'Search the EV catalog' });
			await page.locator('[data-model-picker]').click();
			await pickerSearch.fill(gm.model);
			await page
				.getByRole('button', { pressed: false, name: new RegExp(`${gm.make} ${gm.model}`) })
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
			let rows = resultRows(page);
			await expect((await rows).first()).toBeVisible();
			expect(await (await rows).count()).toBeGreaterThan(0);
			expect(inventoryRequests).toHaveLength(1);

			// Builds view renders the brand's hotlinked configurator image.
			await page.getByRole('tab', { name: 'Builds' }).click();
			await expect(page).toHaveURL(/view=builds/);
			const cardImg = page.locator('.media.card img.render').first();
			await expect(cardImg).toHaveAttribute('src', new RegExp(`^https://${gm.imageHost.replace(/\./g, '\\.')}/`));

			// Map view: origin marker and ZIP-precision dealer pins (UPS-011).
			await page.getByRole('tab', { name: 'Map' }).click();
			await expect(page).toHaveURL(/view=map/);
			await expect(page.locator('[data-origin-zip="90210"]')).toBeVisible();
			const pins = page.locator('button.evf-pin');
			await expect(pins.first()).toBeVisible();
			await expect(pins.first()).toHaveAttribute('data-precision', GM_PRECISION);

			await page.getByRole('tab', { name: 'Compare' }).click();
			await expect(page).toHaveURL(/view=table/);
			rows = resultRows(page);
			await expect((await rows).first()).toBeVisible();
			expect(inventoryRequests).toHaveLength(1);

			// Window Sticker: GM AEC detail (EPA range, dealer) plus outbound links that leave the app safely.
			await (await rows).first().click();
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

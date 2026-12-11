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

import { defineConfig } from '@playwright/test';

/**
 * Release-tag BrowserStack Playwright config targeting real iOS Safari and Android Chrome (TST-005, OPS-002).
 * Invoked via `npx browserstack-node-sdk playwright test -c playwright.browserstack.config.ts`
 * with BROWSERSTACK_USERNAME and BROWSERSTACK_ACCESS_KEY provided in the environment.
 */
const TARGET_URL = process.env.EVF_E2E_BASE_URL ?? 'http://127.0.0.1:18765';

export default defineConfig({
	testDir: './tests/e2e',
	// Exclude screenshot/viewport specs and synthetic page.route-mocked UI contract tests (wave1-terms-ui)
	// so BrowserStack runs only the real-device end-to-end journeys.
	testIgnore: /(visual|mobile-iphone(?:-landscape)?|mobile-desktop-engines|ipad-picker|ipad-portrait-table|compare-table|map-layout|wave1-terms-ui)\.spec\.ts/,
	fullyParallel: false,
	forbidOnly: true,
	retries: 1,
	workers: 2,
	timeout: 60_000,
	expect: { timeout: 15_000 },
	reporter: [['list']],
	use: {
		baseURL: TARGET_URL,
		trace: 'retain-on-failure',
		screenshot: 'only-on-failure',
		locale: 'en-US'
	},
	webServer: process.env.EVF_E2E_BASE_URL
		? undefined
		: {
				command: 'cd ../api && uv run python tests/e2e_fixture_server.py --host 127.0.0.1 --port 18765',
				url: 'http://127.0.0.1:18765/api/liveness',
				reuseExistingServer: false,
				timeout: 30_000
			}
});

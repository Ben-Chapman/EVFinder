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

import { defineConfig, devices } from '@playwright/test';

const E2E_PORT = Number(process.env.EVF_E2E_PORT ?? '18765');
const BASE_URL = process.env.EVF_E2E_BASE_URL ?? `http://127.0.0.1:${E2E_PORT}`;
const WEBKIT_LAUNCH_OPTIONS = process.env.EVF_WEBKIT_EXECUTABLE
	? { executablePath: process.env.EVF_WEBKIT_EXECUTABLE }
	: undefined;

export default defineConfig({
	testDir: './tests/e2e',
	snapshotPathTemplate: '{testDir}/__screenshots__/{projectName}/{arg}{ext}',
	fullyParallel: true,
	forbidOnly: !!process.env.CI,
	retries: process.env.CI ? 1 : 0,
	workers: process.env.CI ? 2 : 3,
	timeout: 45_000,
	expect: {
		timeout: 10_000,
		toHaveScreenshot: {
			animations: 'disabled',
			caret: 'hide',
			maxDiffPixelRatio: 0.02
		}
	},
	reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
	use: {
		baseURL: BASE_URL,
		trace: 'retain-on-failure',
		screenshot: 'only-on-failure',
		reducedMotion: 'reduce',
		timezoneId: 'America/Los_Angeles',
		locale: 'en-US'
	},
	webServer: process.env.EVF_E2E_BASE_URL
		? undefined
		: {
				command: `cd ../api && uv run python tests/e2e_fixture_server.py --host 127.0.0.1 --port ${E2E_PORT}`,
				url: `${BASE_URL}/api/liveness`,
				reuseExistingServer: !process.env.CI,
				timeout: 30_000
			},
	projects: [
		{
			name: 'chromium',
			testIgnore: /(mobile-iphone(?:-landscape)?|ipad-picker|ipad-portrait-table)\.spec\.ts/,
			use: {
				...devices['Desktop Chrome'],
				viewport: { width: 1280, height: 800 }
			}
		},
		{
			name: 'firefox',
			testIgnore:
				/(mobile-iphone(?:-landscape)?|ipad-picker|ipad-portrait-table|visual|percy)\.spec\.ts/,
			use: {
				...devices['Desktop Firefox'],
				viewport: { width: 1280, height: 800 }
			}
		},
		{
			name: 'webkit',
			testIgnore: /(mobile-iphone(?:-landscape)?|ipad-portrait-table|visual|percy)\.spec\.ts/,
			use: {
				...devices['Desktop Safari'],
				viewport: { width: 1280, height: 800 },
				...(WEBKIT_LAUNCH_OPTIONS ? { launchOptions: WEBKIT_LAUNCH_OPTIONS } : {})
			}
		},
		{
			name: 'webkit-iphone',
			testIgnore:
				/(mobile-iphone-landscape|mobile-desktop-engines|ipad-picker|ipad-portrait-table|compare-table|percy)\.spec\.ts/,
			use: {
				...devices['iPhone 14'],
				browserName: 'webkit',
				viewport: { width: 390, height: 844 },
				...(WEBKIT_LAUNCH_OPTIONS ? { launchOptions: WEBKIT_LAUNCH_OPTIONS } : {})
			}
		},
		{
			name: 'webkit-iphone-landscape',
			testMatch: /mobile-iphone-landscape\.spec\.ts/,
			use: {
				...devices['iPhone 14'],
				browserName: 'webkit',
				viewport: { width: 844, height: 390 },
				...(WEBKIT_LAUNCH_OPTIONS ? { launchOptions: WEBKIT_LAUNCH_OPTIONS } : {})
			}
		},
		{
			name: 'webkit-ipad-portrait',
			testMatch: /ipad-portrait-table\.spec\.ts/,
			use: {
				...devices['iPad (gen 7)'],
				browserName: 'webkit',
				hasTouch: true,
				viewport: { width: 820, height: 1180 },
				...(WEBKIT_LAUNCH_OPTIONS ? { launchOptions: WEBKIT_LAUNCH_OPTIONS } : {})
			}
		}
	]
});

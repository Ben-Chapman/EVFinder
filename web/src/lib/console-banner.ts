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

// Devtools greeting: the EVFinder "E" plus the running release version.
import { version as packageVersion } from '../../package.json';

const REPO_URL = 'https://github.com/Ben-Chapman/EVFinder';

/** Release builds set VITE_APP_VERSION (the git tag); local dev falls back to package.json. */
export const appVersion: string = import.meta.env.VITE_APP_VERSION || packageVersion;

export function consoleBanner(version: string = appVersion): string {
	return `
The EVFinder release version ${version}

███████      Hey There!
██           Found a bug? -> ${REPO_URL}/issues/new?template=bug_report.md
█████
██           Are you good with the Internet, software development and whatnot?
███████      Come help out -> ${REPO_URL}

`;
}

export function printConsoleBanner(): void {
	console.log(consoleBanner());
}

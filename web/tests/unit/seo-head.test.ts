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

import { afterEach, describe, expect, it } from 'vitest';
import { setMetaDescription, setPageTitle } from '#lib/seo/head.ts';

describe('setMetaDescription', () => {
	afterEach(() => {
		document.head.innerHTML = '';
	});

	it('updates the existing server-injected meta description in place without duplicating it', () => {
		const initial = document.createElement('meta');
		initial.name = 'description';
		initial.content = 'Initial server description';
		document.head.appendChild(initial);

		setMetaDescription('Updated model description');

		const metas = document.head.querySelectorAll<HTMLMetaElement>('meta[name="description"]');
		expect(metas).toHaveLength(1);
		expect(metas[0]).toBe(initial);
		expect(metas[0].content).toBe('Updated model description');
	});

	it('removes any duplicate meta description elements and keeps a single tag', () => {
		for (const text of ['First', 'Second', 'Third']) {
			const meta = document.createElement('meta');
			meta.name = 'description';
			meta.content = text;
			document.head.appendChild(meta);
		}

		setMetaDescription('Canonical description');

		const metas = document.head.querySelectorAll<HTMLMetaElement>('meta[name="description"]');
		expect(metas).toHaveLength(1);
		expect(metas[0].content).toBe('Canonical description');
	});

	it('creates a single meta description when none exists', () => {
		setMetaDescription('Fresh description');

		const metas = document.head.querySelectorAll<HTMLMetaElement>('meta[name="description"]');
		expect(metas).toHaveLength(1);
		expect(metas[0].content).toBe('Fresh description');
	});
});

describe('setPageTitle', () => {
	it('sets document.title in place without duplicating <title>', () => {
		document.head.innerHTML = '<title>Server title</title>';
		setPageTitle('Supported Electric Vehicles | The EV Finder');
		expect(document.title).toBe('Supported Electric Vehicles | The EV Finder');
		expect(document.head.querySelectorAll('title')).toHaveLength(1);
		document.head.innerHTML = '';
	});
});

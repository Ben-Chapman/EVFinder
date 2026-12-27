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

// One-off dealer geocoding for the test fixtures via OSM Nominatim (1 req/s policy).
//   node scripts/geocode-dealers.mjs
// Rooftop queries use the street address; ZIP_CENTROID queries use the postal code only
// (Ford search rows carry no street address, so the map must show approximate geo).
import { writeFile, readFile } from 'node:fs/promises';

const UA = 'EVFinderPrototype/0.1 (design prototype; github.com/evfinder)';
const OUT = new URL('./raw/dealer-geo.json', import.meta.url);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** [key, query, precision, fallback address?] The fallback locates a unique ZIP (one delivery address,
 *  so OSM has no postcode area for it) by geocoding the address it serves. */
const DEALERS = [
	['hyundai:CA393', '5746 Van Nuys Blvd, Van Nuys, CA 91401', 'ROOFTOP'],
	['hyundai:CA01S', '801 Santa Monica Blvd, Santa Monica, CA 90401', 'ROOFTOP'],
	['hyundai:CA01O', '800 W Martin Luther King Jr Blvd, Los Angeles, CA 90037', 'ROOFTOP'],
	['hyundai:CA02K', '411 S Brand Blvd, Glendale, CA 91204', 'ROOFTOP'],
	['hyundai:CA400', '10919 Sepulveda Blvd, Mission Hills, CA 91345', 'ROOFTOP'],
	['hyundai:CA335', '20433 Hawthorne Blvd, Torrance, CA 90503', 'ROOFTOP'],
	['hyundai:CA296', '7550 Firestone Blvd, Downey, CA 90241', 'ROOFTOP'],
	['hyundai:CA01P', '2205 E 223rd St, Carson, CA 90810', 'ROOFTOP'],
	['hyundai:CA01M', '3462 Peck Rd, El Monte, CA 91731', 'ROOFTOP'],
	['hyundai:CA323', '10901 183rd St, Cerritos, CA 90703', 'ROOFTOP'],
	['hyundai:CA01R', '24135 Creekside Rd, Valencia, CA 91355', 'ROOFTOP'],
	['bmw:beverly-hills', '5070 Wilshire Blvd, Los Angeles, CA 90036', 'ROOFTOP'],
	['bmw:century-west', '4245 Lankershim Blvd, North Hollywood, CA 91602', 'ROOFTOP'],
	['bmw:pacific', '800 S Brand Blvd, Glendale, CA 91204', 'ROOFTOP'],
	['bmw:santa-monica', '1802 Santa Monica Blvd, Santa Monica, CA 90404', 'ROOFTOP'],
	['bmw:south-bay', '18800 Hawthorne Blvd, Torrance, CA 90504', 'ROOFTOP'],
	['chevrolet:felix', '3330 S Figueroa St, Los Angeles, CA 90007', 'ROOFTOP'],
	['chevrolet:community', '921 S San Fernando Blvd, Burbank, CA 91502', 'ROOFTOP'],
	['chevrolet:martin', '23505 Hawthorne Blvd, Torrance, CA 90505', 'ROOFTOP'],
	['chevrolet:rydell', '18600 Devonshire St, Northridge, CA 91324', 'ROOFTOP'],
	['ford:90404', '90404', 'ZIP_CENTROID'],
	['ford:91601', '91601', 'ZIP_CENTROID'],
	['ford:90045', '90045', 'ZIP_CENTROID'],
	['ford:91343', '91343', 'ZIP_CENTROID'],
	['ford:91801', '91801', 'ZIP_CENTROID'],
	['search:90210', '90210', 'ZIP_CENTROID'],
	// IRS unique ZIP: Holtsville, NY. Delivers only to the IRS Brookhaven campus.
	['search:00501', '00501', 'ZIP_CENTROID', '1040 Waverly Ave, Holtsville, NY 11742']
];

let existing = {};
try {
	existing = JSON.parse(await readFile(OUT, 'utf8'));
} catch {}

async function geocode(params) {
	const res = await fetch(`https://nominatim.openstreetmap.org/search?${params}`, {
		headers: { 'User-Agent': UA, 'Accept-Language': 'en' }
	});
	const json = res.ok ? await res.json() : [];
	await sleep(1100);
	return json[0];
}

const out = { ...existing };
for (const [key, q, precision, fallback] of DEALERS) {
	if (out[key]) continue;
	let hit = await geocode(
		precision === 'ZIP_CENTROID'
			? new URLSearchParams({ postalcode: q, country: 'us', format: 'jsonv2', limit: '1' })
			: new URLSearchParams({ q, countrycodes: 'us', format: 'jsonv2', limit: '1' })
	);
	if (!hit && fallback)
		hit = await geocode(
			new URLSearchParams({ q: fallback, countrycodes: 'us', format: 'jsonv2', limit: '1' })
		);
	out[key] = hit
		? {
				lat: +(+hit.lat).toFixed(5),
				lng: +(+hit.lon).toFixed(5),
				precision,
				query: q,
				label: hit.display_name
			}
		: null;
	console.log(key, hit ? `${hit.lat},${hit.lon}` : 'MISS');
}
await writeFile(OUT, JSON.stringify(out, null, '\t'));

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

// Builds static canonical inventory fixtures (inventory + detail media/specs fields).
//   node scripts/build-fixtures.mjs
// Inputs: scripts/raw/*.json (live captures + geocodes). Output: static/data/90210-25/*.json, one VIN detail
// file per vehicle under static/data/90210-25/vin/{make}/, and static/data/00501-10/*.json: the same models
// answering a search that has no stock in range.
// Real records: Hyundai IONIQ 5 (BSI) and Kia EV6 (kia.com) captured live at 90210 / 25 mi.
// Synthetic records (flagged `synthetic: true`): MY2025 IONIQ 5 clearance units, Ford Mustang Mach-E,
// BMW iX and Chevrolet Equinox EV, generated at real LA-area dealers with valid-format VINs.
import { readFile, writeFile, mkdir, rm } from 'node:fs/promises';
import { candidateMakes } from '../src/lib/vin/wmi.ts';

const RAW = new URL('./raw/', import.meta.url);
const OUT = new URL('../tests/fixtures/data/90210-25/', import.meta.url);
const readJson = async (name) => JSON.parse(await readFile(new URL(name, RAW), 'utf8'));

const hyRaw = await readJson('hyundai-ioniq-5-90210-25.json');
const kiaRaw = await readJson('kia-ev6-90210-25.json');
const geo = await readJson('dealer-geo.json');
const CENTER = geo['search:90210'];

// ---------- helpers ----------
function mulberry32(seed) {
	return function () {
		let t = (seed += 0x6d2b79f5);
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}
const pick = (rng, arr) => arr[Math.floor(rng() * arr.length)];
const round1 = (n) => Math.round(n * 10) / 10;
function milesBetween(a, b) {
	const R = 3958.8;
	const toRad = (d) => (d * Math.PI) / 180;
	const dLat = toRad(b.lat - a.lat);
	const dLng = toRad(b.lng - a.lng);
	const h =
		Math.sin(dLat / 2) ** 2 +
		Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
	return 2 * R * Math.asin(Math.sqrt(h));
}
const TRANSLIT = {
	A: 1,
	B: 2,
	C: 3,
	D: 4,
	E: 5,
	F: 6,
	G: 7,
	H: 8,
	J: 1,
	K: 2,
	L: 3,
	M: 4,
	N: 5,
	P: 7,
	R: 9,
	S: 2,
	T: 3,
	U: 4,
	V: 5,
	W: 6,
	X: 7,
	Y: 8,
	Z: 9
};
const WEIGHTS = [8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2];
/** Fill VIN position 9 with a valid ISO 3779 check digit. */
function withCheckDigit(vin) {
	let sum = 0;
	for (let i = 0; i < 17; i++) {
		const c = vin[i];
		sum += (/\d/.test(c) ? +c : TRANSLIT[c]) * WEIGHTS[i];
	}
	const r = sum % 11;
	return vin.slice(0, 8) + (r === 10 ? 'X' : String(r)) + vin.slice(9);
}
const titleCase = (s) =>
	s
		? s
				.split(/\s+/)
				.map((w) =>
					/^(AWD|RWD|FWD|BMW|GMC|VW|N\/A)$/.test(w)
						? w
						: w === w.toUpperCase()
							? w.charAt(0) + w.slice(1).toLowerCase()
							: w
				)
				.join(' ')
		: s;
const dateOnly = (s) => (s ? s.slice(0, 10) : null);
const fmtPhone = (p) =>
	p && p.length === 10 ? `(${p.slice(0, 3)}) ${p.slice(3, 6)}-${p.slice(6)}` : null;
const httpsUrl = (u) =>
	u
		? 'https://' +
			u
				.replace(/^https?:\/\//i, '')
				.toLowerCase()
				.replace(/\/$/, '')
		: null;
function addDays(iso, days) {
	const d = new Date(iso + 'T00:00:00Z');
	d.setUTCDate(d.getUTCDate() + days);
	return d.toISOString().slice(0, 10);
}
const TODAY = '2026-12-03';
const DRIVE_LABEL = {
	AWD: 'All-Wheel Drive',
	RWD: 'Rear-Wheel Drive',
	FWD: 'Front-Wheel Drive',
	'4WD': 'Four-Wheel Drive'
};

// ---------- Hyundai IONIQ 5 (live) ----------
const HY_DEALERS = {
	CA393: { city: 'Van Nuys', zip: '91401' },
	CA01S: { city: 'Santa Monica', zip: '90401' },
	CA01O: { city: 'Los Angeles', zip: '90037' },
	CA02K: { city: 'Glendale', zip: '91204' },
	CA400: { city: 'Mission Hills', zip: '91345' },
	CA335: { city: 'Torrance', zip: '90503' },
	CA296: { city: 'Downey', zip: '90241' },
	CA01P: { city: 'Carson', zip: '90810' },
	CA01M: { city: 'El Monte', zip: '91731' },
	CA323: { city: 'Cerritos', zip: '90703' },
	CA01R: { city: 'Valencia', zip: '91355' }
};
const HY_STATUS = {
	DS: ['IN_STOCK', 'Dealer Stock'],
	IR: ['IN_TRANSIT', 'In Transit'],
	IT: ['IN_TRANSIT', 'In Transit'],
	VA: ['IN_TRANSIT', 'In Transit'],
	AA: ['IN_TRANSIT', 'At Sea'],
	PA: ['IN_TRANSIT', 'Port Arrival'],
	TN: ['IN_PRODUCTION', 'Ready for Shipment']
};
const HY_FINISH = {
	'ECOTRONIC GRAY MATTE': 'matte',
	'ATLAS WHITE': 'solid',
	'ULTIMATE RED': 'metallic'
};
const INTERIOR_HEX = {
	BLACK: '#1c1d20',
	GRAY: '#8d9094',
	'DARK GREEN': '#2f3d34',
	'DARK TEAL': '#24464a',
	'DARK GRAY': '#4a4d52'
};
// Trims keep Hyundai's marketing casing (trims are never title-cased).
const HY_TRIM = {
	SE: 'SE',
	SEL: 'SEL',
	LIMITED: 'Limited',
	XRT: 'XRT',
	'SE STD RANGE': 'SE Standard Range'
};
const scene7 = (u, w = 800) => (u ? `https:${u}?wid=${w}&fmt=webp-alpha` : null);

function normalizeHyundai(v) {
	const [status, label] = HY_STATUS[v.inventoryStatusCode] ?? ['UNKNOWN', v.inventoryStatusCode];
	const drive = v.drivetrainName === 'AWD' ? 'AWD' : v.drivetrainName === 'RWD' ? 'RWD' : 'UNKNOWN';
	const rangeFeature = v.features.find((f) => f.startsWith(`${drive}: EPA-estimated`));
	const rangeMiles = rangeFeature ? +rangeFeature.match(/(\d+)-mile/)[1] : v.electricRange;
	const hpFeature = v.features.find((f) => f.startsWith(`${drive}:`) && /hp\)/.test(f));
	const horsepower = hpFeature ? +hpFeature.match(/\((\d+) hp\)/)[1] : v.horsepower;
	const d = HY_DEALERS[v.dealerCode];
	const g = geo[`hyundai:${v.dealerCode}`];
	const advertised =
		v.dealerInternetPrice && v.dealerInternetPrice > 0 ? v.dealerInternetPrice : null;
	const trim = HY_TRIM[v.trim] ?? v.trim;
	return {
		vin: v.vin,
		make: 'Hyundai',
		model: 'IONIQ 5',
		modelKey: 'hyundai/ioniq-5',
		modelVariant: null,
		modelYear: v.modelYear,
		trim,
		exteriorColor: titleCase(v.exteriorColor),
		exteriorFamily: v.exteriorGenericColor ?? null,
		exteriorSwatch: v.exteriorSwatch
			? { hex: v.exteriorSwatch, finish: HY_FINISH[v.exteriorColor] ?? 'metallic' }
			: null,
		interiorColor: titleCase(v.interiorColor),
		interiorSwatch: INTERIOR_HEX[v.interiorColor] ?? null,
		drivetrain: drive,
		drivetrainLabel: DRIVE_LABEL[drive] ?? null,
		msrp: v.msrp,
		pricing: {
			advertised,
			destination: v.freight ? +v.freight : null,
			options: v.addOns.map((a) => ({ name: a.name, price: +a.price })).filter((a) => a.price > 0)
		},
		availability: { status, label, date: dateOnly(v.plannedDeliveryDate) },
		seller: { type: 'DEALER' },
		dealer: {
			code: v.dealerCode,
			name: titleCase(v.dealerName).replace('Hyu Superstore', 'Hyundai Superstore'),
			address: v.dealerAddress,
			city: d.city,
			state: 'CA',
			zip: d.zip,
			phone: null,
			websiteUrl: null,
			geo: g ? { lat: g.lat, lng: g.lng, precision: 'ROOFTOP' } : null
		},
		distanceMiles: +v.distanceFromOrigin,
		upstreamDaysOnLot: null,
		links: v.dealerVDPURL?.startsWith('https://') ? { dealerVehiclePage: v.dealerVDPURL } : {},
		media: {
			kind: 'studio',
			render: scene7(v.exteriorImage),
			profile: scene7(v.bsiExteriorImage),
			interior: v.bsiInteriorImage ? `https:${v.bsiInteriorImage}?wid=960&fmt=webp` : null
		},
		specs: {
			source: 'LISTING',
			rangeMiles,
			horsepower,
			mpge: v.cityMpg ? { city: v.cityMpg, highway: v.highwayMpg, combined: v.epaEstAvgMpg } : null,
			seats: v.seats
		},
		features: v.features.filter((f) => !/^(RWD|AWD):/.test(f)).slice(0, 10),
		attribution: null,
		listedAt: dateOnly(v.createDate)
	};
}

function sampleHyundai() {
	const rng = mulberry32(90210);
	const quotas = {
		CA393: 7,
		CA01S: 6,
		CA01O: 4,
		CA02K: 5,
		CA400: 3,
		CA335: 4,
		CA01P: 2,
		CA01M: 2,
		CA296: 5,
		CA323: 3,
		CA01R: 1
	};
	const byDealer = {};
	for (const v of hyRaw.items) (byDealer[v.dealerCode] ??= []).push(v);
	const picked = [];
	const seen = new Set();
	for (const [code, quota] of Object.entries(quotas)) {
		const pool = (byDealer[code] ?? []).filter((v) => !seen.has(v.vin));
		// Deterministic shuffle, then prefer rare trims and a status mix; cap repeats per build.
		const shuffled = pool
			.map((v) => [rng(), v])
			.sort((a, b) => a[0] - b[0])
			.map(([, v]) => v);
		const rarity = (v) => (/LIMITED|SEL/.test(v.trim) && v.drivetrainName === 'RWD' ? 1 : 0);
		shuffled.sort((a, b) => rarity(a) - rarity(b));
		const buildCount = {};
		const statusCount = {};
		for (const v of shuffled) {
			if (picked.filter((p) => p.dealerCode === code).length >= quota) break;
			const key = `${v.modelYear}|${v.trim}|${v.drivetrainName}|${v.exteriorColor}`;
			if ((buildCount[key] ?? 0) >= 2) continue;
			if ((statusCount[v.inventoryStatusCode] ?? 0) >= Math.ceil(quota * 0.6)) continue;
			buildCount[key] = (buildCount[key] ?? 0) + 1;
			statusCount[v.inventoryStatusCode] = (statusCount[v.inventoryStatusCode] ?? 0) + 1;
			picked.push(v);
			seen.add(v.vin);
		}
	}
	return picked.map(normalizeHyundai);
}

/** MY2025 clearance units: no MY2025 IONIQ 5 exists within 25 mi of 90210 today (live total 0). */
function synthesizeHyundai2025(template) {
	const rng = mulberry32(2025);
	const specs = [
		['SEL', 'AWD', 'CYBER GRAY', 'gray', '#5d6166', 'BLACK', 'CA296', 50335, 41880],
		['SEL', 'AWD', 'CYBER GRAY', 'gray', '#5d6166', 'GRAY', 'CA323', 50335, 42450],
		['LIMITED', 'AWD', 'ATLAS WHITE', 'white', '#e9eae6', 'BLACK', 'CA296', 56685, 47990],
		['SE', 'RWD', 'LUCID BLUE', 'blue', '#2b3f5c', 'BLACK', 'CA02K', 44985, 38995]
	];
	return specs.map(([trim, drive, color, family, hex, interior, code, msrp, advertised], i) => {
		const g = geo[`hyundai:${code}`];
		const d = HY_DEALERS[code];
		const serial = String(60000 + Math.floor(rng() * 9000)).padStart(6, '0');
		const vin = withCheckDigit(`7YAK${drive === 'AWD' ? 'R' : 'N'}4DA0SY${serial}`);
		const base =
			template.find((t) => t.trim === HY_TRIM[trim] && t.drivetrain === drive) ?? template[0];
		return {
			...base,
			vin,
			modelYear: 2025,
			trim: HY_TRIM[trim],
			exteriorColor: titleCase(color),
			exteriorFamily: family,
			exteriorSwatch: { hex, finish: color === 'ATLAS WHITE' ? 'solid' : 'metallic' },
			interiorColor: titleCase(interior),
			interiorSwatch: INTERIOR_HEX[interior],
			drivetrain: drive,
			drivetrainLabel: DRIVE_LABEL[drive],
			msrp,
			pricing: {
				advertised,
				destination: 1475,
				options: [{ name: 'Carpeted floor mats', price: 210 }]
			},
			availability: { status: 'IN_STOCK', label: 'Dealer Stock', date: null },
			dealer: {
				...base.dealer,
				code,
				name: hyRaw.items
					.find((x) => x.dealerCode === code)
					.dealerName.replace('Hyu Superstore', 'Hyundai Superstore'),
				address: hyRaw.items.find((x) => x.dealerCode === code).dealerAddress,
				city: d.city,
				zip: d.zip,
				geo: { lat: g.lat, lng: g.lng, precision: 'ROOFTOP' }
			},
			distanceMiles: +hyRaw.dealerDirectory.find((x) => x.code === code).distance.toFixed(1),
			links: {},
			// No exact-VIN render exists for synthesized units: the UI shows a labelled representative photo.
			media: { kind: 'photo', render: null, profile: null, interior: null },
			specs: { ...base.specs, source: 'MODEL', mpge: null },
			listedAt: addDays(TODAY, -(48 + i * 9)),
			synthetic: true
		};
	});
}

// ---------- Kia EV6 (live) ----------
const KIA_COLORS = {
	'Glacial White Pearl': ['white', '#eceeec', 'pearl'],
	'Glacial White Pearl W/ Ebony Black Roof': ['white', '#eceeec', 'pearl', '#121314'],
	'Wolf Gray': ['gray', '#6c7074', 'metallic'],
	'Wolf Gray W/ Ebony Black Roof': ['gray', '#6c7074', 'metallic', '#121314'],
	'Panthera Metal': ['gray', '#55595c', 'metallic'],
	'Panthera Metal Matte': ['gray', '#5a5e60', 'matte'],
	'Midnight Lake Blue': ['blue', '#1e2a43', 'metallic'],
	'Nebular Blue': ['blue', '#33506e', 'metallic'],
	'Runway Red': ['red', '#8f1520', 'metallic'],
	'Ebony Black': ['black', '#121314', 'solid']
};
const KIA_TRIM = {
	LT: 'Light',
	'LT LR': 'Light Long Range',
	WIND: 'Wind',
	GTL: 'GT-Line'
};
function normalizeKiaTrim(raw) {
	const stripped = raw.replace(/\s+(AWD|RWD)$/, '').trim();
	return KIA_TRIM[stripped] ?? stripped;
}
function normalizeKiaInterior(raw) {
	if (!raw) return raw;
	return raw
		.replace(
			/\s*Recycled Fabric W\/ Syntex Seat Trim\s+Recycled Fabric w\/ Vegan SynTex Seat Trim$/i,
			' Recycled Fabric / Vegan SynTex'
		)
		.replace(
			/\s*Syntex W\/ Off-white Syntex Seat Trim\s+Vegan SynTex$/i,
			' / Off-White Vegan SynTex'
		)
		.replace(/\s*Syntex Seat Trim\s+Vegan SynTex$/i, ' Vegan SynTex')
		.replace(/\s*Syntex Seat Trim\s+Point Suede with Vegan Leather$/i, ' Suede & Vegan Leather')
		.replace(/\s+W\/\s+/g, ' / ')
		.trim();
}
function kiaInteriorHex(name) {
	if (/Toffee/i.test(name)) return '#6b4a35';
	if (/Off-white/i.test(name)) return '#d9d4c7';
	return '#1c1d20';
}
function kiaSpecs(trim, drive) {
	if (/^Light$|^LT$/i.test(trim) && drive === 'RWD') return { rangeMiles: 231, horsepower: 167 };
	if (drive === 'AWD') return { rangeMiles: 290, horsepower: 320 };
	return { rangeMiles: 319, horsepower: 225 };
}
function sampleKia() {
	const dealers = {};
	for (const y of Object.values(kiaRaw.years)) for (const d of y.dealers) dealers[d.code] = d;
	const all = [2026, 2027].flatMap((year) =>
		kiaRaw.years[year].vehicles.map((v) => ({ ...v, year }))
	);
	const local = all.filter((v) => dealers[v.dealerCode] && +dealers[v.dealerCode].distance <= 25);
	const rng = mulberry32(6);
	const shuffled = local
		.map((v) => [rng(), v])
		.sort((a, b) => a[0] - b[0])
		.map(([, v]) => v);
	const quotas = { CA333: 4, CA320: 3, CA308: 2, CA283: 2, CA313: 2, CA335: 2, CA340: 1, CA139: 1 };
	const picked = [];
	const buildCount = {};
	// Guarantee the in-transit MY2027 arrivals are represented.
	for (const v of shuffled.filter((v) => v.status === 'IT').slice(0, 4)) picked.push(v);
	for (const [code, quota] of Object.entries(quotas)) {
		for (const v of shuffled) {
			if (picked.filter((p) => p.dealerCode === code).length >= quota) break;
			if (v.dealerCode !== code || picked.includes(v)) continue;
			const key = `${v.year}|${v.trim}|${v.drivetrain}|${v.extColor}`;
			if ((buildCount[key] ?? 0) >= 2) continue;
			buildCount[key] = (buildCount[key] ?? 0) + 1;
			picked.push(v);
		}
	}
	return picked.map((v) => {
		const d = dealers[v.dealerCode];
		const [family, hex, finish, roof] = KIA_COLORS[v.extColor] ?? ['other', '#777', 'metallic'];
		const drive = v.drivetrain === 'AWD' ? 'AWD' : v.drivetrain === 'RWD' ? 'RWD' : 'UNKNOWN';
		const trim = normalizeKiaTrim(v.trim);
		const interiorColor = normalizeKiaInterior(v.intColor);
		const advertised = v.dealerPrice && +v.dealerPrice > 0 ? +v.dealerPrice : null;
		const base = v.exterior360 ? `https://www.kia.com${v.exterior360}` : null;
		return {
			vin: v.vin,
			make: 'Kia',
			model: 'EV6',
			modelKey: 'kia/ev6',
			modelVariant: null,
			modelYear: +v.year,
			trim,
			exteriorColor: v.extColor.replace(' W/ ', ' w/ '),
			exteriorFamily: family,
			exteriorSwatch: { hex, finish, roof: roof ?? null },
			interiorColor,
			interiorSwatch: kiaInteriorHex(interiorColor),
			drivetrain: drive,
			drivetrainLabel: DRIVE_LABEL[drive] ?? null,
			msrp: +v.msrp,
			pricing: { advertised, destination: null, options: [] },
			availability:
				v.status === 'DS'
					? { status: 'IN_STOCK', label: 'Available', date: null }
					: { status: 'IN_TRANSIT', label: 'Arriving Soon', date: null },
			seller: { type: 'DEALER' },
			dealer: {
				code: d.code,
				name: d.name,
				address: d.location?.street1?.trim() ?? null,
				city: d.location?.city ?? null,
				state: d.location?.state ?? 'CA',
				zip: d.location?.zipCode ?? null,
				phone: fmtPhone(d.phone),
				websiteUrl: httpsUrl(d.url),
				geo: d.location?.latitude
					? { lat: +d.location.latitude, lng: +d.location.longitude, precision: 'ROOFTOP' }
					: null
			},
			distanceMiles: +d.distance,
			upstreamDaysOnLot: null,
			links: {
				dealerVehiclePage: `https://www.kia.com/us/en/inventory/vehicle-details?vin=${v.vin}&zipCode=90210`
			},
			media: {
				kind: 'studio',
				render: base ? `${base}/01.png` : null,
				profile: v.exteriorProfile ? `https://www.kia.com${v.exteriorProfile}` : null,
				interior: null
			},
			specs: { source: 'MODEL', ...kiaSpecs(trim, drive), mpge: null, seats: 5 },
			features: [],
			attribution: null,
			listedAt: null
		};
	});
}

// ---------- synthetic makes ----------
function synthDealer(key, name, address, city, zip, extra = {}) {
	const g = geo[key];
	return {
		code: key.split(':')[1].toUpperCase(),
		name,
		address,
		city,
		state: 'CA',
		zip,
		phone: null,
		websiteUrl: null,
		geo: { lat: g.lat, lng: g.lng, precision: g.precision },
		...extra
	};
}

function synthesize({
	seed,
	count,
	make,
	model,
	modelKey,
	dealers,
	builds,
	colors,
	interiors,
	vinFor,
	statusMix,
	attribution,
	mediaKind = 'photo',
	extra = () => ({})
}) {
	const rng = mulberry32(seed);
	const out = [];
	const usedVins = new Set();
	for (let i = 0; i < count; i++) {
		const b = builds[i % builds.length];
		// Repeat a few identical builds across dealers so grouping has something to collapse.
		const color =
			i % 5 === 0 && out.length ? out[out.length - 1].__color : pick(rng, b.colors ?? colors);
		const dealer = dealers[(i * 7 + Math.floor(rng() * 3)) % dealers.length];
		const statusRoll = rng();
		const status =
			statusRoll < statusMix[0]
				? 'IN_STOCK'
				: statusRoll < statusMix[0] + statusMix[1]
					? 'IN_TRANSIT'
					: 'IN_PRODUCTION';
		const options = b.options ? b.options.filter(() => rng() > 0.45) : [];
		// Canonical MSRP is the listed total: base + options + paint premium + destination (when known).
		const msrp =
			b.msrp +
			options.reduce((s, o) => s + o.price, 0) +
			(color.premium ?? 0) +
			(b.destination ?? 0);
		let vin;
		do vin = withCheckDigit(vinFor(b, rng));
		while (usedVins.has(vin));
		usedVins.add(vin);
		const distanceMiles = round1(milesBetween(CENTER, dealer.geo) * 1.0);
		const v = {
			vin,
			make,
			model,
			modelKey,
			modelVariant: null,
			modelYear: b.year,
			trim: b.trim,
			exteriorColor: color.name,
			exteriorFamily: color.family,
			exteriorSwatch: { hex: color.hex, finish: color.finish, roof: null },
			interiorColor: interiors ? pick(rng, b.interiors ?? interiors) : null,
			interiorSwatch: null,
			drivetrain: b.drive,
			drivetrainLabel: b.driveLabel ?? DRIVE_LABEL[b.drive] ?? null,
			msrp,
			pricing: { advertised: null, destination: b.destination ?? null, options },
			availability:
				status === 'IN_STOCK'
					? { status, label: b.stockLabel ?? 'In Stock', date: null }
					: status === 'IN_TRANSIT'
						? {
								status,
								label: 'In Transit',
								date: b.noDates ? null : addDays(TODAY, 6 + Math.floor(rng() * 30))
							}
						: {
								status,
								label: 'In Production',
								date: b.noDates ? null : addDays(TODAY, 35 + Math.floor(rng() * 40))
							},
			seller: { type: 'DEALER' },
			dealer,
			distanceMiles,
			upstreamDaysOnLot: null,
			links: {},
			media: { kind: mediaKind, render: null, profile: null, interior: null },
			specs: {
				source: 'MODEL',
				rangeMiles: b.range ?? null,
				horsepower: b.hp ?? null,
				mpge: b.mpge ?? null,
				seats: b.seats ?? 5
			},
			features: b.features ?? [],
			attribution,
			listedAt: status === 'IN_STOCK' ? addDays(TODAY, -(3 + Math.floor(rng() * 70))) : null,
			synthetic: true,
			__color: color
		};
		Object.assign(v, extra(v, b, rng));
		if (v.interiorColor && b.interiorHex) v.interiorSwatch = b.interiorHex[v.interiorColor] ?? null;
		out.push(v);
	}
	return out.map(({ __color, ...v }) => v);
}

// Ford Mustang Mach-E: MSRP only, no interior color, approximate (ZIP-centroid) dealer geo, 50-window cap.
const FORD_DISCLAIMER =
	'MSRP excludes destination/delivery charge, taxes, title, license, and dealer fees. Dealer sets actual price. See dealer for details.';
const fordDealers = [
	synthDealer('ford:90404', 'Santa Monica Ford', null, 'Santa Monica', '90404'),
	synthDealer('ford:91601', 'Sunrise Ford', null, 'North Hollywood', '91601'),
	synthDealer('ford:90045', 'Airport Marina Ford', null, 'Los Angeles', '90045'),
	synthDealer('ford:91343', 'Galpin Ford', null, 'North Hills', '91343'),
	synthDealer('ford:91801', 'Wondries Ford', null, 'Alhambra', '91801')
];
// Paint codes and names from Ford's `/colors` endpoint; swatches sampled from
// the renders. Every Mach-E image is a real build.ford.com render keyed on that paint code (HTTP 200, CORS *).
// Trim tokens don't change the render, so URLs keep the token set observed on a live 2026 search row.
const fordImage = (paint, view) =>
	`https://build.ford.com/dig/Ford/Mache/2026/HD-TILE%5BINTBCK%5D/Image%5B%7CFord%7CMache%7C2026%7C1%7C1.%7C~000SJ.~D2VCM.~DR--B.~EN-EH.~${paint}.~VS-LE.~YZBCA%5D/${view}/vehicle.png`;
const machEColors = [
	{ code: 'PNZAT', name: 'Shadow Black', family: 'black', hex: '#1f1f1f', finish: 'solid' },
	{
		code: 'PN4HR',
		name: 'Star White Metallic Tri-coat',
		family: 'white',
		hex: '#e6e5df',
		finish: 'pearl',
		premium: 595
	},
	{
		code: 'PN4LH',
		name: 'Glacier Gray Metallic Tri-coat',
		family: 'gray',
		hex: '#a3adb7',
		finish: 'pearl',
		premium: 595
	},
	{ code: 'PN4A7', name: 'Race Red', family: 'red', hex: '#bf2a24', finish: 'solid' },
	{
		code: 'PN4GL',
		name: 'Velocity Blue Metallic',
		family: 'blue',
		hex: '#2e68a8',
		finish: 'metallic'
	},
	{
		code: 'PN4F2',
		name: 'Adriatic Blue Metallic',
		family: 'blue',
		hex: '#2c6a77',
		finish: 'metallic'
	},
	{ code: 'PN4BZ', name: 'Desert Sand', family: 'brown', hex: '#bdb8aa', finish: 'solid' }
];
const eruptionGreen = {
	code: 'PN4JZ',
	name: 'Eruption Green Metallic',
	family: 'green',
	hex: '#5b7542',
	finish: 'metallic'
};
const FORD_PAINT = Object.fromEntries([...machEColors, eruptionGreen].map((c) => [c.name, c.code]));
const ford = synthesize({
	seed: 3,
	count: 18,
	make: 'Ford',
	model: 'Mustang Mach-E®',
	modelKey: 'ford/mustang-mach-e',
	dealers: fordDealers,
	colors: machEColors,
	interiors: null,
	statusMix: [0.72, 0.28, 0],
	attribution: { disclaimer: FORD_DISCLAIMER, sourceLabel: 'participating Ford dealers' },
	builds: [
		{ year: 2026, trim: 'Select', drive: 'RWD', msrp: 39995, range: 260, hp: 264, noDates: true },
		{ year: 2026, trim: 'Premium', drive: 'RWD', msrp: 49975, range: 320, hp: 290, noDates: true },
		{ year: 2026, trim: 'Premium', drive: 'AWD', msrp: 52975, range: 300, hp: 400, noDates: true },
		{ year: 2026, trim: 'Select', drive: 'AWD', msrp: 42995, range: 250, hp: 264, noDates: true },
		{ year: 2026, trim: 'GT', drive: 'AWD', msrp: 54995, range: 280, hp: 480, noDates: true },
		{ year: 2026, trim: 'Premium', drive: 'RWD', msrp: 49975, range: 320, hp: 290, noDates: true },
		{
			year: 2026,
			trim: 'Rally',
			drive: 'AWD',
			msrp: 57995,
			range: 265,
			hp: 480,
			noDates: true,
			colors: [eruptionGreen, machEColors[0]]
		}
	],
	vinFor: (b, rng) =>
		`3FMTK${b.drive === 'AWD' ? '4' : '3'}${b.trim === 'GT' || b.trim === 'Rally' ? 'SS' : 'R7'}0TMA${String(10000 + Math.floor(rng() * 89999))}`,
	extra: (v, b, rng) => ({
		// Ford search rows often omit drivetrain.
		drivetrain: rng() < 0.3 ? 'UNKNOWN' : v.drivetrain,
		drivetrainLabel: null,
		links: {
			windowSticker: `https://www.windowsticker.forddirect.com/windowsticker.pdf?vin=${v.vin}`
		},
		// The search row's `images[role=primary]`: EXT/1, a 3/4 front studio render in the listing's paint.
		media: {
			kind: 'studio',
			render: fordImage(v.__color.code, 'EXT/1'),
			profile: null,
			interior: null
		},
		listedAt: null
	})
}).map((v) => ({
	...v,
	drivetrainLabel: v.drivetrain === 'UNKNOWN' ? null : DRIVE_LABEL[v.drivetrain]
}));

// BMW iX
const bmwDealers = [
	synthDealer(
		'bmw:beverly-hills',
		'BMW of Beverly Hills',
		'5070 Wilshire Blvd',
		'Los Angeles',
		'90036'
	),
	synthDealer(
		'bmw:century-west',
		'Century West BMW',
		'4245 Lankershim Blvd',
		'North Hollywood',
		'91602'
	),
	synthDealer('bmw:pacific', 'Pacific BMW', '800 S Brand Blvd', 'Glendale', '91204'),
	synthDealer(
		'bmw:santa-monica',
		'Santa Monica BMW',
		'1802 Santa Monica Blvd',
		'Santa Monica',
		'90404'
	),
	synthDealer('bmw:south-bay', 'South Bay BMW', '18800 Hawthorne Blvd', 'Torrance', '90504')
];
const ixColors = [
	{ name: 'Black Sapphire Metallic', family: 'black', hex: '#15171b', finish: 'metallic' },
	{ name: 'Mineral White Metallic', family: 'white', hex: '#e5e5e0', finish: 'pearl' },
	{ name: 'Brooklyn Grey Metallic', family: 'gray', hex: '#8b9094', finish: 'metallic' },
	{ name: 'Dark Graphite Metallic', family: 'gray', hex: '#3b3e43', finish: 'metallic' },
	{ name: 'Phytonic Blue Metallic', family: 'blue', hex: '#203c64', finish: 'metallic' },
	{ name: 'Aventurine Red Metallic', family: 'red', hex: '#5b1621', finish: 'metallic' },
	{ name: 'Frozen Deep Grey', family: 'gray', hex: '#55585b', finish: 'matte', premium: 3600 }
];
const ixInteriors = [
	'Black Sensatec',
	'Mocha Sensafin',
	'Castanea Natural Leather',
	'Stone Grey Microfiber/Wool'
];
const ixInteriorHex = {
	'Black Sensatec': '#1b1b1d',
	'Mocha Sensafin': '#5b4334',
	'Castanea Natural Leather': '#7a4a2c',
	'Stone Grey Microfiber/Wool': '#8f8e8a'
};
const ixOptions = [
	{ name: 'Sport Package', price: 2500 },
	{ name: 'Luxury Package', price: 3200 },
	{ name: 'Bowers & Wilkins Diamond Surround', price: 3400 },
	{ name: 'Driving Assistance Professional', price: 2100 }
];
const bmw = synthesize({
	seed: 9,
	count: 14,
	make: 'BMW',
	model: 'iX',
	modelKey: 'bmw/ix',
	dealers: bmwDealers,
	colors: ixColors,
	interiors: ixInteriors,
	statusMix: [0.6, 0.25, 0.15],
	attribution: null,
	builds: [
		{
			year: 2026,
			trim: 'xDrive45',
			drive: 'AWD',
			driveLabel: 'xDrive',
			msrp: 87250,
			range: 312,
			hp: 402,
			options: ixOptions,
			interiorHex: ixInteriorHex,
			destination: 1175
		},
		{
			year: 2026,
			trim: 'xDrive60',
			drive: 'AWD',
			driveLabel: 'xDrive',
			msrp: 92500,
			range: 340,
			hp: 536,
			options: ixOptions,
			interiorHex: ixInteriorHex,
			destination: 1175
		},
		{
			year: 2025,
			trim: 'xDrive50',
			drive: 'AWD',
			driveLabel: 'xDrive',
			msrp: 87250,
			range: 307,
			hp: 516,
			options: ixOptions,
			interiorHex: ixInteriorHex,
			destination: 1175,
			clearance: true
		},
		{
			year: 2026,
			trim: 'M70',
			drive: 'AWD',
			driveLabel: 'xDrive',
			msrp: 111500,
			range: 295,
			hp: 650,
			options: ixOptions.slice(2),
			interiorHex: ixInteriorHex,
			destination: 1175
		},
		{
			year: 2026,
			trim: 'xDrive45',
			drive: 'AWD',
			driveLabel: 'xDrive',
			msrp: 87250,
			range: 312,
			hp: 402,
			options: ixOptions,
			interiorHex: ixInteriorHex,
			destination: 1175
		}
	],
	vinFor: (b, rng) =>
		`WB5${b.trim === 'M70' ? '43CF0' : '23CF0'}0${b.year === 2025 ? 'S' : 'T'}CW${String(10000 + Math.floor(rng() * 89999))}`,
	extra: (v, b, rng) => {
		const advertised = b.clearance
			? v.msrp - 6500 - Math.round(rng() * 25) * 100
			: rng() < 0.35
				? v.msrp - 1500 - Math.round(rng() * 15) * 100
				: null;
		return {
			pricing: { ...v.pricing, advertised },
			upstreamDaysOnLot: v.availability.status === 'IN_STOCK' ? 4 + Math.floor(rng() * 80) : null,
			availability:
				v.availability.status === 'IN_STOCK'
					? { ...v.availability, label: 'In Stock' }
					: v.availability
		};
	}
});

// Chevrolet Equinox EV
const chevyDealers = [
	synthDealer('chevrolet:felix', 'Felix Chevrolet', '3330 S Figueroa St', 'Los Angeles', '90007'),
	synthDealer(
		'chevrolet:community',
		'Community Chevrolet',
		'921 S San Fernando Blvd',
		'Burbank',
		'91502'
	),
	synthDealer('chevrolet:martin', 'Martin Chevrolet', '23505 Hawthorne Blvd', 'Torrance', '90505'),
	synthDealer('chevrolet:rydell', 'Rydell Chevrolet', '18600 Devonshire St', 'Northridge', '91324')
];
const eqColors = [
	{ name: 'Summit White', family: 'white', hex: '#f3f3f0', finish: 'solid' },
	{ name: 'Mosaic Black Metallic', family: 'black', hex: '#131417', finish: 'metallic' },
	{ name: 'Sterling Gray Metallic', family: 'gray', hex: '#72767b', finish: 'metallic' },
	{ name: 'Riptide Blue Metallic', family: 'blue', hex: '#1e5b8d', finish: 'metallic' },
	{ name: 'Radiant Red Tintcoat', family: 'red', hex: '#8d121b', finish: 'metallic', premium: 495 },
	{
		name: 'Iridescent Pearl Tricoat',
		family: 'white',
		hex: '#e7e4db',
		finish: 'pearl',
		premium: 495
	}
];
const eqInteriorHex = {
	'Jet Black': '#19191b',
	'Jet Black/Gray': '#55575b',
	'Jet Black w/ Adrenaline Red accents': '#2a1416'
};
const chevy = synthesize({
	seed: 77,
	count: 16,
	make: 'Chevrolet',
	model: 'Equinox EV',
	modelKey: 'chevrolet/equinox-ev',
	dealers: chevyDealers,
	colors: eqColors,
	interiors: ['Jet Black', 'Jet Black/Gray'],
	statusMix: [0.7, 0.3, 0],
	attribution: null,
	builds: [
		{
			year: 2026,
			trim: 'LT',
			drive: 'FWD',
			msrp: 34995,
			range: 319,
			hp: 213,
			interiorHex: eqInteriorHex,
			destination: 1395,
			options: [{ name: 'Convenience Package', price: 1200 }]
		},
		{
			year: 2026,
			trim: 'LT',
			drive: 'AWD',
			driveLabel: 'eAWD',
			msrp: 38495,
			range: 307,
			hp: 288,
			interiorHex: eqInteriorHex,
			destination: 1395,
			options: [{ name: 'Convenience Package', price: 1200 }]
		},
		{
			year: 2026,
			trim: 'RS',
			drive: 'AWD',
			driveLabel: 'eAWD',
			msrp: 44795,
			range: 307,
			hp: 288,
			interiors: ['Jet Black w/ Adrenaline Red accents'],
			interiorHex: eqInteriorHex,
			destination: 1395,
			options: [{ name: 'Sun and Wheel Package', price: 1495 }]
		},
		{
			year: 2025,
			trim: '2LT',
			drive: 'FWD',
			msrp: 41795,
			range: 319,
			hp: 213,
			interiorHex: eqInteriorHex,
			destination: 1395,
			clearance: true
		},
		{
			year: 2026,
			trim: 'LT',
			drive: 'FWD',
			msrp: 34995,
			range: 319,
			hp: 213,
			interiorHex: eqInteriorHex,
			destination: 1395
		},
		{
			year: 2025,
			trim: '3RS',
			drive: 'AWD',
			driveLabel: 'eAWD',
			msrp: 48395,
			range: 307,
			hp: 288,
			interiors: ['Jet Black w/ Adrenaline Red accents'],
			interiorHex: eqInteriorHex,
			destination: 1395,
			clearance: true
		}
	],
	vinFor: (b, rng) =>
		`3GN7DN${b.drive === 'AWD' ? 'RP' : 'RC'}0${b.year === 2025 ? 'S' : 'T'}S${String(100000 + Math.floor(rng() * 899999))}`,
	extra: (v, b, rng) => ({
		pricing: {
			...v.pricing,
			advertised: b.clearance
				? v.msrp - 5500 - Math.round(rng() * 20) * 100
				: rng() < 0.5
					? v.msrp - 750 - Math.round(rng() * 10) * 100
					: v.msrp
		}
	})
});

// ---------- write ----------
const now = new Date().toISOString();
const hyundai = sampleHyundai();
const hyundai2025 = synthesizeHyundai2025(hyundai);
const files = [
	{
		modelKey: 'hyundai/ioniq-5',
		make: 'Hyundai',
		model: 'IONIQ 5',
		capturedAt: hyRaw.capturedAt,
		meta: {
			complete: true,
			warnings: [],
			totalsAllowed: true,
			missingFields: [],
			source: 'MIXED',
			marketTotal: hyRaw.totals[2025] + hyRaw.totals[2026] + hyRaw.totals[2027],
			note: `Live Hyundai BSI capture (${hyRaw.totals[2026]} MY2026 + ${hyRaw.totals[2027]} MY2027 within 25 mi), sampled to a showroom-sized set. MY2025 units are synthesized: none exist within 25 mi today.`
		},
		vehicles: [...hyundai, ...hyundai2025]
	},
	{
		modelKey: 'kia/ev6',
		make: 'Kia',
		model: 'EV6',
		capturedAt: kiaRaw.capturedAt,
		meta: {
			complete: true,
			warnings: [],
			totalsAllowed: true,
			missingFields: [],
			source: 'LIVE_CAPTURE',
			marketTotal: null,
			note: 'Live kia.com capture, sampled. MY2025 EV6 has no stock within 25 mi.'
		},
		vehicles: sampleKia()
	},
	{
		modelKey: 'ford/mustang-mach-e',
		make: 'Ford',
		model: 'Mustang Mach-E®',
		capturedAt: now,
		meta: {
			complete: false,
			warnings: ['UPSTREAM_WINDOW_CAP'],
			totalsAllowed: false,
			missingFields: ['interiorColor'],
			source: 'SYNTHETIC',
			sourceLabel: 'participating Ford dealers',
			disclaimer: FORD_DISCLAIMER,
			marketTotal: null,
			note: 'Synthetic records shaped like the Ford agent API: nearest-window results, MSRP only, no interior color, city-level dealer location.'
		},
		vehicles: ford
	},
	{
		modelKey: 'bmw/ix',
		make: 'BMW',
		model: 'iX',
		capturedAt: now,
		meta: {
			complete: true,
			warnings: [],
			totalsAllowed: true,
			missingFields: [],
			source: 'SYNTHETIC',
			marketTotal: null,
			note: 'Synthetic records at real LA-area BMW centers.'
		},
		vehicles: bmw
	},
	{
		modelKey: 'chevrolet/equinox-ev',
		make: 'Chevrolet',
		model: 'Equinox EV',
		capturedAt: now,
		meta: {
			complete: true,
			warnings: [],
			totalsAllowed: true,
			missingFields: [],
			source: 'SYNTHETIC',
			marketTotal: null,
			note: 'Synthetic records at real LA-area Chevrolet dealers.'
		},
		vehicles: chevy
	}
];

// ---------- per-VIN manufacturer detail ----------
// One JSON per VIN, so opening a vehicle issues its own GET (stands in for /api/v1/vin/{make}/{vin}).
// Each make's payload differs the way its upstream VIN endpoint does: sections a make doesn't return are
// omitted (and named in `notReported`), never shipped as empty placeholders.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
// Same "Dec 02 2026" form as the app's `date()` (src/lib/format.ts), so detail dates match the summary.
const longDate = (iso) => {
	const [y, m, d] = iso.slice(0, 10).split('-');
	return `${MONTHS[+m - 1]} ${d} ${y}`;
};
const vinRng = (vin) => mulberry32([...vin].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 17));
const fact = (label, value) =>
	value == null || value === '' ? null : { label, value: String(value) };
const group = (title, ...rows) => {
	const facts = rows.filter(Boolean);
	return facts.length ? { title, facts } : null;
};
// Window Sticker right column groups: `performance` (power, acceleration) and `range` (range, efficiency,
// battery, charging; shown with the listing's drivetrain as "Drivetrain & range").
const stat = (kind, label, value, unit, sub) =>
	value == null
		? null
		: { kind, label, value: String(value), ...(unit ? { unit } : {}), ...(sub ? { sub } : {}) };
const sum = (items) => items.reduce((s, o) => s + (o.price ?? 0), 0);

// Hyundai: the BSI record already carries freight, port-installed accessories, internet price, EPA figures,
// paint/interior codes, status and planned delivery. Battery and charging are model-level specs.
const HY_STATUS_DETAIL = {
	DS: 'On dealer lot',
	IR: 'In route to dealer',
	IT: 'In transit',
	VA: 'At vehicle processing',
	AA: 'At sea',
	PA: 'Arrived at port',
	TN: 'Built, awaiting shipment'
};
function hyundaiDetail(v) {
	const raw = hyRaw.items.find((x) => x.vin === v.vin);
	const codes = new Set();
	const accessories = raw
		? raw.addOns
				.filter((a) => +a.price > 0 && !codes.has(a.code) && codes.add(a.code))
				.map((a) => ({ name: a.name, price: +a.price, code: a.code }))
		: v.pricing.options.map((o) => ({ ...o, code: null }));
	const longRange = v.trim !== 'SE Standard Range';
	const kw = v.drivetrain === 'AWD' ? 239 : longRange ? 168 : 125;
	const seat = raw?.interior?.startsWith('cloth') ? 'cloth' : 'H-Tex leatherette';
	return {
		vin: v.vin,
		make: 'Hyundai',
		source: { name: 'Hyundai inventory', endpoint: 'VIN detail', synthetic: !raw },
		fetchedAt: hyRaw.capturedAt,
		pricing: {
			base: v.msrp - (v.pricing.destination ?? 0) - sum(accessories),
			options: accessories,
			optionsTitle: 'Port-installed accessories',
			destination: v.pricing.destination,
			msrp: v.msrp,
			advertised: v.pricing.advertised,
			advertisedLabel: 'Dealer internet price'
		},
		stats: [
			stat('performance', 'Horsepower', v.specs.horsepower, 'hp', `${kw} kW`),
			stat('range', 'EPA range', v.specs.rangeMiles, 'mi'),
			v.specs.mpge
				? stat(
						'range',
						'MPGe',
						v.specs.mpge.combined,
						null,
						`${v.specs.mpge.city} city · ${v.specs.mpge.highway} hwy`
					)
				: null,
			stat('range', 'Battery', longRange ? '84.0' : '63.0', 'kWh'),
			stat('range', 'DC fast charge', '20', 'min', '10–80% at 350 kW'),
			stat('range', 'Onboard charger', '10.9', 'kW')
		].filter(Boolean),
		features: raw
			? [
					{
						title: 'Equipment highlights',
						items: raw.features.filter((f) => !/^(RWD|AWD):/.test(f))
					}
				]
			: [],
		facts: [
			group(
				'Factory codes',
				fact(
					'Exterior paint',
					raw ? `${raw.exteriorColorCode} · ${titleCase(raw.exteriorColor)}` : null
				),
				fact(
					'Interior',
					raw ? `${raw.interiorColorCode} · ${titleCase(raw.interiorColor)} ${seat}` : null
				),
				fact('Dealer code', v.dealer.code)
			),
			group(
				'Delivery & logistics',
				fact(
					'Status',
					raw
						? `${HY_STATUS_DETAIL[raw.inventoryStatusCode] ?? v.availability.label} (${raw.inventoryStatusCode})`
						: v.availability.label
				),
				fact('Planned delivery', v.availability.date ? longDate(v.availability.date) : null),
				fact(
					'Assembly plant',
					v.vin.startsWith('7YA') ? 'Hyundai Motor Group Metaplant America, Ellabell, GA' : null
				),
				fact(
					'Route',
					v.availability.status === 'IN_STOCK' ? null : 'Rail, then truck to the dealer'
				),
				fact('Listed', v.listedAt ? longDate(v.listedAt) : null)
			),
			group('Specifications', fact('Seating', raw?.seats ? `${raw.seats} passengers` : null))
		].filter(Boolean),
		notReported: ['Dealer phone', 'Dealer website']
	};
}

// Kia: search rows carry no options, features or EPA efficiency; vinInfo adds codes, installed options and
// headline features. Kia returns no MPGe. Codes and options below are synthetic values in vinInfo's shape.
const KIA_PAINT_CODE = {
	'Glacial White Pearl': 'GLB',
	'Glacial White Pearl w/ Ebony Black Roof': 'GL2',
	'Wolf Gray': 'KLG',
	'Wolf Gray w/ Ebony Black Roof': 'KL2',
	'Panthera Metal': 'P2M',
	'Panthera Metal Matte': 'P2N',
	'Midnight Lake Blue': 'M4B',
	'Nebular Blue': 'B4U',
	'Runway Red': 'CR5',
	'Ebony Black': 'ABP'
};
const KIA_TRIM_CODE = { Light: 'LT', 'Light Long Range': 'LR', Wind: 'WD', 'GT-Line': 'GL' };
const KIA_BASE_FEATURES = [
	'Dual 12.3-inch panoramic displays',
	'Highway Driving Assist',
	'Smart Cruise Control with Stop & Go',
	'Wireless Apple CarPlay and Android Auto',
	'Vehicle-to-Load (V2L) outlet'
];
const KIA_FEATURES = {
	Light: KIA_BASE_FEATURES,
	'Light Long Range': KIA_BASE_FEATURES,
	Wind: [
		'Heated and ventilated front seats',
		'Heated steering wheel',
		'Power liftgate',
		'Highway Driving Assist 2',
		'Vehicle-to-Load (V2L) outlet'
	],
	'GT-Line': [
		'Augmented-reality head-up display',
		'Meridian 14-speaker audio',
		'Remote Smart Parking Assist 2',
		'Power sunroof',
		'Highway Driving Assist 2'
	]
};
const KIA_ACCESSORIES = [
	{ code: 'CF', name: 'Carpeted floor mats', price: 210 },
	{ code: 'CM', name: 'Cargo mat', price: 125 },
	{ code: 'CN', name: 'Cargo net', price: 55 },
	{ code: 'WL', name: 'Wheel locks', price: 65 },
	{ code: 'MG', name: 'Mud guards', price: 130 }
];
function kiaDetail(v) {
	const rng = vinRng(v.vin);
	const installed = KIA_ACCESSORIES.filter(() => rng() < 0.4);
	const interiorCode = v.interiorColor
		? /Toffee/i.test(v.interiorColor)
			? 'TFE'
			: /Off-White/i.test(v.interiorColor)
				? 'OFW'
				: 'SBK'
		: null;
	return {
		vin: v.vin,
		make: 'Kia',
		source: { name: 'Kia vinInfo', endpoint: 'VIN detail', synthetic: true },
		fetchedAt: kiaRaw.capturedAt,
		pricing: {
			base: v.msrp - sum(installed),
			options: installed,
			optionsTitle: 'Installed options',
			msrp: v.msrp,
			advertised: v.pricing.advertised,
			advertisedLabel: 'Dealer price'
		},
		stats: [
			stat('performance', 'Horsepower', v.specs.horsepower, 'hp'),
			stat('range', 'EPA range', v.specs.rangeMiles, 'mi'),
			stat('range', 'Battery', v.trim === 'Light' ? '63.0' : '84.0', 'kWh'),
			stat('range', 'DC fast charge', '20', 'min', '10–80% at 350 kW')
		],
		features: [{ title: 'Headline features', items: KIA_FEATURES[v.trim] ?? KIA_BASE_FEATURES }],
		facts: [
			group(
				'Factory codes',
				fact(
					'Model code',
					`CV${v.modelYear % 10}${KIA_TRIM_CODE[v.trim] ?? 'XX'}${v.drivetrain === 'AWD' ? 'A' : 'R'}`
				),
				fact('Option package code', `P${1 + Math.floor(rng() * 3)}`),
				fact('Exterior color code', KIA_PAINT_CODE[v.exteriorColor]),
				fact('Interior color code', interiorCode)
			),
			group(
				'Specifications',
				fact('Body style', '4-door crossover SUV'),
				fact('Seating', '5 passengers')
			)
		].filter(Boolean),
		dealer: {
			address: v.dealer.address,
			city: v.dealer.city,
			state: v.dealer.state,
			zip: v.dealer.zip,
			phone: v.dealer.phone,
			websiteUrl: v.dealer.websiteUrl
		},
		notReported: ['MPGe']
	};
}

// Ford: `GET /vehicles/{vin}` adds the dealer street address, phone and website, option package names (no
// prices) and extra exterior/interior angles. Ford reports no interior color and no MPGe.
// Phone numbers use the reserved 555-01xx range: these dealers are real, the records are not.
const FORD_DEALER_DETAIL = {
	90404: {
		address: '1230 Santa Monica Blvd',
		phone: '(310) 555-0141',
		websiteUrl: 'https://www.santamonicaford.com',
		pa: 'F71026'
	},
	91601: {
		address: '5500 Lankershim Blvd',
		phone: '(818) 555-0172',
		websiteUrl: 'https://www.sunriseford.com',
		pa: 'F07519'
	},
	90045: {
		address: '5880 W Centinela Ave',
		phone: '(310) 555-0193',
		websiteUrl: 'https://www.airportmarinaford.com',
		pa: 'F04452'
	},
	91343: {
		address: '15505 Roscoe Blvd',
		phone: '(818) 555-0125',
		websiteUrl: 'https://www.galpin.com',
		pa: 'F06341'
	},
	91801: {
		address: '400 W Main St',
		phone: '(626) 555-0117',
		websiteUrl: 'https://www.wondriesford.com',
		pa: 'F02963'
	}
};
const MACHE_EQUIPMENT = {
	Select: {
		group: '100A',
		battery: 'Standard Range',
		kwh: '72.0',
		packages: [
			'Ford Co-Pilot360 Assist 2.0',
			'Heated front seats and steering wheel',
			'Ford Power-Up software updates'
		]
	},
	Premium: {
		group: '300A',
		battery: 'Extended Range',
		kwh: '91.0',
		packages: [
			'Extended Range Battery',
			'Comfort Package',
			'Fixed panoramic vista roof',
			'Bang & Olufsen Sound System'
		]
	},
	GT: {
		group: '400A',
		battery: 'Extended Range',
		kwh: '91.0',
		packages: [
			'Extended Range Battery',
			'GT Performance Upgrade',
			'MagneRide damping system',
			'Brembo front brake calipers'
		]
	},
	Rally: {
		group: '700A',
		battery: 'Extended Range',
		kwh: '91.0',
		packages: [
			'Extended Range Battery',
			'Rally suspension tuning',
			'Rally front and rear fascias',
			'19-inch wheels with all-terrain tires'
		]
	}
};
function fordDetail(v) {
	const rng = vinRng(v.vin);
	const d = FORD_DEALER_DETAIL[v.dealer.code];
	const paint = FORD_PAINT[v.exteriorColor];
	const eq = MACHE_EQUIPMENT[v.trim];
	const packages = eq.packages.filter((_, i) => i === 0 || rng() < 0.7);
	return {
		vin: v.vin,
		make: 'Ford',
		source: { name: 'Ford Inventory API', endpoint: 'GET /vehicles/{vin}', synthetic: true },
		fetchedAt: now,
		pricing: { msrp: v.msrp },
		stats: [
			stat('performance', 'Horsepower', v.specs.horsepower, 'hp'),
			stat('range', 'EPA range', v.specs.rangeMiles, 'mi'),
			stat('range', 'Battery', eq.kwh, 'kWh', eq.battery)
		].filter(Boolean),
		equipment: [
			{ title: `Equipment Group ${eq.group}`, items: packages.map((name) => ({ name })) }
		],
		facts: [
			group(
				'Factory codes',
				fact('Paint code', paint),
				fact('Equipment group', eq.group),
				fact('Dealer PA code', d.pa)
			)
		].filter(Boolean),
		dealer: {
			address: d.address,
			city: v.dealer.city,
			state: 'CA',
			zip: v.dealer.zip,
			phone: d.phone,
			websiteUrl: d.websiteUrl
		},
		media: {
			exterior: [
				{ url: fordImage(paint, 'EXT/1'), label: '3/4 front' },
				{ url: fordImage(paint, 'EXT/4'), label: 'Front' },
				{ url: fordImage(paint, 'EXT/2'), label: 'Rear 3/4' },
				{ url: fordImage(paint, 'EXT/5'), label: 'Profile' }
			],
			interior: [{ url: fordImage(paint, 'INT/1'), label: 'Interior' }]
		},
		notReported: ['Interior color', 'MPGe']
	};
}

// BMW: getInventoryByIdentifier adds production number, order type, days on lot, acceleration, efficiency,
// destination and itemized factory packages. Synthetic values in that response's shape.
const IX_SPECS = {
	xDrive45: { model: '21CF', zero60: '5.1', kwh: '94.8', mpge: [89, 92, 86] },
	xDrive50: { model: '21CF', zero60: '4.4', kwh: '105.2', mpge: [86, 86, 87] },
	xDrive60: { model: '21EF', zero60: '4.4', kwh: '109.1', mpge: [87, 88, 86] },
	M70: { model: '21GF', zero60: '3.6', kwh: '109.1', mpge: [80, 81, 78] }
};
const BMW_PAINT_CODE = {
	'Black Sapphire Metallic': '475',
	'Mineral White Metallic': 'A96',
	'Brooklyn Grey Metallic': 'C4P',
	'Dark Graphite Metallic': 'C3Z',
	'Phytonic Blue Metallic': 'C31',
	'Aventurine Red Metallic': 'C3G',
	'Frozen Deep Grey': '490'
};
const BMW_UPHOLSTERY_CODE = {
	'Black Sensatec': 'KHSW',
	'Mocha Sensafin': 'KHMO',
	'Castanea Natural Leather': 'ZACA',
	'Stone Grey Microfiber/Wool': 'ZFSN'
};
const BMW_PACKAGE_ITEMS = {
	'Sport Package': ['22-inch aerodynamic wheels', 'M Sport brakes', 'Sport seats'],
	'Luxury Package': ['Ventilated front seats', 'Front massage seats', 'Heated rear seats'],
	'Bowers & Wilkins Diamond Surround': ['30-speaker 4D audio', 'Diamond tweeter covers'],
	'Driving Assistance Professional': [
		'Highway Assistant hands-free driving',
		'Active Lane Change Assist',
		'Traffic Jam Assist'
	]
};
function bmwDetail(v) {
	const rng = vinRng(v.vin);
	const s = IX_SPECS[v.trim] ?? IX_SPECS.xDrive45;
	const stock = v.availability.status === 'IN_STOCK';
	return {
		vin: v.vin,
		make: 'BMW',
		source: { name: 'BMW getInventoryByIdentifier', endpoint: 'VIN detail', synthetic: true },
		fetchedAt: now,
		pricing: {
			base: v.msrp - (v.pricing.destination ?? 0) - sum(v.pricing.options),
			options: v.pricing.options,
			optionsTitle: 'Factory packages',
			destination: v.pricing.destination,
			msrp: v.msrp,
			advertised: v.pricing.advertised,
			advertisedLabel: 'Dealer price'
		},
		stats: [
			stat('performance', 'Horsepower', v.specs.horsepower, 'hp'),
			stat('performance', '0–60 mph', s.zero60, 's'),
			stat('range', 'EPA range', v.specs.rangeMiles, 'mi'),
			stat('range', 'MPGe', s.mpge[0], null, `${s.mpge[1]} city · ${s.mpge[2]} hwy`),
			stat('range', 'Battery', s.kwh, 'kWh', 'usable'),
			stat('range', 'DC fast charge', '195', 'kW', '10–80% in ~35 min')
		],
		equipment: v.pricing.options.map((o) => ({
			title: o.name,
			items: (BMW_PACKAGE_ITEMS[o.name] ?? []).map((name) => ({ name }))
		})),
		facts: [
			group(
				'Order details',
				fact('Production number', String(8100000 + Math.floor(rng() * 899999))),
				fact('Order type', stock ? 'Dealer stock' : 'Dealer order'),
				fact('Days on lot', v.upstreamDaysOnLot),
				fact(
					'Estimated delivery',
					!stock && v.availability.date ? longDate(v.availability.date) : null
				)
			),
			group(
				'Factory codes',
				fact('Model code', s.model),
				fact('Paint code', BMW_PAINT_CODE[v.exteriorColor]),
				fact('Upholstery code', BMW_UPHOLSTERY_CODE[v.interiorColor])
			)
		].filter(Boolean)
	};
}

// Chevrolet: the GM VIN endpoint adds dealer BAC, RPO paint/trim codes, installed options, warranty,
// capacities and categorized key features. Synthetic values in that response's shape.
const EQ_PAINT_CODE = {
	'Summit White': 'GAZ',
	'Mosaic Black Metallic': 'GB8',
	'Sterling Gray Metallic': 'GXD',
	'Riptide Blue Metallic': 'GJV',
	'Radiant Red Tintcoat': 'GNT',
	'Iridescent Pearl Tricoat': 'G1W'
};
const EQ_OPTION_CODE = { 'Convenience Package': 'PCJ', 'Sun and Wheel Package': 'PDJ' };
const EQ_BAC = { FELIX: '113024', COMMUNITY: '112697', MARTIN: '113570', RYDELL: '114215' };
function chevyDetail(v) {
	const awd = v.drivetrain === 'AWD';
	const rs = /RS/.test(v.trim);
	const options = v.pricing.options.map((o) => ({ ...o, code: EQ_OPTION_CODE[o.name] ?? null }));
	return {
		vin: v.vin,
		make: 'Chevrolet',
		source: { name: 'Chevrolet inventory', endpoint: 'VIN detail', synthetic: true },
		fetchedAt: now,
		pricing: {
			base: v.msrp - (v.pricing.destination ?? 0) - sum(options),
			options,
			optionsTitle: 'Installed options',
			destination: v.pricing.destination,
			msrp: v.msrp,
			advertised: v.pricing.advertised,
			advertisedLabel: 'Dealer price'
		},
		stats: [
			stat('performance', 'Horsepower', v.specs.horsepower, 'hp'),
			stat('range', 'EPA range', v.specs.rangeMiles, 'mi'),
			stat(
				'range',
				'MPGe',
				awd ? 107 : 116,
				null,
				awd ? '114 city · 99 hwy' : '125 city · 106 hwy'
			),
			stat('range', 'Battery', '85', 'kWh'),
			stat('range', 'DC fast charge', '150', 'kW', 'Up to 77 mi in 10 min')
		],
		features: [
			{
				title: 'Safety',
				items: ['Chevy Safety Assist', 'HD Surround Vision', 'Rear Cross Traffic Braking']
			},
			{
				title: 'Technology',
				items: [
					'17.7-inch diagonal touchscreen',
					'Google built-in',
					'Wireless Apple CarPlay and Android Auto'
				]
			},
			{
				title: 'Comfort',
				items:
					rs || v.trim === '2LT'
						? ['Heated front seats', 'Heated steering wheel', 'Hands-free power liftgate']
						: ['Heated front seats', 'Remote start', 'Dual-zone climate control']
			}
		],
		facts: [
			group(
				'Factory codes',
				fact('Model code', awd ? '1MD48' : '1MB48'),
				fact('Trim', v.trim),
				fact('RPO paint code', EQ_PAINT_CODE[v.exteriorColor]),
				fact('RPO trim code', rs ? 'H4V' : v.interiorColor === 'Jet Black/Gray' ? 'H2G' : 'H1T')
			),
			group(
				'Specifications',
				fact('Seating', '5 passengers'),
				fact('Cargo, max', '57.2 cu ft'),
				fact('Cargo, behind 2nd row', '26.4 cu ft')
			),
			group(
				'Warranty coverage',
				fact('EV propulsion battery', '8 yr / 100,000 mi'),
				fact('Bumper-to-bumper', '3 yr / 36,000 mi'),
				fact('Roadside assistance', '5 yr / 60,000 mi')
			)
		].filter(Boolean),
		dealer: { facts: [{ label: 'Dealer BAC', value: EQ_BAC[v.dealer.code] ?? '113000' }] }
	};
}

const DETAIL = {
	Hyundai: hyundaiDetail,
	Kia: kiaDetail,
	Ford: fordDetail,
	BMW: bmwDetail,
	Chevrolet: chevyDetail
};

// Per-VIN files live under the make's slug (`vin/{make}/{VIN}.json`, standing in for `/api/v1/vin/{make}/{vin}`).
// A vehicle-only share link carries no search, so each file also ships the listing exactly as the search
// returned it and when it was retrieved: the payload alone renders the Window Sticker.
await mkdir(OUT, { recursive: true });
const VIN_DIR = new URL('vin/', OUT);
await rm(VIN_DIR, { recursive: true, force: true });
for (const f of files) {
	// `detailRef`: opaque upstream reference a make may need for VIN detail (share links carry it as `ref`).
	// None of these sources needs one.
	const vehicles = f.vehicles.map((v) => ({ ...v, detailRef: null }));
	const body = {
		...f,
		vehicles,
		zip: '90210',
		radius: 25,
		center: { lat: CENTER.lat, lng: CENTER.lng },
		generatedAt: f.capturedAt
	};
	const name = f.modelKey.replace('/', '.') + '.json';
	await writeFile(new URL(name, OUT), JSON.stringify(body));
	const make = f.modelKey.split('/')[0];
	const dir = new URL(`${make}/`, VIN_DIR);
	await mkdir(dir, { recursive: true });
	for (const v of vehicles) {
		// A bare `?vin=` link finds its make through the WMI table, so every fixture VIN must resolve there.
		if (!candidateMakes(v.vin).includes(make))
			throw new Error(
				`vin-wmi.ts doesn't map ${v.vin.slice(0, 3)} to ${make} (fixture VIN ${v.vin})`
			);
		const detail = {
			...DETAIL[f.make](v),
			listing: v,
			snapshot: { retrievedAt: f.capturedAt, zip: '90210', radius: 25 }
		};
		await writeFile(new URL(`${v.vin}.json`, dir), JSON.stringify(detail));
	}
	console.log(name, vehicles.length, `vehicles + VIN detail in vin/${make}/`);
}

// Zero-result search: ZIP 00501 (Holtsville, NY) within 10 mi. Every bundled model answers
// with a complete, normal response and no vehicles; meta keeps each make's attribution and capabilities.
const EMPTY = { zip: '00501', radius: 10 };
const emptyCenter = geo[`search:${EMPTY.zip}`];
if (!emptyCenter)
	throw new Error(`dealer-geo.json has no search:${EMPTY.zip}; run scripts/geocode-dealers.mjs`);
const EMPTY_OUT = new URL(`../tests/fixtures/data/${EMPTY.zip}-${EMPTY.radius}/`, import.meta.url);
await rm(EMPTY_OUT, { recursive: true, force: true });
await mkdir(EMPTY_OUT, { recursive: true });
for (const f of files) {
	const meta = {
		...f.meta,
		complete: true,
		warnings: [],
		source: 'SYNTHETIC',
		marketTotal: f.meta.marketTotal == null ? null : 0,
		note: `Prototype zero-result response: no ${f.make} ${f.model} within ${EMPTY.radius} mi of ${EMPTY.zip}.`
	};
	const body = {
		...f,
		capturedAt: now,
		meta,
		vehicles: [],
		...EMPTY,
		center: { lat: emptyCenter.lat, lng: emptyCenter.lng },
		generatedAt: now
	};
	await writeFile(new URL(f.modelKey.replace('/', '.') + '.json', EMPTY_OUT), JSON.stringify(body));
}
console.log(`${EMPTY.zip}-${EMPTY.radius}/`, files.length, 'zero-result responses');

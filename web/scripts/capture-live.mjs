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

// One-off capture of live manufacturer inventory for the test fixtures.
// Hyundai BSI (IONIQ 5) and Kia (EV6) at ZIP 90210, 25 mi. Output is trimmed to the
// fields the fixture builder needs and written to scripts/raw/. Re-run manually only:
//   node scripts/capture-live.mjs
import { writeFile, mkdir } from 'node:fs/promises';

const UA =
	'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/142.0 Safari/537.36 EVFinderPrototype/0.1';
const ZIP = '90210';
const RADIUS = 25;
const OUT = new URL('./raw/', import.meta.url);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function hyundaiPage(year, dealers, page = 1) {
	const res = await fetch('https://papp-bsi-api.hyundaiusa.com/inventory/item/v2/search', {
		method: 'POST',
		headers: { 'User-Agent': UA, 'Content-Type': 'application/json' },
		body: JSON.stringify({
			zipCode: ZIP,
			distance: RADIUS,
			page,
			pageSize: 24,
			modelYear: [year],
			modelName: [{ code: '5004', trims: [] }],
			dealers,
			sort: { attributeName: 'distance', order: 'asc' }
		})
	});
	if (!res.ok) throw new Error(`Hyundai ${year} ${dealers} ${res.status}`);
	return res.json();
}

const pickHyundai = (v) => ({
	vin: v.vin,
	modelYear: v.modelYear,
	model: v.model,
	trim: v.trim,
	trimDisplayName: v.trimDisplayName,
	drivetrainName: v.drivetrainName,
	drivetrainDescription: v.drivetrainDescription,
	exteriorColor: v.exteriorColor,
	exteriorColorCode: v.exteriorColorCode,
	exteriorGenericColor: v.exteriorGenericColor,
	exteriorSwatch: v.bsiSwatchImages?.exterior?.[0] ?? null,
	interiorColor: v.interiorColor,
	interiorColorCode: v.interiorColorCode,
	interior: v.interior,
	msrp: v.msrp,
	dealerInternetPrice: v.dealerInternetPrice,
	freight: v.freights?.[0]?.price ?? null,
	addOns: (v.addOns ?? []).map((a) => ({
		code: a.accessoryCode,
		name: a.accessoryName,
		price: a.price
	})),
	inventoryStatusCode: v.inventoryStatusCode,
	plannedDeliveryDate: v.plannedDeliveryDate,
	createDate: v.createDate,
	dealerName: v.dealerName,
	dealerCode: v.dealerCode,
	dealerAddress: v.dealerAddress,
	distanceFromOrigin: v.distanceFromOrigin,
	dealerVDPURL: v.dealerVDPURL,
	exteriorImage: v.exteriorImage,
	bsiExteriorImage: v.bsiExteriorImage,
	bsiInteriorImage: v.bsiInteriorImage,
	horsepower: v.horsepower,
	cityMpg: v.cityMpg,
	highwayMpg: v.highwayMpg,
	epaEstAvgMpg: v.epaEstAvgMpg,
	electricRange: v.aem?.electricRange ?? null,
	seats: v.aem?.noOfSeats ?? null,
	features: (v.features ?? []).map((f) => f.text?.trim()).filter(Boolean),
	sapModelName: v.sapModelName
});

async function captureHyundai() {
	const plan = [
		[2027, 'CA393'],
		[2027, 'CA01S'],
		[2027, 'CA01O'],
		[2027, 'CA02K'],
		[2027, 'CA400'],
		[2027, 'CA335'],
		[2027, 'CA01P'],
		[2027, 'CA01M'],
		[2026, 'CA296'],
		[2026, 'CA323'],
		[2026, 'CA01R'],
		[2026, 'CA335']
	];
	const items = [];
	let dealerDirectory = [];
	for (const [year, dealer] of plan) {
		const json = await hyundaiPage(year, [dealer]);
		items.push(...json.data.items.map(pickHyundai));
		if (!dealerDirectory.length) {
			dealerDirectory = json.filters.filters
				.find((f) => f.filterTags === 'dealers')
				.options.map((o) => ({
					code: o.code,
					name: o.displayName,
					distance: o.distanceFromOrigin
				}));
		}
		console.log('hyundai', year, dealer, json.data.items.length, '/', json.data.total);
		await sleep(700);
	}
	// Market totals per year (unfiltered) for the fixture meta.
	const totals = {};
	for (const year of [2025, 2026, 2027]) {
		const json = await hyundaiPage(year, []);
		totals[year] = json.data.total;
		await sleep(700);
	}
	return {
		capturedAt: new Date().toISOString(),
		zip: ZIP,
		radius: RADIUS,
		totals,
		dealerDirectory,
		items
	};
}

async function captureKia() {
	const years = {};
	for (const year of [2025, 2026, 2027]) {
		const res = await fetch('https://www.kia.com/us/services/en/inventory/initial', {
			method: 'POST',
			headers: {
				'User-Agent': UA,
				'Content-Type': 'application/json',
				Origin: 'https://www.kia.com',
				Referer: `https://www.kia.com/us/en/inventory/result?zipCode=${ZIP}&seriesId=NAE&year=${year}`
			},
			body: JSON.stringify({
				series: 'NAE',
				year,
				zipCode: ZIP,
				status: ['DS', 'IT'],
				selectedRange: RADIUS,
				currentRange: RADIUS
			})
		});
		if (!res.ok) throw new Error(`Kia ${year} ${res.status}`);
		const json = await res.json();
		years[year] = {
			vehicleCount: json.vehicleCount,
			inventoryVehicleCount: json.inventoryVehicleCount,
			inTransitVehicleCount: json.inTransitVehicleCount,
			dealers: (json.filterSet?.dealers ?? []).map((d) => ({
				code: d.code,
				name: d.name,
				url: d.url,
				distance: d.distance,
				location: d.location,
				phone: d.phones?.find((p) => p.type === 'business')?.number ?? null
			})),
			vehicles: (json.inventoryVehicles ?? []).map((v) => ({
				vin: v.vin,
				year: v.year,
				model: v.model,
				trim: v.trim,
				edwTrim: v.edwTrim,
				msrp: v.msrp,
				dealerPrice: v.dealerPrice,
				status: v.status,
				extColor: v.extColor,
				intColor: v.intColor,
				drivetrain: v.drivetrain?.description ?? null,
				dealerCode: v.dealer?.code,
				dealerDistance: v.dealer?.distance,
				exteriorProfile: v.exteriorImages?.exteriorProfile ?? null,
				exterior360: v.exteriorImages?.exterior360 ?? null,
				packageList: v.packageList ?? null
			}))
		};
		console.log('kia', year, json.vehicleCount);
		await sleep(900);
	}
	return { capturedAt: new Date().toISOString(), zip: ZIP, radius: RADIUS, years };
}

await mkdir(OUT, { recursive: true });
const hyundai = await captureHyundai();
await writeFile(new URL('hyundai-ioniq-5-90210-25.json', OUT), JSON.stringify(hyundai, null, '\t'));
const kia = await captureKia();
await writeFile(new URL('kia-ev6-90210-25.json', OUT), JSON.stringify(kia, null, '\t'));
console.log('done');

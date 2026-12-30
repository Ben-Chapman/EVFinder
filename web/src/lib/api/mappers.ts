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

// Pure mappers from schema-generated API wire payloads to UI view models.
import type {
	ApiDealer,
	ApiInventoryResponse,
	ApiVehicle,
	ApiVinDetailResponse,
	CatalogLookup,
	CatalogModel,
	CatalogPhoto,
	CatalogResponse,
	DetailItem,
	DetailSection,
	InventoryMeta,
	Listing,
	MediaVariant,
	SearchOrigin,
	UiDealer,
	UiInventoryResponse,
	UiVehicle,
	UiVinDetail
} from './types.ts';
import { DETAIL_SECTION_ORDER } from './types.ts';

const COLOR_FAMILY_MAP: Readonly<Record<string, string>> = {
	BLACK: 'black',
	WHITE: 'white',
	GRAY: 'gray',
	SILVER: 'silver',
	BLUE: 'blue',
	RED: 'red',
	GREEN: 'green',
	BROWN: 'brown',
	ORANGE_YELLOW: 'other',
	OTHER: 'other'
};

export function safeHttpUrl(url: string | null | undefined): string | null {
	if (!url) return null;
	const trimmed = url.trim();
	if (!trimmed) return null;
	try {
		const parsed = new URL(trimmed);
		return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.toString() : null;
	} catch {
		return null;
	}
}

export function isPdfUrl(url: string | null | undefined): boolean {
	return Boolean(url && /\.pdf(?:$|[?#])/i.test(url));
}

export function vehicleDisclaimer(
	vehicle: Pick<UiVehicle, 'attribution'>,
	meta?: Pick<InventoryMeta, 'disclaimers'> | null
): string | undefined {
	const direct = vehicle.attribution?.disclaimer?.trim();
	if (direct) return direct;
	const joined = meta?.disclaimers
		?.map((entry) => entry.trim())
		.filter(Boolean)
		.join(' ');
	return joined || undefined;
}

export function vehicleDisclaimerSource(
	vehicle: Pick<UiVehicle, 'attribution'>,
	meta?: Pick<InventoryMeta, 'scopeLabel'> | null
): string | undefined {
	const direct = vehicle.attribution?.sourceLabel?.trim();
	if (direct) return `Source: ${direct}`;
	const scope = meta?.scopeLabel?.trim();
	return scope ? `Scope: ${scope}` : undefined;
}

export function mapColorFamily(family: ApiVehicle['exteriorColorFamily']): string | null {
	if (!family) return null;
	return COLOR_FAMILY_MAP[family] ?? 'other';
}

/** Sales channel: the manufacturer sells this vehicle itself (price, stock, and purchase wording). */
export function isDirect(vehicle: Pick<UiVehicle, 'seller'>): boolean {
	return vehicle.seller.type === 'MANUFACTURER_DIRECT';
}

/** Non-public staging site: never shown as an address, a Directions link, or a map pin. */
export function isHub(dealer: Pick<UiDealer, 'kind'>): boolean {
	return dealer.kind === 'HUB';
}

/** A customer can go there: real (non-synthetic), not a HUB, and has an address, city, or coordinates. */
export function isVisitableDealer(
	dealer: Pick<UiDealer, 'isSynthetic' | 'kind' | 'address' | 'city' | 'geo'>
): boolean {
	return (
		!dealer.isSynthetic && !isHub(dealer) && Boolean(dealer.address || dealer.city || dealer.geo)
	);
}

/** A map pin may be drawn for it: real, not a HUB, and geolocated. */
export function isPinnableDealer(dealer: Pick<UiDealer, 'isSynthetic' | 'kind' | 'geo'>): boolean {
	return !dealer.isSynthetic && !isHub(dealer) && dealer.geo != null;
}

/**
 * The vehicle sits at a site inside the search. Franchised dealers are already radius-filtered by
 * the API; direct sales count only when their site is pinnable and within `radius` miles.
 */
export function isLocalVehicle(
	vehicle: Pick<UiVehicle, 'seller' | 'dealer' | 'distanceMiles'>,
	radius: number
): boolean {
	if (!isDirect(vehicle)) return true;
	return (
		isPinnableDealer(vehicle.dealer) &&
		(vehicle.distanceMiles == null || vehicle.distanceMiles <= radius)
	);
}

/** Configuration-only listings carry no VIN. */
export function hasVin(vehicle: Pick<UiVehicle, 'vin'>): boolean {
	return Boolean(vehicle.vin);
}

/** "City, ST" for a real site's city; null when unknown. */
export function compactCityLabel(
	dealer: Pick<UiDealer, 'city' | 'state' | 'isSynthetic'>
): string | null {
	if (dealer.isSynthetic || !dealer.city) return null;
	return dealer.state ? `${dealer.city}, ${dealer.state}` : dealer.city;
}

/** "Located in City, ST" for a real site's city; null when unknown. Never "Ships from": cars may be in transit. */
export function locatedCityLabel(
	dealer: Pick<UiDealer, 'city' | 'state' | 'isSynthetic'>
): string | null {
	const city = compactCityLabel(dealer);
	return city ? `Located in ${city}` : null;
}

/** Human label for a site's role; `direct` picks the fallback wording for kind-less sites. */
export function dealerKindLabel(
	dealer: Pick<UiDealer, 'kind' | 'isSynthetic'>,
	direct: boolean
): string {
	switch (dealer.kind) {
		case 'STUDIO':
			return 'Studio';
		case 'DELIVERY_CENTER':
			return 'Delivery center';
		case 'SERVICE_CENTER':
			return 'Service center';
		case 'SHOWROOM':
			return 'Showroom';
		case 'HUB':
			return 'Delivery hub';
		default:
			return direct ? (dealer.isSynthetic ? 'Seller' : 'Delivery center') : 'Dealer';
	}
}

export function mapDealer(
	dealer: ApiDealer | null | undefined,
	fallbackCode: string | null,
	opts: { directMakeName?: string | null } = {}
): UiDealer {
	if (!dealer) {
		if (opts.directMakeName) {
			return {
				code: fallbackCode ?? 'direct',
				name: `${opts.directMakeName} Direct`,
				address: null,
				city: null,
				state: null,
				zip: null,
				phone: null,
				websiteUrl: null,
				geo: null,
				kind: null,
				isSynthetic: true
			};
		}
		return {
			code: fallbackCode ?? 'unknown',
			name: 'Dealer not listed',
			address: null,
			city: null,
			state: null,
			zip: null,
			phone: null,
			websiteUrl: null,
			geo: null,
			kind: null,
			isSynthetic: false
		};
	}
	const hasCoords =
		dealer.geo != null &&
		dealer.geo.lat != null &&
		dealer.geo.lon != null &&
		dealer.geo.precision !== 'NONE';
	return {
		code: dealer.code ?? fallbackCode ?? dealer.name,
		name: dealer.name,
		address: dealer.address ?? null,
		city: dealer.city ?? null,
		state: dealer.state ?? null,
		zip: dealer.zip ?? null,
		phone: dealer.phone ?? null,
		websiteUrl: dealer.websiteUrl ?? null,
		geo: hasCoords
			? {
					lat: dealer.geo.lat as number,
					lon: dealer.geo.lon as number,
					precision: dealer.geo.precision
				}
			: null,
		kind: dealer.kind ?? null,
		isSynthetic: false
	};
}

function mapMedia(media: ApiVehicle['media']): UiVehicle['media'] {
	const primary = media.primary ?? null;
	return {
		kind: primary?.kind ?? null,
		render: primary?.url ?? null,
		profile: primary?.profileUrl ?? null,
		renderVariants: primary?.variants ?? [],
		profileVariants: primary?.profileVariants ?? [],
		hotlinkOnly: media.hotlinkOnly,
		attribution: media.attribution ?? null
	};
}

export function mapVehicle(v: ApiVehicle, dealers: Record<string, ApiDealer>): UiVehicle {
	const dealer = mapDealer(v.dealerCode ? dealers[v.dealerCode] : null, v.dealerCode, {
		directMakeName: v.seller.type === 'MANUFACTURER_DIRECT' ? v.make : null
	});
	return {
		id: v.id ?? v.vin ?? '',
		vin: v.vin,
		make: v.make,
		makeSlug: v.makeSlug,
		model: v.model,
		modelSlug: v.modelSlug,
		modelKey: `${v.makeSlug}/${v.modelSlug}`,
		modelVariant: v.modelVariant,
		modelYear: v.modelYear,
		trim: v.trim,
		exteriorColor: v.exteriorColor,
		exteriorFamily: mapColorFamily(v.exteriorColorFamily),
		exteriorSwatch: v.exteriorSwatchHex ? { hex: v.exteriorSwatchHex } : null,
		interiorColor: v.interiorColor,
		interiorSwatch: v.interiorSwatchHex ?? null,
		drivetrain: v.drivetrain,
		drivetrainLabel: v.drivetrainLabel,
		msrp: v.msrp,
		pricing: v.pricing,
		availability: v.availability,
		seller: v.seller,
		dealerCode: v.dealerCode,
		dealer,
		distanceMiles: v.distanceMiles,
		upstreamDaysOnLot: v.upstreamDaysOnLot,
		links: v.links,
		media: mapMedia(v.media),
		attribution: v.attribution,
		detailRef: v.detailRef
	};
}

export function mapListing(listing: Listing, ref: string | null): UiVehicle {
	const dealer = mapDealer(listing.dealer, listing.dealerCode, {
		directMakeName: listing.seller.type === 'MANUFACTURER_DIRECT' ? listing.make : null
	});
	return {
		id: listing.id ?? listing.vin ?? '',
		vin: listing.vin,
		make: listing.make,
		makeSlug: listing.makeSlug,
		model: listing.model,
		modelSlug: listing.modelSlug,
		modelKey: `${listing.makeSlug}/${listing.modelSlug}`,
		modelVariant: listing.modelVariant,
		modelYear: listing.modelYear,
		trim: listing.trim,
		exteriorColor: listing.exteriorColor,
		exteriorFamily: mapColorFamily(listing.exteriorColorFamily),
		exteriorSwatch: listing.exteriorSwatchHex ? { hex: listing.exteriorSwatchHex } : null,
		interiorColor: listing.interiorColor,
		interiorSwatch: listing.interiorSwatchHex ?? null,
		drivetrain: listing.drivetrain,
		drivetrainLabel: listing.drivetrainLabel,
		msrp: listing.msrp,
		pricing: listing.pricing,
		availability: listing.availability,
		seller: listing.seller,
		dealerCode: listing.dealerCode,
		dealer,
		distanceMiles: null,
		upstreamDaysOnLot: listing.upstreamDaysOnLot,
		links: listing.links,
		media: mapMedia(listing.media),
		attribution: listing.attribution,
		detailRef: ref
	};
}

export function mapInventoryResponse(res: ApiInventoryResponse): UiInventoryResponse {
	const vehicles = res.vehicles.map((v) => mapVehicle(v, res.dealers));
	const rawOrigin = res.meta.origin ?? null;
	const origin: SearchOrigin | null =
		rawOrigin && Number.isFinite(rawOrigin.lat) && Number.isFinite(rawOrigin.lng)
			? { zip: rawOrigin.zip, lat: rawOrigin.lat, lng: rawOrigin.lng }
			: null;
	const coords: { lat: number; lon: number }[] = [];
	for (const d of Object.values(res.dealers)) {
		if (d.geo.lat != null && d.geo.lon != null && d.geo.precision !== 'NONE') {
			coords.push({ lat: d.geo.lat, lon: d.geo.lon });
		}
	}
	const dealerCenter =
		coords.length > 0
			? {
					lat: coords.reduce((s, c) => s + c.lat, 0) / coords.length,
					lon: coords.reduce((s, c) => s + c.lon, 0) / coords.length
				}
			: null;
	const center = origin ? { lat: origin.lat, lon: origin.lng } : dealerCenter;

	return {
		modelKey: `${res.query.make}/${res.query.model}`,
		make: res.query.make,
		model: res.query.model,
		zip: res.query.zip,
		radius: res.query.radius,
		origin,
		center,
		fetchedAt: res.meta.fetchedAt,
		meta: { ...res.meta, radiusApplied: res.meta.radiusApplied !== false },
		vehicles
	};
}

const VALID_SECTIONS = new Set<string>(DETAIL_SECTION_ORDER);

function parseNumberFromValue(value: string, pattern: RegExp): number | null {
	const match = pattern.exec(value);
	if (!match) return null;
	const n = Number(match[1].replace(/,/g, ''));
	return Number.isFinite(n) && n > 0 ? n : null;
}

export function mapVinDetailResponse(
	res: ApiVinDetailResponse,
	ref: string | null = null
): UiVinDetail {
	const listing = mapListing(res.listing, ref);
	const mergedLinks = {
		dealerVehiclePage: res.links.dealerVehiclePage ?? listing.links.dealerVehiclePage ?? null,
		windowSticker: res.links.windowSticker ?? listing.links.windowSticker ?? null,
		onlineSales: res.links.onlineSales ?? listing.links.onlineSales ?? null
	};
	listing.links = mergedLinks;

	const sections: Partial<Record<DetailSection, DetailItem[]>> = {};
	const cleanItems: DetailItem[] = [];
	let rangeMiles: number | null = null;
	let horsepower: number | null = null;

	for (const item of res.items) {
		const label = item.label.trim();
		const value = item.value.trim();
		if (!label || !value) continue;
		const section: DetailSection =
			item.section && VALID_SECTIONS.has(item.section) ? item.section : 'Specs & warranty';
		const normalized: DetailItem = { section, label, value };
		cleanItems.push(normalized);
		let list = sections[section];
		if (!list) {
			list = [];
			sections[section] = list;
		}
		list.push(normalized);

		const lowerLabel = label.toLowerCase();
		if (rangeMiles == null && lowerLabel.includes('range')) {
			rangeMiles = parseNumberFromValue(value, /(\d{2,4})\s*(?:mi|miles)\b/i);
		}
		if (horsepower == null && (lowerLabel.includes('horsepower') || lowerLabel === 'power')) {
			horsepower = parseNumberFromValue(value, /(\d{2,4})\s*hp\b/i);
		}
	}

	return {
		id: res.id ?? res.vin ?? listing.id,
		vin: res.vin,
		listing,
		retrievedAt: res.listing.retrievedAt,
		items: cleanItems,
		sections,
		links: mergedLinks,
		media: res.media ?? null,
		extracted: { rangeMiles, horsepower }
	};
}

export function mapCatalogResponse(res: CatalogResponse): CatalogLookup {
	const models: CatalogModel[] = [];
	const makeSlugs = new Set<string>();

	for (const make of res.makes) {
		makeSlugs.add(make.slug);
		const sortedModels = [...make.models].sort(
			(a, b) => Number(a.commercial) - Number(b.commercial)
		);
		for (const m of sortedModels) {
			const enabled = make.enabled && m.enabled;
			models.push({
				key: `${make.slug}/${m.slug}`,
				make: make.name,
				makeSlug: make.slug,
				brandColor: make.brandColor,
				model: m.displayName,
				modelSlug: m.slug,
				body: m.bodyStyle,
				years: m.supportedYears,
				lifecycle: m.lifecycle,
				commercial: m.commercial,
				photos: m.showcase,
				aliases: m.aliases,
				capabilities: m.capabilities,
				enabled,
				notice: m.notice ?? make.notice ?? null
			});
		}
	}

	const byKey: Record<string, CatalogModel> = Object.fromEntries(models.map((m) => [m.key, m]));
	const selectableModels = models.filter((m) => m.enabled);
	const configuredDefault = res.defaultModelKey ? byKey[res.defaultModelKey] : undefined;
	const defaultModelKey =
		configuredDefault?.enabled === true
			? configuredDefault.key
			: (selectableModels[0]?.key ?? null);

	return {
		modelYearWindow: res.modelYearWindow,
		mapStyles: {
			light: res.map?.styleLight ?? null,
			dark: res.map?.styleDark ?? null
		},
		makes: res.makes,
		models,
		selectableModels,
		byKey,
		makeSlugs,
		defaultModelKey,
		get: (key: string) => byKey[key],
		has: (key: string) => key in byKey,
		hasMake: (slug: string) => makeSlugs.has(slug)
	};
}

export type ResolvedVehicleImage =
	| { tier: 'upstream'; url: string; variants?: readonly MediaVariant[]; kind: 'RENDER' | 'PHOTO' }
	| { tier: 'catalog'; photo: CatalogPhoto }
	| { tier: 'fallback' };

const MEDIA_SLOT_WIDTHS: Readonly<Record<'thumb' | 'card' | 'hero', readonly [number, number]>> = {
	thumb: [480, 960],
	card: [640, 1280],
	hero: [960, 1600]
};

/** Pick 1x/2x URLs from server-normalized responsive media variants for a display slot. */
export function pickMediaSrcset(
	fallbackUrl: string,
	variants: readonly MediaVariant[] | undefined,
	slot: 'thumb' | 'card' | 'hero'
): { src: string; srcset: string | undefined } {
	if (!variants || variants.length === 0) {
		return { src: fallbackUrl, srcset: undefined };
	}
	const sorted = [...variants].sort((a, b) => a.width - b.width);
	const pickAtLeast = (target: number): MediaVariant =>
		sorted.find((v) => v.width >= target) ?? sorted[sorted.length - 1];
	const [w1x, w2x] = MEDIA_SLOT_WIDTHS[slot];
	const v1x = pickAtLeast(w1x);
	const v2x = pickAtLeast(w2x);
	return {
		src: v1x.url,
		srcset: v2x.url !== v1x.url ? `${v1x.url} 1x, ${v2x.url} 2x` : undefined
	};
}

/** Imagery priority: upstream VIN detail/record image → catalog photo → fallback. */
export function resolveVehicleImage(
	vehicle: Pick<UiVehicle, 'media' | 'trim' | 'exteriorColor' | 'modelKey'>,
	opts: {
		angle?: 'render' | 'profile';
		failedUrl?: string | null;
		detailUrl?: string | null;
		photos?: readonly CatalogPhoto[];
	} = {}
): ResolvedVehicleImage {
	const { angle = 'render', failedUrl = null, detailUrl = null, photos = [] } = opts;
	let upstreamUrl: string | null = null;
	let variants: readonly MediaVariant[] | undefined;

	if (detailUrl) {
		upstreamUrl = detailUrl;
	} else if (angle === 'profile') {
		if (vehicle.media.profile) {
			upstreamUrl = vehicle.media.profile;
			variants = vehicle.media.profileVariants;
		} else {
			upstreamUrl = vehicle.media.render;
			variants = vehicle.media.renderVariants;
		}
	} else if (vehicle.media.render) {
		upstreamUrl = vehicle.media.render;
		variants = vehicle.media.renderVariants;
	} else {
		upstreamUrl = vehicle.media.profile;
		variants = vehicle.media.profileVariants;
	}

	if (upstreamUrl && upstreamUrl !== failedUrl) {
		return {
			tier: 'upstream',
			url: upstreamUrl,
			variants,
			kind: vehicle.media.kind ?? 'RENDER'
		};
	}

	if (photos.length > 0) {
		let h = 0;
		for (const c of `${vehicle.trim ?? ''}${vehicle.exteriorColor ?? ''}`) {
			h = (h * 31 + c.charCodeAt(0)) >>> 0;
		}
		return { tier: 'catalog', photo: photos[h % photos.length] };
	}

	return { tier: 'fallback' };
}

export type MapFitTarget =
	| { kind: 'bounds'; sw: [number, number]; ne: [number, number]; maxZoom?: number }
	| { kind: 'center'; center: [number, number]; zoom: number };

/**
 * Map framing: fit all geolocated dealer pins PLUS the search origin;
 * with no geolocated dealers, frame the search-radius box centered on the origin.
 */
export function computeMapFitTarget(
	origin: Pick<SearchOrigin, 'lat' | 'lng'> | null,
	pins: readonly { lat: number; lon: number }[],
	radiusMi: number
): MapFitTarget {
	if (pins.length > 0) {
		let minLng = Infinity;
		let maxLng = -Infinity;
		let minLat = Infinity;
		let maxLat = -Infinity;
		const extend = (lng: number, lat: number) => {
			if (lng < minLng) minLng = lng;
			if (lng > maxLng) maxLng = lng;
			if (lat < minLat) minLat = lat;
			if (lat > maxLat) maxLat = lat;
		};
		if (origin) extend(origin.lng, origin.lat);
		for (const p of pins) extend(p.lon, p.lat);
		return { kind: 'bounds', sw: [minLng, minLat], ne: [maxLng, maxLat], maxZoom: 12 };
	}
	if (origin) {
		const dLat = radiusMi / 69.05;
		const cosLat = Math.max(0.1, Math.cos((origin.lat * Math.PI) / 180));
		const dLng = radiusMi / (69.17 * cosLat);
		return {
			kind: 'bounds',
			sw: [origin.lng - dLng, origin.lat - dLat],
			ne: [origin.lng + dLng, origin.lat + dLat]
		};
	}
	return { kind: 'center', center: [-98.5795, 39.8283], zoom: 4 };
}

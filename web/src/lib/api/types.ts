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

// View-model and domain types built directly over the schema-generated API contract.
import type {
	Attribution,
	Availability,
	CatalogCapabilities,
	CatalogMakeOut,
	CatalogModelOut,
	CatalogNotice,
	CatalogPhoto,
	CatalogResponse,
	ClientErrorAccepted,
	ClientErrorIn,
	Dealer,
	DetailItem,
	DetailMedia,
	ErrorBody,
	ErrorEnvelope,
	Geo,
	InventoryMeta,
	InventoryQuery,
	InventoryResponse,
	Links,
	Listing,
	MapConfig,
	Media,
	MediaPrimary,
	MediaVariant,
	Pricing,
	SearchOrigin,
	Seller,
	Vehicle,
	VersionResponse,
	VinDetailResponse,
	Warning,
	YearWindow
} from './schema.generated.ts';

export type {
	Attribution,
	Availability,
	CatalogCapabilities,
	CatalogMakeOut,
	CatalogModelOut,
	CatalogNotice,
	CatalogPhoto,
	CatalogResponse,
	ClientErrorAccepted,
	ClientErrorIn,
	Dealer as ApiDealer,
	DetailItem,
	DetailMedia,
	ErrorBody,
	ErrorEnvelope,
	Geo,
	InventoryMeta,
	InventoryQuery,
	InventoryResponse as ApiInventoryResponse,
	Links,
	Listing,
	MapConfig,
	Media,
	MediaPrimary,
	MediaVariant,
	Pricing,
	SearchOrigin,
	Seller,
	Vehicle as ApiVehicle,
	VersionResponse,
	VinDetailResponse as ApiVinDetailResponse,
	Warning,
	YearWindow
};

export type Drivetrain = Vehicle['drivetrain'];
export type AvailabilityStatus = Availability['status'];
export type Lifecycle = CatalogModelOut['lifecycle'];
export type GeoPrecision = Geo['precision'];
/** Direct-sales site role from the API; null/absent for franchised dealers. */
export type DealerKind = NonNullable<Dealer['kind']>;

export type View = 'table' | 'builds' | 'map' | 'dealers';
export type SortKey =
	'distance' | 'price' | 'savings' | 'stock' | 'year' | 'vehicle' | 'color' | 'drive' | 'dealer';
export type SortDir = 1 | -1;

export type DetailSection = NonNullable<DetailItem['section']>;

/** Fixed detail section order (single-column mobile order). */
export const DETAIL_SECTION_ORDER: readonly DetailSection[] = [
	'Pricing',
	'Performance',
	'Drivetrain & range',
	'Options & packages',
	'Order & production',
	'Logistics',
	'Specs & warranty',
	'Dealer'
];

/** Desktop two-column Window Sticker layout. */
export const DETAIL_RIGHT_SECTIONS: readonly DetailSection[] = [
	'Pricing',
	'Performance',
	'Drivetrain & range'
];
export const DETAIL_LEFT_SECTIONS: readonly DetailSection[] = [
	'Options & packages',
	'Order & production',
	'Logistics',
	'Specs & warranty',
	'Dealer'
];

export interface Swatch {
	hex: string;
	finish?: string | null;
	roof?: string | null;
}

export interface CatalogModel {
	key: string;
	make: string;
	makeSlug: string;
	brandColor: string;
	model: string;
	modelSlug: string;
	body: string;
	years: number[];
	lifecycle: Lifecycle;
	commercial: boolean;
	photos: CatalogPhoto[];
	aliases: string[];
	capabilities: CatalogCapabilities;
	enabled: boolean;
	notice: CatalogNotice | null;
}

export interface MapStyleUrls {
	light: string | null;
	dark: string | null;
}

export interface CatalogLookup {
	modelYearWindow: YearWindow;
	mapStyles: MapStyleUrls;
	makes: CatalogMakeOut[];
	models: CatalogModel[];
	selectableModels: CatalogModel[];
	/** Landing preselection: the configured default when selectable, else the first selectable model. */
	defaultModelKey: string | null;
	byKey: Readonly<Record<string, CatalogModel>>;
	makeSlugs: ReadonlySet<string>;
	get(key: string): CatalogModel | undefined;
	has(key: string): boolean;
	hasMake(makeSlug: string): boolean;
}

export interface UiDealer {
	code: string;
	name: string;
	address: string | null;
	city: string | null;
	state: string | null;
	zip: string | null;
	phone: string | null;
	websiteUrl: string | null;
	geo: { lat: number; lon: number; precision: GeoPrecision } | null;
	/** Direct-sales site role (Studio, Delivery Center, HUB, ...); null for franchised dealers. */
	kind?: DealerKind | null;
	/** True for the placeholder `{Make} Direct` built when a direct vehicle names no site. */
	isSynthetic?: boolean;
}

export interface UiVehicle {
	id: string;
	vin: string | null;
	make: string;
	makeSlug: string;
	model: string;
	modelSlug: string;
	modelKey: string;
	modelVariant: string | null;
	modelYear: number;
	trim: string | null;
	exteriorColor: string | null;
	exteriorFamily: string | null;
	exteriorSwatch: Swatch | null;
	interiorColor: string | null;
	interiorSwatch: string | null;
	drivetrain: Drivetrain;
	drivetrainLabel: string;
	msrp: number | null;
	pricing: Pricing;
	availability: Availability;
	seller: Seller;
	dealerCode: string | null;
	dealer: UiDealer;
	distanceMiles: number | null;
	upstreamDaysOnLot: number | null;
	links: Links;
	media: {
		kind: MediaPrimary['kind'] | null;
		render: string | null;
		profile: string | null;
		renderVariants?: readonly MediaVariant[];
		profileVariants?: readonly MediaVariant[];
		hotlinkOnly: boolean;
		attribution: string | null;
	};
	attribution: Attribution | null;
	detailRef: string | null;
}

export interface UiInventoryResponse {
	modelKey: string;
	make: string;
	model: string;
	zip: string;
	radius: number;
	origin: SearchOrigin | null;
	center: { lat: number; lon: number } | null;
	fetchedAt: string;
	meta: InventoryMeta;
	vehicles: UiVehicle[];
}

export interface UiVinDetail {
	id: string;
	vin: string | null;
	listing: UiVehicle;
	retrievedAt: string;
	items: DetailItem[];
	sections: Partial<Record<DetailSection, DetailItem[]>>;
	links: Links;
	media: DetailMedia | null;
	extracted: {
		rangeMiles: number | null;
		horsepower: number | null;
	};
}

export interface ApiErrorInfo {
	status: number;
	code: string;
	message: string;
	detail?: unknown;
	requestId?: string;
	retryable: boolean;
}

export type ModelLoad =
	| { state: 'loading' }
	| { state: 'ready'; response: UiInventoryResponse }
	| { state: 'disabled'; notice: CatalogNotice | null }
	| { state: 'error'; error: ApiErrorInfo };

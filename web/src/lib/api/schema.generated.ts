// AUTO-GENERATED from api/schema/api.schema.json — DO NOT EDIT.
// Run `npm run gen:types` (inside web/) to regenerate.

export interface Attribution {
	disclaimer?: string | null;
	sourceLabel?: string | null;
}

export interface Availability {
	date: string | null;
	label: string;
	status: "IN_STOCK" | "IN_TRANSIT" | "IN_PRODUCTION" | "UNKNOWN";
}

export interface CatalogCapabilities {
	directSales?: boolean;
	hasDealerVdp: boolean;
	hasDetail: boolean;
	hasWindowSticker: boolean;
	needsGeo: boolean;
}

export interface CatalogMakeOut {
	brandColor: string;
	enabled: boolean;
	models: CatalogModelOut[];
	name: string;
	notice?: CatalogNotice | null;
	slug: string;
}

export interface CatalogModelOut {
	aliases: string[];
	bodyStyle: string;
	capabilities: CatalogCapabilities;
	commercial: boolean;
	displayName: string;
	enabled: boolean;
	lifecycle: "active" | "winding-down";
	notice?: CatalogNotice | null;
	showcase: CatalogPhoto[];
	slug: string;
	supportedYears: number[];
}

export interface CatalogNotice {
	body: string;
	title: string;
	url?: string | null;
}

export interface CatalogPhoto {
	file: string;
	focus: string;
	zoom?: number | null;
}

export interface CatalogResponse {
	defaultModelKey?: string | null;
	makes: CatalogMakeOut[];
	map?: MapConfig | null;
	modelYearWindow: YearWindow;
}

export interface ClientErrorAccepted {
	status?: "OK";
}

export interface ClientErrorIn {
	appVersion: string;
	errorMessage: string;
	userAgent: string;
}

export interface Dealer {
	address?: string | null;
	city?: string | null;
	code?: string | null;
	geo: Geo;
	kind?: "DELIVERY_CENTER" | "STUDIO" | "SERVICE_CENTER" | "SHOWROOM" | "HUB" | null;
	name: string;
	phone?: string | null;
	state?: string | null;
	websiteUrl?: string | null;
	zip?: string | null;
}

export interface DetailItem {
	label: string;
	section?: "Pricing" | "Performance" | "Drivetrain & range" | "Options & packages" | "Order & production" | "Logistics" | "Specs & warranty" | "Dealer" | null;
	value: string;
}

export interface DetailMedia {
	angles?: string[] | null;
	hotlinkOnly: boolean;
	primary?: MediaPrimary | null;
}

export interface ErrorBody {
	code: string;
	detail?: unknown | null;
	message: string;
	requestId: string;
}

export interface ErrorEnvelope {
	error: ErrorBody;
}

export interface Geo {
	lat: number | null;
	lon: number | null;
	precision: "EXACT" | "ADDRESS" | "ZIP" | "CITY" | "NONE";
}

export interface InventoryMeta {
	complete: boolean;
	disclaimers?: string[];
	fetchedAt: string;
	origin?: SearchOrigin | null;
	radiusApplied?: boolean | null;
	returned: number;
	scopeLabel?: string | null;
	source: string;
	totalReported: number | null;
	totalsAllowed: boolean;
	unreportedFields: string[];
	warnings: Warning[];
	years: number[];
}

export interface InventoryQuery {
	make: string;
	model: string;
	radius: number;
	zip: string;
}

export interface InventoryResponse {
	dealers: Record<string, Dealer>;
	meta: InventoryMeta;
	query: InventoryQuery;
	vehicles: Vehicle[];
}

export interface Links {
	dealerVehiclePage?: string | null;
	onlineSales?: string | null;
	windowSticker?: string | null;
}

export interface Listing {
	attribution: Attribution | null;
	availability: Availability;
	dealer: Dealer | null;
	dealerCode: string | null;
	drivetrain: "AWD" | "RWD" | "FWD" | "4WD" | "UNKNOWN";
	drivetrainLabel: string;
	exteriorColor: string | null;
	exteriorColorFamily: "WHITE" | "BLACK" | "GRAY" | "SILVER" | "BLUE" | "RED" | "GREEN" | "BROWN" | "ORANGE_YELLOW" | "OTHER" | null;
	exteriorSwatchHex: string | null;
	id: string;
	interiorColor: string | null;
	interiorSwatchHex?: string | null;
	links: Links;
	make: string;
	makeSlug: string;
	media: Media;
	model: string;
	modelSlug: string;
	modelVariant: string | null;
	modelYear: number;
	msrp: number | null;
	pricing: Pricing;
	retrievedAt: string;
	seller: Seller;
	trim: string | null;
	upstreamDaysOnLot: number | null;
	vin: string | null;
}

export interface MapConfig {
	styleDark?: string | null;
	styleLight?: string | null;
}

export interface Media {
	attribution?: string | null;
	hotlinkOnly: boolean;
	primary?: MediaPrimary | null;
}

export interface MediaPrimary {
	kind: "RENDER" | "PHOTO";
	profileUrl?: string | null;
	profileVariants?: MediaVariant[] | null;
	url: string;
	variants?: MediaVariant[] | null;
}

export interface MediaVariant {
	url: string;
	width: number;
}

export interface Pricing {
	advertised: number | null;
}

export interface SearchOrigin {
	lat: number;
	lng: number;
	zip: string;
}

export interface Seller {
	type: "DEALER" | "MANUFACTURER_DIRECT";
}

export interface Vehicle {
	attribution: Attribution | null;
	availability: Availability;
	dealerCode: string | null;
	detailRef: string | null;
	distanceMiles: number | null;
	drivetrain: "AWD" | "RWD" | "FWD" | "4WD" | "UNKNOWN";
	drivetrainLabel: string;
	exteriorColor: string | null;
	exteriorColorFamily: "WHITE" | "BLACK" | "GRAY" | "SILVER" | "BLUE" | "RED" | "GREEN" | "BROWN" | "ORANGE_YELLOW" | "OTHER" | null;
	exteriorSwatchHex: string | null;
	id: string;
	interiorColor: string | null;
	interiorSwatchHex?: string | null;
	links: Links;
	make: string;
	makeSlug: string;
	media: Media;
	model: string;
	modelSlug: string;
	modelVariant: string | null;
	modelYear: number;
	msrp: number | null;
	pricing: Pricing;
	seller: Seller;
	trim: string | null;
	upstreamDaysOnLot: number | null;
	vin: string | null;
}

export interface VersionResponse {
	apiVersion: string;
}

export interface VinDetailResponse {
	id: string;
	items: DetailItem[];
	links: Links;
	listing: Listing;
	media?: DetailMedia | null;
	vin: string | null;
}

export interface Warning {
	code: string;
	message: string;
	params?: Record<string, unknown> | null;
}

export interface YearWindow {
	first: number;
	last: number;
}

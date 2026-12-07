// Canonical inventory record (REQUIREMENTS RES-001) plus prototype media/spec fields.

export type Drivetrain = 'AWD' | 'RWD' | 'FWD' | '4WD' | 'UNKNOWN';
export type AvailabilityStatus = 'IN_STOCK' | 'IN_TRANSIT' | 'IN_PRODUCTION' | 'UNKNOWN';
export type Finish = 'solid' | 'metallic' | 'pearl' | 'matte';
export type View = 'table' | 'builds' | 'map' | 'dealers';
/** Every sortable field: the rail's sort menu and the Compare table's column headers share these. */
export type SortKey = 'distance' | 'price' | 'savings' | 'stock' | 'year' | 'vehicle' | 'color' | 'drive' | 'dealer';
export type SortDir = 1 | -1;

export interface Swatch {
	hex: string;
	finish: Finish;
	/** Contrasting roof color for two-tone paints. */
	roof?: string | null;
}

export interface Dealer {
	code: string;
	name: string;
	address: string | null;
	city: string | null;
	state: string | null;
	zip: string | null;
	phone: string | null;
	websiteUrl: string | null;
	geo: { lat: number; lng: number; precision: 'ROOFTOP' | 'ZIP_CENTROID' } | null;
}

export interface Vehicle {
	vin: string;
	make: string;
	model: string;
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
	drivetrainLabel: string | null;
	msrp: number | null;
	pricing: { advertised: number | null; destination: number | null; options: { name: string; price: number }[] };
	availability: { status: AvailabilityStatus; label: string; date: string | null };
	seller: { type: 'DEALER' | 'MANUFACTURER_DIRECT' };
	dealer: Dealer;
	distanceMiles: number | null;
	upstreamDaysOnLot: number | null;
	links: { dealerVehiclePage?: string; windowSticker?: string; onlineSales?: string };
	media: { kind: 'studio' | 'photo'; render: string | null; profile: string | null; interior: string | null };
	specs: {
		source: 'LISTING' | 'MODEL';
		rangeMiles: number | null;
		horsepower: number | null;
		mpge: { city: number; highway: number; combined: number } | null;
		seats: number | null;
	};
	features: string[];
	attribution: { disclaimer?: string; sourceLabel?: string } | null;
	listedAt: string | null;
	synthetic?: boolean;
	/** Opaque upstream reference a make may need to fetch this VIN's detail; a share link carries it as `ref`
	 * (URL-008). Null when the VIN and make suffice. */
	detailRef: string | null;
}

export interface InventoryMeta {
	complete: boolean;
	warnings: string[];
	/** False when upstream terms forbid stating totals/aggregates (Ford, UPS-010). */
	totalsAllowed: boolean;
	missingFields: string[];
	source: 'LIVE_CAPTURE' | 'SYNTHETIC' | 'MIXED';
	sourceLabel?: string;
	disclaimer?: string;
	marketTotal: number | null;
	note?: string;
}

export interface InventoryResponse {
	modelKey: string;
	make: string;
	model: string;
	zip: string;
	radius: number;
	center: { lat: number; lng: number };
	generatedAt: string;
	meta: InventoryMeta;
	vehicles: Vehicle[];
}

/** Per-model load state in the results page. */
export type ModelLoad =
	| { state: 'loading' }
	| { state: 'ready'; response: InventoryResponse }
	| { state: 'unavailable'; reason: 'no-fixture' | 'no-snapshot' };

export interface DetailFact {
	label: string;
	value: string;
}
/** Headline number in the Window Sticker's open stat row, e.g. "318 mi" with a "129 city · 100 hwy" sub-line. */
export interface DetailStat {
	/** Sticker group: `performance` (power, acceleration) or `range` (range, efficiency, battery, charging),
	 * which renders with the listing's drivetrain as "Drivetrain & range". */
	kind: 'performance' | 'range';
	label: string;
	value: string;
	unit?: string;
	sub?: string;
}
export interface DetailItem {
	name: string;
	price?: number | null;
	code?: string | null;
}
export interface DetailImage {
	url: string;
	label: string;
}

/**
 * Per-VIN manufacturer detail (DET-001), normalized from each make's VIN endpoint. Makes return different
 * things, so every section is optional and rendered only when present; `notReported` names what a make
 * never returns, instead of empty placeholders.
 */
export interface VinDetail {
	vin: string;
	make: string;
	/** Upstream call this payload normalizes, e.g. Ford Inventory API `GET /vehicles/{vin}`. */
	source: { name: string; endpoint: string; synthetic: boolean };
	fetchedAt: string;
	pricing?: {
		base?: number | null;
		options?: DetailItem[];
		optionsTitle?: string;
		destination?: number | null;
		msrp?: number | null;
		advertised?: number | null;
		advertisedLabel?: string;
	};
	stats?: DetailStat[];
	equipment?: { title: string; items: DetailItem[] }[];
	features?: { title: string; items: string[] }[];
	facts?: { title: string; facts: DetailFact[] }[];
	/** Enriches the search row's dealer (Ford search rows have no street address, phone or website). */
	dealer?: Partial<Pick<Dealer, 'address' | 'city' | 'state' | 'zip' | 'phone' | 'websiteUrl'>> & { facts?: DetailFact[] };
	media?: { exterior?: DetailImage[]; interior?: DetailImage[] };
	notReported?: string[];
	/** The listing as the search returned it, so a vehicle-only share link renders without a search. */
	listing: Vehicle;
	/** When and where that listing was retrieved ("Updated 12 min ago" on a vehicle-only link). */
	snapshot: { retrievedAt: string; zip: string; radius: number };
}

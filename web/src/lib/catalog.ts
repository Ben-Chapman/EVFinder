// Wave 1 catalog (REQUIREMENTS Appendix A.1). Single source for the picker, routing, hero imagery
// and the image pipeline (scripts/build-images.ts imports this file). Erasable TypeScript only.

export type Lifecycle = 'active' | 'winding-down';

export interface ModelPhoto {
	/** Legacy hero source basename in app/public/hero_images (without .jpg). */
	file: string;
	/** object-position focal point for cover crops. */
	focus: string;
}

export interface CatalogModel {
	key: string;
	make: string;
	makeSlug: string;
	model: string;
	modelSlug: string;
	body: string;
	years: number[];
	lifecycle: Lifecycle;
	commercial: boolean;
	photos: ModelPhoto[];
	/** Bundled static fixtures (in every prototype snapshot) exist for this model. */
	fixture: boolean;
	/** Extra fuzzy-search tokens. */
	aliases: string[];
}

type Row = [
	modelSlug: string,
	model: string,
	body: string,
	years: number[],
	lifecycle?: Lifecycle,
	photos?: ModelPhoto[],
	aliases?: string[],
	commercial?: boolean
];

const p = (file: string, focus = '50% 60%'): ModelPhoto => ({ file, focus });
const Y = (a: number, b = a) => Array.from({ length: b - a + 1 }, (_, i) => a + i);

const MAKES: [make: string, makeSlug: string, rows: Row[]][] = [
	[
		'Audi',
		'audi',
		[
			['a6-sportback-etron', 'A6 Sportback e-tron®', 'Sedan', Y(2025, 2027)],
			['s6-sportback-etron', 'S6 Sportback e-tron®', 'Sedan', Y(2025, 2027)],
			['etron-gt', 'S e-tron® GT', 'Sedan', Y(2025, 2027), 'active', [p('2022-audi-etron-gt-1', '55% 62%')], ['etron gt']],
			['rs-etron-gt', 'RS e-tron® GT performance', 'Sedan', Y(2025, 2027), 'active', [p('2025-audi-rs-etron-gt-1')]],
			['q4-etron', 'Q4 e-tron®', 'SUV', Y(2025, 2026), 'winding-down', [p('2023-audi-q4-1')]],
			['q6-etron', 'Q6 e-tron®', 'SUV', Y(2025, 2027), 'active', [p('2025-audi-q6-etron-2', '52% 62%'), p('2025-audi-q6-etron-1')]],
			['q6-sportback-etron', 'Q6 Sportback e-tron®', 'SUV', Y(2025, 2027)],
			['sq6-etron', 'SQ6 e-tron®', 'SUV', Y(2025, 2027), 'active', [p('2025-audi-sq6-etron-1')]],
			['sq6-sportback-etron', 'SQ6 Sportback e-tron®', 'SUV', Y(2025, 2027)],
			['q8-etron', 'Q8 e-tron®', 'SUV', [2025], 'winding-down', [p('2024-audi-q8-1')]],
			['sq8-etron', 'SQ8 e-tron®', 'SUV', [2025], 'winding-down', [p('2024-audi-sq8-1')]]
		]
	],
	[
		'BMW',
		'bmw',
		[
			['i3', 'i3', 'Sedan', [2027], 'active', [], ['neue klasse']],
			['i4', 'i4', 'Sedan', Y(2025, 2027), 'active', [p('2023-bmw-i4-2', '48% 62%'), p('2023-bmw-i4-4')]],
			['i5', 'i5', 'Sedan', Y(2025, 2027), 'active', [p('2024-bmw-i5-1')]],
			['i7', 'i7', 'Sedan', Y(2025, 2027), 'active', [p('2023-bmw-i7-3')]],
			['ix', 'iX', 'SUV', Y(2025, 2027), 'active', [p('2023-bmw-ix-3', '50% 64%'), p('2023-bmw-ix-5', '58% 62%'), p('2023-bmw-ix-1', '48% 58%')]],
			['ix3', 'iX3', 'SUV', [2027], 'active', [], ['neue klasse']]
		]
	],
	[
		'Cadillac',
		'cadillac',
		[
			['escalade-iq', 'ESCALADE IQ', 'SUV', Y(2025, 2027), 'active', [p('2025-cadillac-escalade-iq-sport-1')]],
			['escalade-iql', 'ESCALADE IQL', 'SUV', Y(2026, 2027), 'active', [p('2026-cadillac-escalade-iql-1')]],
			['lyriq', 'LYRIQ', 'SUV', Y(2025, 2027), 'active', [p('2025-cadillac-lyriq-1', '50% 62%'), p('2025-cadillac-lyriq-2')]],
			['lyriq-v', 'LYRIQ-V', 'SUV', Y(2026, 2027), 'active', [p('2026-cadillac-lyriq-v-1')]],
			['optiq', 'OPTIQ', 'SUV', Y(2025, 2027), 'active', [p('2025-cadillac-optiq-1')]],
			['optiq-v', 'OPTIQ-V', 'SUV', Y(2026, 2027)],
			['vistiq', 'VISTIQ', 'SUV', Y(2026, 2027), 'active', [p('2026-cadillac-vistiq-1')]]
		]
	],
	[
		'Chevrolet',
		'chevrolet',
		[
			['blazer-ev', 'Blazer EV', 'SUV', Y(2025, 2027), 'active', [p('2024-chevrolet-blazer-ev-1')]],
			['bolt', 'Bolt', 'Hatchback', [2027]],
			['equinox-ev', 'Equinox EV', 'SUV', Y(2025, 2027), 'active', [p('2024-chevrolet-equinox-ev-2', '46% 62%'), p('2024-chevrolet-equinox-ev-1', '58% 62%')], ['equinox']],
			['silverado-ev', 'Silverado EV', 'Pickup', Y(2025, 2027), 'active', [p('2024-chevrolet-silverado-ev-1')]],
			['brightdrop-400', 'BrightDrop 400', 'Step van', [2025], 'winding-down', [], [], true],
			['brightdrop-600', 'BrightDrop 600', 'Step van', [2025], 'winding-down', [], [], true]
		]
	],
	[
		'Ford',
		'ford',
		[
			['mustang-mach-e', 'Mustang Mach-E®', 'SUV', [2026], 'active', [p('2021-mustang-mache-3', '55% 64%'), p('2021-mustang-mache-1', '50% 60%'), p('2021-mustang-mache-2', '60% 62%')], ['mach e', 'mache', 'mustang']],
			['e-transit', 'E-Transit™', 'Van', Y(2026, 2027), 'active', [], ['transit'], true]
		]
	],
	[
		'Genesis',
		'genesis',
		[
			['gv60', 'GV60', 'SUV', Y(2025, 2027), 'active', [p('2022-gv60-1', '58% 62%'), p('2022-gv60-2')], ['magma']],
			['electrified-gv70', 'Electrified GV70', 'SUV', Y(2025, 2027), 'active', [p('2023-g70ev-1')], ['gv70']]
		]
	],
	[
		'GMC',
		'gmc',
		[
			['hummer-ev-pickup', 'HUMMER EV Pickup', 'Pickup', Y(2025, 2027), 'active', [p('2025-gmc-hummer-ev-pickup-1')]],
			['hummer-ev-suv', 'HUMMER EV SUV', 'SUV', Y(2025, 2027), 'active', [p('2025-gmc-hummer-ev-suv-1')]],
			['sierra-ev', 'Sierra EV', 'Pickup', Y(2025, 2027), 'active', [p('2025-gmc-sierra-ev-denali-1')]]
		]
	],
	[
		'Hyundai',
		'hyundai',
		[
			['ioniq-5', 'IONIQ 5', 'SUV', Y(2025, 2027), 'active', [p('2023-ioniq5-2', '42% 74%'), p('2023-ioniq5-1', '46% 60%'), p('2023-ioniq5-4', '55% 62%'), p('2023-ioniq5-3', '55% 60%')], ['ioniq5', 'ioniq']],
			['ioniq-5n', 'IONIQ 5 N', 'SUV', Y(2025, 2027), 'active', [p('2025-hyundai-ioniq5n-1', '52% 64%'), p('2025-hyundai-ioniq5n-2')], ['ioniq5n', 'ioniq', 'n']],
			['ioniq-6', 'IONIQ 6', 'Sedan', [2025], 'winding-down', [p('2023-ioniq6-1')], ['ioniq6', 'ioniq']],
			['ioniq-9', 'IONIQ 9', 'SUV', Y(2026, 2027), 'active', [p('2026-hyundai-ioniq9-1', '46% 62%'), p('2026-hyundai-ioniq9-2')], ['ioniq9', 'ioniq']],
			['kona-ev', 'Kona Electric', 'SUV', [2025, 2027], 'active', [p('2023-kona-1')], ['kona']]
		]
	],
	[
		'Kia',
		'kia',
		[
			['ev3', 'EV3', 'SUV', [2027]],
			['ev6', 'EV6', 'SUV', Y(2025, 2027), 'active', [p('2023-ev6-3', '58% 64%'), p('2023-ev6-1', '55% 62%'), p('2023-ev6-2')], ['ev 6']],
			['ev9', 'EV9', 'SUV', Y(2025, 2027), 'active', [p('2024-kia-ev9-3', '45% 62%'), p('2024-kia-ev9-1')], ['ev 9']],
			['niro-ev', 'Niro EV', 'SUV', Y(2025, 2026), 'winding-down', [p('2023-niro-1')], ['niro']]
		]
	],
	[
		'Volkswagen',
		'volkswagen',
		[
			['id.4', 'ID.4', 'SUV', [2025], 'active', [p('2023-id4-1')], ['id4']],
			['id.buzz', 'ID. Buzz', 'Van', [2025], 'active', [p('2025-vw-id.buzz-3', '50% 64%'), p('2025-vw-id.buzz-1')], ['buzz', 'idbuzz']]
		]
	]
];

const FIXTURES: Record<string, true> = {
	'hyundai/ioniq-5': true,
	'kia/ev6': true,
	'ford/mustang-mach-e': true,
	'bmw/ix': true,
	'chevrolet/equinox-ev': true
};

export const CATALOG: CatalogModel[] = MAKES.flatMap(([make, makeSlug, rows]) =>
	rows
		.map(([modelSlug, model, body, years, lifecycle = 'active', photos = [], aliases = [], commercial = false]) => ({
			key: `${makeSlug}/${modelSlug}`,
			make,
			makeSlug,
			model,
			modelSlug,
			body,
			years,
			lifecycle,
			commercial,
			photos,
			fixture: FIXTURES[`${makeSlug}/${modelSlug}`] === true,
			aliases
		}))
		// Commercial models are grouped after passenger models (CAT-002).
		.sort((a, b) => Number(a.commercial) - Number(b.commercial))
);

export const BY_KEY: Record<string, CatalogModel> = Object.fromEntries(CATALOG.map((m) => [m.key, m]));
export const FIXTURE_KEYS = CATALOG.filter((m) => m.fixture).map((m) => m.key);
export const DEFAULT_MODELS = ['hyundai/ioniq-5'];
export const DEFAULT_ZIP = '90210';
export const DEFAULT_RADIUS = 25;
export const MAX_RADIUS = 250;
export const RADII = [10, 25, 50, 100, MAX_RADIUS] as const;
export const MAX_MODELS = 5;
export const fullName = (m: Pick<CatalogModel, 'make' | 'model'>) => `${m.make} ${m.model}`;
/** Display name without trademark glyphs, for compact UI. */
export const plainName = (name: string) => name.replace(/[®™]/g, '');

/** Responsive webp rendition of a model photo produced by scripts/build-images.ts. */
export const photoSrc = (photo: ModelPhoto, width: 480 | 960 | 1600) => `/img/models/${photo.file}-${width}.webp`;
export const photoSrcset = (photo: ModelPhoto) =>
	`${photoSrc(photo, 480)} 480w, ${photoSrc(photo, 960)} 960w, ${photoSrc(photo, 1600)} 1600w`;

/** Fuzzy match: every query token must prefix-match some haystack token, or appear as a substring. */
export function searchCatalog(query: string): CatalogModel[] {
	const q = query.toLowerCase().replace(/[®™]/g, '').trim();
	if (!q) return CATALOG;
	const tokens = q.split(/\s+/);
	const scored: [number, CatalogModel][] = [];
	for (const m of CATALOG) {
		const hay = `${m.make} ${plainName(m.model)} ${m.modelSlug.replace(/[-.]/g, ' ')} ${m.aliases.join(' ')} ${m.body}`.toLowerCase();
		const compact = hay.replace(/[\s.-]/g, '');
		let score = 0;
		let ok = true;
		for (const t of tokens) {
			const tc = t.replace(/[\s.-]/g, '');
			if (hay.split(/\s+/).some((w) => w.startsWith(t))) score += 3;
			else if (hay.includes(t)) score += 2;
			else if (compact.includes(tc)) score += 1;
			else {
				ok = false;
				break;
			}
		}
		if (ok) scored.push([score + (m.fixture ? 0.5 : 0), m]);
	}
	return scored.sort((a, b) => b[0] - a[0]).map(([, m]) => m);
}

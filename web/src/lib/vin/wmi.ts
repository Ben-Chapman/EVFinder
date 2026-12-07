// VIN → candidate makes for bare `/search?vin=…` links without `make` (URL-008).
// The WMI (first 3 characters) identifies the manufacturer, but plants can build multiple brands
// (e.g. 5XY builds Kia and Hyundai), so each WMI maps to an ordered list of candidate make slugs.

export type WmiTable = Readonly<Record<string, readonly string[]>>;

/** Seed WMI table (URL-008), most likely make first per WMI. */
export const WMI_TABLE: WmiTable = Object.freeze({
	// Hyundai: Korea (KM8 SUVs, KMH cars), Alabama (5NM, 5NP), Metaplant America Georgia (7YA)
	KM8: ['hyundai'],
	KMH: ['hyundai'],
	'5NM': ['hyundai'],
	'5NP': ['hyundai'],
	'7YA': ['hyundai'],
	// Kia: Korea (KNA, KNC, KND), West Point Georgia (5XY, shared with Hyundai)
	KNA: ['kia'],
	KNC: ['kia'],
	KND: ['kia'],
	'5XY': ['kia', 'hyundai'],
	// Ford: USA (1FM SUVs, 1FT trucks), Mexico (3FM)
	'1FM': ['ford'],
	'1FT': ['ford'],
	'3FM': ['ford'],
	// BMW: Germany (WBA, WBY, WB5), Spartanburg (5UX)
	WBA: ['bmw'],
	WBY: ['bmw'],
	WB5: ['bmw'],
	'5UX': ['bmw'],
	// Chevrolet: USA (1G1 cars, 1GC trucks, 1GN SUVs), Mexico (3GN)
	'1G1': ['chevrolet'],
	'1GC': ['chevrolet'],
	'1GN': ['chevrolet'],
	'3GN': ['chevrolet']
});

/** Normalize a VIN string: trim surrounding whitespace and uppercase (URL-008). */
export const normalizeVin = (vin: string): string => vin.trim().toUpperCase();

/** 17 characters, digits and letters excluding I, O and Q (ISO 3779; accepts lowercase per URL-008). */
export const isVin = (vin: string): boolean => /^[A-HJ-NPR-Z0-9]{17}$/.test(normalizeVin(vin));

/** Ordered candidate make slugs for a VIN; empty for malformed VINs or unmapped WMIs. */
export function candidateMakes(vin: string, table: WmiTable = WMI_TABLE): readonly string[] {
	const norm = normalizeVin(vin);
	if (!/^[A-HJ-NPR-Z0-9]{17}$/.test(norm)) return [];
	return table[norm.slice(0, 3)] ?? [];
}

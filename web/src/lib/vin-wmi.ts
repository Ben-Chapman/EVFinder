// VIN → candidate makes, for a bare `/search?vin=…` link that names no make (URL-008). The WMI (first three
// characters) identifies the manufacturer, but plants can build more than one brand: Kia's Georgia plant
// (5XY) has also built Hyundais. So each WMI lists its candidate makes in the order to ask.

/** Make slugs as in model keys (`hyundai/ioniq-5` → `hyundai`), most likely first. */
const WMI: Record<string, readonly string[]> = {
	// Hyundai: Korea (KM8 SUVs, KMH cars), Alabama (5NM, 5NP), Metaplant America, Georgia (7YA)
	KM8: ['hyundai'],
	KMH: ['hyundai'],
	'5NM': ['hyundai'],
	'5NP': ['hyundai'],
	'7YA': ['hyundai'],
	// Kia: Korea (KNA, KNC, KND), West Point, Georgia (5XY, shared with Hyundai models built there)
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
};

/** 17 characters, digits and capital letters except I, O and Q (ISO 3779). */
export const isVin = (vin: string) => /^[A-HJ-NPR-Z0-9]{17}$/.test(vin);

/** Makes to ask for this VIN, in order; empty for a malformed VIN or a WMI no supported make uses. */
export const candidateMakes = (vin: string): readonly string[] => (isVin(vin) ? (WMI[vin.slice(0, 3)] ?? []) : []);

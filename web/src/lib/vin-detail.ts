// Per-VIN manufacturer detail (DET-001). Opening a vehicle issues its own GET to the make's VIN endpoint,
// standing in for `/api/v1/vin/{make}/{vin}`; each call simulates the upstream round trip, repeats come from
// the cache.
import { SNAPSHOT_RADIUS, SNAPSHOT_ZIP, simulateUpstreamDelay } from './inventory';
import type { VinDetail } from './types';
import { candidateMakes } from './vin-wmi';

const VIN_LATENCY = 180;
const inflight = new Map<string, Promise<VinDetail | null>>();
const ready = new Map<string, VinDetail>();

/** Detail already fetched this session, read synchronously so reopening a vehicle never flashes a loader. */
export const cachedVinDetail = (vin: string): VinDetail | null => ready.get(vin) ?? null;

/** One make's VIN endpoint. Null when that make doesn't list the VIN. */
async function fetchDetail(make: string, vin: string, ref: string | null): Promise<VinDetail | null> {
	const url = `/data/${SNAPSHOT_ZIP}-${SNAPSHOT_RADIUS}/vin/${make}/${vin}.json${ref ? `?ref=${encodeURIComponent(ref)}` : ''}`;
	const [res] = await Promise.all([fetch(url), simulateUpstreamDelay(VIN_LATENCY)]);
	if (res.status === 404) return null;
	if (!res.ok) throw new Error(`VIN detail request failed (${res.status})`);
	// A static host's SPA fallback answers unknown paths with the app's HTML: that is a miss too.
	if (!res.headers.get('content-type')?.includes('json')) return null;
	return res.json();
}

/**
 * Detail for a VIN from `make` when known (a search row, or a share link's `make`), otherwise from the VIN's
 * WMI candidate makes, asked in order (URL-008). Resolves null when no make lists it; an unknown WMI makes no
 * request at all. Rejects only on a failed request, so the sticker can offer a retry.
 */
export function loadVinDetail(vin: string, { make, ref }: { make: string | null; ref: string | null }): Promise<VinDetail | null> {
	const found = ready.get(vin);
	if (found) return Promise.resolve(found);
	// Misses are cached per make asked, so a wrong `make` in a link can't hide the VIN from its real make.
	const key = `${make ?? '*'}:${vin}`;
	let hit = inflight.get(key);
	if (!hit) {
		hit = (async () => {
			for (const m of make ? [make] : candidateMakes(vin)) {
				const detail = await fetchDetail(m, vin, ref);
				if (detail) {
					ready.set(vin, detail);
					return detail;
				}
			}
			return null;
		})();
		hit.catch(() => inflight.delete(key));
		inflight.set(key, hit);
	}
	return hit;
}

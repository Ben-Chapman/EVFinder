// Prototype inventory source: static canonical fixtures per snapshot (search ZIP + radius), served from /data.
// First load of each model simulates staggered upstream arrival; repeats are served from cache.
import type { InventoryResponse } from './types';

/** Bundled snapshots: search ZIP → the radius its fixtures answer. 00501 finds no stock in range (RES-007).
 *  A Map, not a Record: it's looked up by the URL's unvalidated `zip`. */
export const SNAPSHOTS: ReadonlyMap<string, number> = new Map([
	['90210', 25],
	['00501', 10]
]);
/** The stocked snapshot: coverage fixes and per-VIN detail point here. */
export const SNAPSHOT_ZIP = '90210';
export const SNAPSHOT_RADIUS = 25;

/** Simulated per-make upstream latency (ms) so results visibly arrive progressively. */
const LATENCY: Record<string, number> = { hyundai: 220, chevrolet: 340, kia: 430, bmw: 520, ford: 640 };

const cache = new Map<string, Promise<InventoryResponse>>();
const pendingSleeps = new Set<() => void>();
let skipLatency = false;
/** Simulated upstream round trip; shared by inventory searches and per-VIN detail. */
export function simulateUpstreamDelay(ms: number): Promise<void> {
	if (skipLatency) return Promise.resolve();
	const { promise, resolve } = Promise.withResolvers<void>();
	const done = () => {
		clearTimeout(timer);
		pendingSleeps.delete(done);
		resolve();
	};
	const timer = setTimeout(done, ms);
	pendingSleeps.add(done);
	return promise;
}

/** Resolve every in-flight simulated delay now and disable the simulation for this session. */
export function skipSimulatedLatency() {
	skipLatency = true;
	for (const done of [...pendingSleeps]) done();
}

/** One model's response from the snapshot for `zip` (`radius` from SNAPSHOTS). */
export function loadInventory(key: string, zip: string, radius: number): Promise<InventoryResponse> {
	const id = `${zip}-${radius}/${key.replace('/', '.')}`;
	let hit = cache.get(id);
	if (!hit) {
		hit = (async () => {
			const [res] = await Promise.all([fetch(`/data/${id}.json`), simulateUpstreamDelay(LATENCY[key.split('/')[0]] ?? 300)]);
			if (!res.ok) throw new Error(`Inventory snapshot missing for ${key} at ${zip}`);
			return (await res.json()) as InventoryResponse;
		})();
		hit.catch(() => cache.delete(id));
		cache.set(id, hit);
	}
	return hit;
}

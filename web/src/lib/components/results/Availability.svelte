<script lang="ts">
	import { isDirect } from '#lib/api/mappers.ts';
	import type { UiVehicle } from '#lib/api/types.ts';
	import { shortDate } from '#lib/format/format.ts';
	import { STATUS_LABEL } from '#lib/state/results.svelte.ts';
	import StatusIcon from '../ui/StatusIcon.svelte';

	let { vehicle, detailed = false }: { vehicle: UiVehicle; detailed?: boolean } = $props();
	const a = $derived(vehicle.availability);
	const compactLabel = $derived(
		isDirect(vehicle) && a.status === 'IN_STOCK' ? 'In stock' : STATUS_LABEL[a.status]
	);
</script>

<span
	class="inline-flex items-center gap-1.5 {detailed ? 'min-w-0' : 'shrink-0 whitespace-nowrap'}"
	title={a.label}
>
	<StatusIcon status={a.status} size={13} />
	<span class={detailed ? 'truncate' : ''}>
		<span class={a.status === 'IN_STOCK' ? 'font-semibold text-ink' : ''}>
			{detailed ? a.label : compactLabel}
		</span>{#if a.date}<span class="num text-ink-3">
				{` · ${detailed ? `ETA ${shortDate(a.date)}` : shortDate(a.date)}`}
			</span>{/if}
	</span>
</span>

<script lang="ts">
	import { shortDate } from '#lib/format.ts';
	import { STATUS_LABEL } from '#lib/results.svelte.ts';
	import type { Vehicle } from '#lib/types.ts';
	import StatusIcon from '../ui/StatusIcon.svelte';

	let { vehicle, detailed = false }: { vehicle: Vehicle; detailed?: boolean } = $props();
	const a = $derived(vehicle.availability);
</script>

<span
	class="inline-flex items-center gap-1.5 {detailed ? 'min-w-0' : 'shrink-0 whitespace-nowrap'}"
	title={a.label}
>
	<StatusIcon status={a.status} size={13} />
	<span class={detailed ? 'truncate' : ''}>
		<span class={a.status === 'IN_STOCK' ? 'font-semibold text-ink' : ''}>{detailed ? a.label : STATUS_LABEL[a.status]}</span>{#if a.date}<span class="num text-ink-3">{` · ${detailed ? `ETA ${shortDate(a.date)}` : shortDate(a.date)}`}</span>{/if}
	</span>
</span>

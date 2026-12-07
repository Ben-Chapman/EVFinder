<script lang="ts">
	import { Popover } from 'bits-ui';
	import Info from '@lucide/svelte/icons/info';

	// Upstream-mandated pricing disclaimer (e.g. Ford: shown next to every MSRP, UPS-010).
	let { text, source, label = 'Pricing disclaimer' }: { text: string; source?: string; label?: string } = $props();
</script>

<Popover.Root>
	<Popover.Trigger
		class="hit relative inline-grid size-6 place-items-center rounded-full text-ink-3 hover:text-ink"
		aria-label={label}
		onclick={(e) => e.stopPropagation()}
	>
		<Info size={15} strokeWidth={2} />
	</Popover.Trigger>
	<Popover.Portal>
		<Popover.Content
			side="top"
			sideOffset={6}
			collisionPadding={12}
			class="z-[80] w-[min(300px,calc(100vw-24px))] rounded-[8px] border border-line bg-raised p-3 text-[0.8125rem] leading-snug text-ink-2 shadow-lift"
		>
			<p>{text}</p>
			{#if source}<p class="label-micro mt-2">{source}</p>{/if}
		</Popover.Content>
	</Popover.Portal>
</Popover.Root>


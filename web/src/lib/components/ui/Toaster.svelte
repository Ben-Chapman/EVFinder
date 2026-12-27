<script lang="ts">
	import Check from '@lucide/svelte/icons/check';
	import { fly } from 'svelte/transition';
	import { toasts } from '#lib/state/ui.svelte.ts';
</script>

<div
	class="pointer-events-none fixed inset-x-0 top-3 z-[100] flex flex-col items-center gap-2 px-3"
	aria-live="polite"
	role="status"
>
	{#each toasts.items as t (t.id)}
		<div
			transition:fly={{ y: -12, duration: 180 }}
			class="pointer-events-auto flex max-w-[min(92vw,420px)] items-center gap-2 rounded-[8px] border border-line bg-raised px-3.5 py-2.5 text-[0.875rem] font-medium text-ink shadow-lift"
		>
			<span class="grid size-5 place-items-center rounded-full bg-volt text-volt-on">
				<Check size={13} strokeWidth={3} />
			</span>
			<span class="num">{t.text}</span>
		</div>
	{/each}
</div>

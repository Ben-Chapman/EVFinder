<script lang="ts">
	import Moon from '@lucide/svelte/icons/moon';
	import Sun from '@lucide/svelte/icons/sun';
	import { theme } from '#lib/state/ui.svelte.ts';

	let { onPhoto = false, class: klass = '' }: { onPhoto?: boolean; class?: string } = $props();
	const next = $derived(theme.current === 'dark' ? 'light' : 'dark');
</script>

<!-- The icon follows [data-theme] in CSS, so the prerendered landing shows the right one before hydration. -->
<button
	type="button"
	class="grid size-11 place-items-center rounded-md border border-transparent transition-colors {onPhoto
		? 'text-white drop-shadow-[0_1px_2px_rgb(0_0_0_/_0.85)] drop-shadow-[0_2px_8px_rgb(0_0_0_/_0.65)] hover:border-white/20 hover:bg-black/25 hover:text-white'
		: 'text-ink-2 hover:border-line hover:bg-surface-2 hover:text-ink'} {klass}"
	aria-label="Switch to {next} theme"
	title="Switch to {next} theme"
	onclick={() => theme.toggle()}
>
	<Sun size={19} strokeWidth={onPhoto ? 2 : 1.75} class="hidden dark:block" />
	<Moon size={19} strokeWidth={onPhoto ? 2 : 1.75} class="dark:hidden" />
</button>

<script lang="ts">
	import Pencil from '@lucide/svelte/icons/pencil';
	import Star from '@lucide/svelte/icons/star';
	import { catalog } from '#lib/state/catalog.svelte.ts';
	import { useResults } from '#lib/state/results.svelte.ts';
	import { shortlist } from '#lib/state/ui.svelte.ts';
	import { plainName } from '#lib/url/codec.ts';
	import Logo from '../ui/Logo.svelte';
	import ThemeToggle from '../ui/ThemeToggle.svelte';
	import EditSearch from './EditSearch.svelte';

	// 52px sticky summary: one tap reopens models / ZIP / radius; the Comparator stays reachable here even
	// after its floating bar is dismissed.
	const results = useResults();
	const models = $derived(results.query.models);
	const names = $derived(models.map((k) => plainName(catalog.get(k)?.model ?? k)));
	const starred = $derived(shortlist.vehicles.length);
</script>

<header
	class="summary-bar sticky top-0 z-40 h-[52px] border-b border-line bg-bg/92 backdrop-blur-md"
>
	<div
		class="summary-bar-inner mx-auto flex h-full max-w-[1920px] items-center gap-1.5 px-2 md:gap-4 md:px-6 lg:px-3 xl:px-4"
	>
		<a
			href="/"
			class="summary-bar-logo grid h-11 shrink-0 place-items-center rounded-md px-1.5"
			aria-label="The EVFinder home"
		>
			<Logo compact class="md:hidden" />
			<Logo class="max-md:hidden" />
		</a>
		<button
			type="button"
			class="summary-bar-edit group flex h-11 min-w-0 flex-1 items-center gap-2.5 rounded-[8px] px-2.5 text-left shadow-[inset_0_0_0_1px_var(--line-strong)] hover:bg-surface md:max-w-[760px] md:flex-none md:pl-2"
			onclick={() => (results.editSearch = 'sheet')}
			aria-label="Edit search: {names.join(', ')}, ZIP {results.query.zip}, {results.query
				.radius} miles"
		>
			<!-- ≥768px: one chip per vehicle. Phones: compact "IONIQ 5, EV6 +1". -->
			<span class="flex min-w-0 items-center gap-1.5 overflow-hidden max-md:hidden">
				{#each models as k, i (k)}<span class="model-chip">{names[i]}</span>{/each}
			</span>
			<span class="min-w-0 truncate text-[0.9375rem] leading-tight font-semibold md:hidden">
				{names.slice(0, 2).join(', ')}{#if names.length > 2}<span class="num text-ink-3">
						{` +${names.length - 2}`}
					</span>{/if}
			</span>
			<!-- With the Comparator button beside it, small phones keep the model names readable over the radius. -->
			<span
				class="num ml-auto shrink-0 text-[0.8125rem] font-semibold whitespace-nowrap text-ink-2"
			>
				{results.query.zip}<span class={starred ? 'max-[399px]:hidden' : ''}>
					<span class="text-ink-3">&nbsp;·&nbsp;</span>{results.query.radius} mi
				</span>
			</span>
			<Pencil
				size={14}
				class="shrink-0 text-ink-3 group-hover:text-ink {starred ? 'max-[399px]:hidden' : ''}"
			/>
		</button>
		{#if starred}
			<button
				type="button"
				class="summary-bar-comp ml-auto inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-md px-2.5 text-[0.8125rem] font-semibold text-ink shadow-[inset_0_0_0_1px_var(--line-strong)] hover:bg-surface"
				aria-label="Comparator ({starred})"
				onclick={() => {
					shortlist.showBar();
					shortlist.open = true;
				}}
			>
				<Star size={15} strokeWidth={2} fill="currentColor" class="text-star" />
				<span class="num md:hidden">{starred}</span>
				<span class="num max-md:hidden">Comparator ({starred})</span>
			</button>
		{/if}
		<div class="summary-bar-theme shrink-0 {starred ? '' : 'ml-auto'}"><ThemeToggle /></div>
	</div>
</header>

<EditSearch />

<style>
	/* Phone landscape (667x375, 844x390, 932x430): compact 42px single-line header to reclaim vertical space. */
	@media (orientation: landscape) and (max-height: 500px) {
		.summary-bar {
			height: 42px;
		}
		.summary-bar-inner {
			gap: 0.5rem;
			padding-left: 0.75rem;
			padding-right: 0.75rem;
		}
		.summary-bar-logo,
		.summary-bar-edit,
		.summary-bar-comp {
			height: 34px;
		}
		.summary-bar-edit :global(.model-chip) {
			height: 24px;
			padding: 0 6px;
			font-size: 0.8125rem;
		}
		.summary-bar-theme :global(button) {
			width: 34px;
			height: 34px;
		}
	}
</style>

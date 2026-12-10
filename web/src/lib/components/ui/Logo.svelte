<script lang="ts">
	// EVFinder "E" mark (geometry from EVFinder-Logo.svg): translucent bars overlap into denser corners.
	let { compact = false, class: klass = '' }: { compact?: boolean; class?: string } = $props();
</script>

<span class="inline-flex items-center gap-2.5 {klass}">
	<svg viewBox="0 0 34.2 46.2" class="h-7 w-auto shrink-0" aria-hidden="true">
		<g class="mark" fill-opacity="0.8">
			<rect x="0.2" y="0" width="10" height="46.1" />
			<rect x="0" y="0.5" width="34" height="8.07" />
			<rect x="0.2" y="38.06" width="33.97" height="8.07" />
			<rect x="15.4" y="19.1" width="14.7" height="6.54" />
		</g>
	</svg>
	{#if !compact}
		<span class="display text-[1.15rem] leading-none font-bold"><span class="tracking-[0.07em] uppercase">The EV</span><span class="tracking-[0.01em] text-volt-ink">Finder</span></span>
	{/if}
</span>

<style>
	.mark {
		fill: #45b20c;
	}
	:global([data-theme='dark']) .mark {
		fill: #8ee81a;
	}
</style>

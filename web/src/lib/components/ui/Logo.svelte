<script lang="ts">
	// EVFinder "E" mark (geometry from EVFinder-Logo.svg): translucent bars overlap into denser corners.
	let {
		compact = false,
		onPhoto = false,
		class: klass = ''
	}: { compact?: boolean; onPhoto?: boolean; class?: string } = $props();
</script>

<span class="inline-flex items-center gap-2.5 {klass}" class:on-photo={onPhoto}>
	<svg viewBox="0 0 34.2 46.2" class="h-7 w-auto shrink-0" aria-hidden="true">
		<g class="mark" fill-opacity="0.8">
			<rect x="0.2" y="0" width="10" height="46.1" />
			<rect x="0" y="0.5" width="34" height="8.07" />
			<rect x="0.2" y="38.06" width="33.97" height="8.07" />
			<rect x="15.4" y="19.1" width="14.7" height="6.54" />
		</g>
	</svg>
	{#if !compact}
		<span class="display text-[1.75rem] leading-none font-semibold">
			The <span class="ev uppercase">EV</span>Finder
		</span>
	{/if}
</span>

<style>
	.mark {
		fill: #45b20c;
	}
	.ev {
		color: #45b20c;
	}
	:global([data-theme='dark']) .mark,
	.on-photo .mark {
		fill: #8ee81a;
	}
	:global([data-theme='dark']) .ev,
	.on-photo .ev {
		color: #8ee81a;
	}
	.on-photo {
		color: #fff;
		text-shadow: 0 1px 12px rgb(0 0 0 / 0.5);
	}
	.on-photo svg {
		filter: drop-shadow(0 1px 6px rgb(0 0 0 / 0.45));
	}
</style>

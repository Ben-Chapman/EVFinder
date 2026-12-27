<script lang="ts" module>
	// Font Awesome Free 6.7.2 (regular: share-from-square), CC BY 4.0, https://fontawesome.com/license/free
	const SHARE = {
		viewBox: '0 0 576 512',
		d: 'M400 255.4l0-15.4 0-32c0-8.8-7.2-16-16-16l-32 0-16 0-46.5 0c-50.9 0-93.9 33.5-108.3 79.6c-3.3-9.4-5.2-19.8-5.2-31.6c0-61.9 50.1-112 112-112l48 0 16 0 32 0c8.8 0 16-7.2 16-16l0-32 0-15.4L506 160 400 255.4zM336 240l16 0 0 48c0 17.7 14.3 32 32 32l3.7 0c7.9 0 15.5-2.9 21.4-8.2l139-125.1c7.6-6.8 11.9-16.5 11.9-26.7s-4.3-19.9-11.9-26.7L409.9 8.9C403.5 3.2 395.3 0 386.7 0C367.5 0 352 15.5 352 34.7L352 80l-16 0-32 0-16 0c-88.4 0-160 71.6-160 160c0 60.4 34.6 99.1 63.9 120.9c5.9 4.4 11.5 8.1 16.7 11.2c4.4 2.7 8.5 4.9 11.9 6.6c3.4 1.7 6.2 3 8.2 3.9c2.2 1 4.6 1.4 7.1 1.4l2.5 0c9.8 0 17.8-8 17.8-17.8c0-7.8-5.3-14.7-11.6-19.5c0 0 0 0 0 0c-.4-.3-.7-.5-1.1-.8c-1.7-1.1-3.4-2.5-5-4.1c-.8-.8-1.7-1.6-2.5-2.6s-1.6-1.9-2.4-2.9c-1.8-2.5-3.5-5.3-5-8.5c-2.6-6-4.3-13.3-4.3-22.4c0-36.1 29.3-65.5 65.5-65.5l14.5 0 32 0zM72 32C32.2 32 0 64.2 0 104L0 440c0 39.8 32.2 72 72 72l336 0c39.8 0 72-32.2 72-72l0-64c0-13.3-10.7-24-24-24s-24 10.7-24 24l0 64c0 13.3-10.7 24-24 24L72 464c-13.3 0-24-10.7-24-24l0-336c0-13.3 10.7-24 24-24l64 0c13.3 0 24-10.7 24-24s-10.7-24-24-24L72 32z'
	};
</script>

<script lang="ts">
	import { trackShare, type ShareTarget } from '#lib/analytics/plausible.ts';
	import { copyText } from '#lib/state/ui.svelte.ts';

	// Copies a deep link. `url` runs on click, so the link always reflects the current state.
	// Below 400px only the icon shows; the label stays in the accessible name.
	let {
		url,
		message,
		target,
		label = 'Share',
		ariaLabel,
		class: klass = ''
	}: {
		url: () => string;
		message: string;
		/** What is being shared, sent to Plausible as the `Share` goal's `target` property. */
		target: ShareTarget;
		label?: string;
		ariaLabel?: string;
		class?: string;
	} = $props();
</script>

<button
	type="button"
	class="inline-flex h-11 min-w-11 shrink-0 items-center justify-center gap-1.5 rounded-md px-2.5 text-[0.8125rem] font-semibold text-ink-2 transition-colors hover:bg-surface-2 hover:text-ink {klass}"
	aria-label={ariaLabel}
	onclick={(e) => {
		e.stopPropagation();
		copyText(url(), message);
		trackShare(target);
	}}
>
	<svg viewBox={SHARE.viewBox} width="18" height="16" aria-hidden="true" focusable="false">
		<path fill="currentColor" d={SHARE.d} />
	</svg>
	<span class="max-[399px]:sr-only">{label}</span>
</button>

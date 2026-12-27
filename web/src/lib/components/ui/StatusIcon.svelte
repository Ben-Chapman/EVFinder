<script lang="ts" module>
	import type { AvailabilityStatus } from '#lib/api/types.ts';

	// Font Awesome Free 6.7.2 (solid: circle-check, truck-fast, industry, circle-question), CC BY 4.0, https://fontawesome.com/license/free
	const ICONS: Record<AvailabilityStatus, { viewBox: string; d: string }> = {
		IN_STOCK: {
			viewBox: '0 0 512 512',
			d: 'M256 512A256 256 0 1 0 256 0a256 256 0 1 0 0 512zM369 209L241 337c-9.4 9.4-24.6 9.4-33.9 0l-64-64c-9.4-9.4-9.4-24.6 0-33.9s24.6-9.4 33.9 0l47 47L335 175c9.4-9.4 24.6-9.4 33.9 0s9.4 24.6 0 33.9z'
		},
		IN_TRANSIT: {
			viewBox: '0 0 640 512',
			d: 'M112 0C85.5 0 64 21.5 64 48l0 48L16 96c-8.8 0-16 7.2-16 16s7.2 16 16 16l48 0 208 0c8.8 0 16 7.2 16 16s-7.2 16-16 16L64 160l-16 0c-8.8 0-16 7.2-16 16s7.2 16 16 16l16 0 176 0c8.8 0 16 7.2 16 16s-7.2 16-16 16L64 224l-48 0c-8.8 0-16 7.2-16 16s7.2 16 16 16l48 0 144 0c8.8 0 16 7.2 16 16s-7.2 16-16 16L64 288l0 128c0 53 43 96 96 96s96-43 96-96l128 0c0 53 43 96 96 96s96-43 96-96l32 0c17.7 0 32-14.3 32-32s-14.3-32-32-32l0-64 0-32 0-18.7c0-17-6.7-33.3-18.7-45.3L512 114.7c-12-12-28.3-18.7-45.3-18.7L416 96l0-48c0-26.5-21.5-48-48-48L112 0zM544 237.3l0 18.7-128 0 0-96 50.7 0L544 237.3zM160 368a48 48 0 1 1 0 96 48 48 0 1 1 0-96zm272 48a48 48 0 1 1 96 0 48 48 0 1 1 -96 0z'
		},
		IN_PRODUCTION: {
			viewBox: '0 0 576 512',
			d: 'M64 32C46.3 32 32 46.3 32 64l0 240 0 48 0 80c0 26.5 21.5 48 48 48l416 0c26.5 0 48-21.5 48-48l0-128 0-151.8c0-18.2-19.4-29.7-35.4-21.1L352 215.4l0-63.2c0-18.2-19.4-29.7-35.4-21.1L160 215.4 160 64c0-17.7-14.3-32-32-32L64 32z'
		},
		UNKNOWN: {
			viewBox: '0 0 512 512',
			d: 'M256 512A256 256 0 1 0 256 0a256 256 0 1 0 0 512zM169.8 165.3c7.9-22.3 29.1-37.3 52.8-37.3l58.3 0c34.9 0 63.1 28.3 63.1 63.1c0 22.6-12.1 43.5-31.7 54.8L280 264.4c-.2 13-10.9 23.6-24 23.6c-13.3 0-24-10.7-24-24l0-13.5c0-8.6 4.6-16.5 12.1-20.8l44.3-25.4c4.7-2.7 7.6-7.7 7.6-13.1c0-8.4-6.8-15.1-15.1-15.1l-58.3 0c-3.4 0-6.4 2.1-7.5 5.3l-.4 1.2c-4.4 12.5-18.2 19-30.6 14.6s-19-18.2-14.6-30.6l.4-1.2zM224 352a32 32 0 1 1 64 0 32 32 0 1 1 -64 0z'
		}
	};
</script>

<script lang="ts">
	// Availability glyph: check = on the lot, truck = in transit, factory = in production, question = unknown.
	// The box is always 1.25x wider than tall (the truck's aspect), so labels beside any status line up.
	let {
		status,
		size = 14,
		class: klass = ''
	}: { status: AvailabilityStatus; size?: number; class?: string } = $props();
	const icon = $derived(ICONS[status]);
</script>

<svg
	class="status {status} {klass}"
	viewBox={icon.viewBox}
	width={size * 1.25}
	height={size}
	aria-hidden="true"
	focusable="false"
>
	<path fill="currentColor" d={icon.d} />
</svg>

<style>
	.status {
		flex: none;
	}
	.IN_STOCK {
		color: var(--volt-ink);
	}
	.IN_TRANSIT {
		color: var(--transit);
	}
	.IN_PRODUCTION {
		color: var(--info);
	}
	.UNKNOWN {
		color: var(--ink-3);
	}
</style>

<script lang="ts">
	const year = new Date().getFullYear();
</script>

<!-- One compact band aligned to the 1240px content column: stacked lines below 1024px, one row above. -->
<footer class="shrink-0 border-t border-line pt-2.5 pb-[max(10px,env(safe-area-inset-bottom))] text-[0.75rem] leading-snug text-ink-3 md:py-3 md:text-[0.8125rem]">
	<div class="mx-auto flex max-w-[1240px] flex-col gap-0.5 px-3 md:px-6 lg:flex-row lg:items-center lg:justify-between lg:gap-6 lg:px-3">
		<p class="num">
			© 2022–{year} The EVFinder · <span class="max-md:hidden">Free and open source</span> GPL-3.0 ·
			<a class="font-semibold text-ink-2 underline decoration-line-strong underline-offset-4 hover:text-ink" href="https://github.com/Ben-Chapman/EVFinder" rel="noopener noreferrer" target="_blank">GitHub</a>
		</p>
		<p>Not affiliated with<span class="max-md:hidden">, provided by, or endorsed by</span> any vehicle manufacturer.</p>
	</div>
</footer>

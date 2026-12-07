// Theme before first paint (no flash; external file keeps CSP free of unsafe-inline).
// 'evf.theme' is written only by an explicit toggle in src/lib/ui.svelte.ts.
(function () {
	var t = null;
	try {
		t = localStorage.getItem('evf.theme') || localStorage.getItem('evf-theme-override');
	} catch (e) {}
	if (t !== 'light' && t !== 'dark') {
		t = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
	}
	document.documentElement.dataset.theme = t;
	var color = t === 'dark' ? '#3d3d3d' : '#f4f6f8';
	document.querySelectorAll('meta[name=theme-color]').forEach(function (m) {
		m.content = color;
	});
})();

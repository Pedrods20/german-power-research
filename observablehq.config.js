// One summary per page, for search results and link previews. A page without one fails the build.
const descriptions = {
  "/index": "Day-ahead power prices in Germany-Luxembourg since 2019: the daily price shape, the spread a battery can earn, and what a price forecast adds.",
  "/forecast": "Day-ahead price forecasts for Germany-Luxembourg: Ridge and LightGBM against naive benchmarks, where they fail, and a pilot that issues forecasts before each auction.",
  "/battery": "Simulated day-ahead margin of a 1 MW battery in Germany-Luxembourg: how much a simple rule captures and what scheduling with a price forecast adds.",
  "/methodology": "Data sources, units, forecast protocol, battery model and known limits of the German power market study.",
};

export default {
  // The framework defaults to "src", which holds the Python package.
  root: "site",
  title: "German Power Market Research",

  pages: [
    { name: "Forecast evidence", path: "/forecast" },
    { name: "Storage value", path: "/battery" },
    { name: "Methodology", path: "/methodology" },
  ],

  theme: ["air", "near-midnight"],
  toc: true,
  sidebar: true,
  pager: true,
  typographicQuotes: true,

  // Favicon: the daily price shape, inline.
  head: ({path}) => `${path in descriptions ? `<meta name="description" content="${descriptions[path]}">\n` : ""}<link rel="icon" href="data:image/svg+xml,${encodeURIComponent(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' +
      '<rect width="32" height="32" rx="6" fill="#0b1b2b"/>' +
      '<path d="M3 12 L9 10 L13 22 L19 6 L23 14 L29 11" fill="none" ' +
      'stroke="#F0E442" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>' +
      "</svg>",
  )}">
<style>
/* Site-wide: wide tables scroll inside themselves and long inline code wraps,
   so no page scrolls sideways on a phone. */
main.observablehq > table { display: block; max-width: 100%; overflow-x: auto; }
main.observablehq p code, main.observablehq li code { overflow-wrap: anywhere; }
/* Muted text at 4.5:1 or better on both themes (the theme default mixes 60%). */
:root:root { --theme-foreground-muted: color-mix(in srgb, var(--theme-foreground) 74%, var(--theme-background-a)); --syntax-variable: #b04a00; }
@media (prefers-color-scheme: dark) {
  :root:root { --theme-foreground-muted: color-mix(in srgb, var(--theme-foreground) 74%, var(--theme-background-b)); --syntax-variable: #ffa657; }
}
/* Sideways-scrolling tables: visible keyboard focus and a hint on narrow screens. */
[data-scroll-region]:focus-visible { outline: 2px solid var(--theme-foreground-focus); outline-offset: 2px; }
.scroll-hint { margin: 0.5rem 0 0.25rem; font: 0.8rem/1.4 var(--sans-serif); color: var(--theme-foreground-muted); }
</style>
<script type="module">
/* Make wide tables reachable by keyboard and say that they scroll. */
const SCROLLERS = ".table-wrap, main.observablehq > table, form[class$='-table']";
function headers(el) {
  const cells = Array.from(el.querySelectorAll("thead th, tr:first-child th")).map((c) => c.textContent.trim()).filter(Boolean);
  return cells.slice(0, 3).join(", ");
}
function mark(el) {
  const wide = el.scrollWidth > el.clientWidth + 1;
  const hint = el.previousElementSibling && el.previousElementSibling.classList.contains("scroll-hint") ? el.previousElementSibling : null;
  if (wide && !el.hasAttribute("data-scroll-region")) {
    el.setAttribute("data-scroll-region", "");
    el.tabIndex = 0;
    el.setAttribute("role", "region");
    el.setAttribute("aria-label", "Table, scrolls sideways: " + headers(el));
  }
  if (!wide && el.hasAttribute("data-scroll-region")) {
    el.removeAttribute("data-scroll-region");
    el.removeAttribute("tabindex");
    el.removeAttribute("role");
    el.removeAttribute("aria-label");
  }
  if (wide && !hint) el.insertAdjacentHTML("beforebegin", "<p class='scroll-hint' aria-hidden='true'>Scroll the table sideways to see every column.</p>");
  if (!wide && hint) hint.remove();
}
let pending = 0;
function scan() {
  cancelAnimationFrame(pending);
  pending = requestAnimationFrame(() => document.querySelectorAll(SCROLLERS).forEach(mark));
}
// Arrow keys scroll the focused region while leaving nested controls alone.
document.addEventListener("keydown", (event) => {
  const region = event.target;
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
      !(region instanceof HTMLElement) || !region.hasAttribute("data-scroll-region")) return;
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
  event.preventDefault();
  region.scrollBy({left: event.key === "ArrowRight" ? 40 : -40});
});
new MutationObserver(scan).observe(document.documentElement, {childList: true, subtree: true});
addEventListener("resize", scan);
addEventListener("load", scan);
</script>`,

  header: "",
  footer: ({ path }) =>
    `Built from primary system-operator data. ` +
    `<a href="https://github.com/Pedrods20/german-power-research">Source and methodology on GitHub</a> · ` +
    `<a href="https://pedrocabral.io/">All projects</a>.`,

  // Project pages are served under /<repository>/.
  base: process.env.GPA_BASE_PATH ?? "/",

  search: true,
};

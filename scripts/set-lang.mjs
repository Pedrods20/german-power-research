// Observable Framework writes a bare <html>. Declare the page language after the build, for
// screen readers and search engines, and refuse a page that has no description.

import {readdirSync, readFileSync, writeFileSync} from "node:fs";
import {join} from "node:path";

const dist = process.argv[2] ?? "dist";
const pages = readdirSync(dist, {recursive: true}).filter((name) => name.endsWith(".html"));
if (!pages.length) throw new Error(`no built page under ${dist}`);
for (const name of pages) {
  const path = join(dist, name);
  const page = readFileSync(path, "utf8");
  if (page.split("<html>").length !== 2) throw new Error(`${name}: expected one bare <html> tag`);
  if (name !== "404.html" && !page.includes('<meta name="description" content="')) {
    throw new Error(`${name}: no description; add one in observablehq.config.js`);
  }
  writeFileSync(path, page.replace("<html>", '<html lang="en">'));
}
console.log(`Declared lang="en" on ${pages.length} pages.`);

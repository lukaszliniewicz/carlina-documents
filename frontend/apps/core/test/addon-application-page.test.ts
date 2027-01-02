import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import test from "node:test";

const source = readFileSync(
  resolve(process.cwd(), "src/routes/AddonApplicationPage.svelte"),
  "utf8",
);

test("lets the mounted app consume what the shell leaves of the screen", () => {
  assert.match(source, /\.addon-application\s*\{[^}]*\bheight:\s*100%;[^}]*min-height:\s*0;/);
  assert.match(source, /\.addon-target\s*\{[^}]*\bheight:\s*100%;[^}]*min-height:\s*0;/);
  assert.doesNotMatch(source, /100d?vh/);
});

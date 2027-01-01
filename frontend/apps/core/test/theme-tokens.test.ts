import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "../../../..");
const { workspaces } = JSON.parse(readFileSync(join(root, "package.json"), "utf8")) as { workspaces: string[] };
const bundles = workspaces.flatMap((pattern) =>
  pattern.endsWith("/*")
    ? readdirSync(join(root, pattern.slice(0, -2))).map((name) => join(pattern.slice(0, -2), name))
    : [pattern],
);
const shared = bundles.filter((folder) => folder.startsWith("frontend/packages/"));
// Tailwind gives these a value itself.
const provided = new Set(["--font-mono"]);

function sources(folder: string): string[] {
  if (!existsSync(folder)) return [];
  return readdirSync(folder, { recursive: true, encoding: "utf8" })
    .filter((name) => /\.(css|svelte|ts|js)$/.test(name) && !/\.test\./.test(name))
    .map((name) => join(folder, name));
}

function defined(files: string[]): Set<string> {
  return new Set(files.flatMap((file) =>
    Array.from(readFileSync(file, "utf8").matchAll(/(--[\w-]+)\s*:|style:(--[\w-]+)/g), (match) => match[1] ?? match[2]),
  ));
}

test("every style value that is used without a fallback has a definition", () => {
  const theme = defined(shared.flatMap((folder) => sources(join(root, folder, "src"))));
  const missing = bundles.flatMap((folder) => {
    const files = sources(join(root, folder, "src"));
    const own = defined(files);
    return files.flatMap((file) =>
      Array.from(readFileSync(file, "utf8").matchAll(/var\(\s*(--[\w-]+)\s*\)/g), (match) => match[1])
        .filter((name) => !theme.has(name) && !own.has(name) && !provided.has(name))
        .map((name) => `${relative(root, file)}: ${name}`),
    );
  });
  assert.ok(bundles.length > shared.length);
  assert.deepEqual([...new Set(missing)], []);
});

import assert from "node:assert/strict";
import test from "node:test";

import { SIGNED_OUT_EVENT, signInAddress, watchForSignOut } from "../src/lib/signed-out.ts";

function pageThatAnswers(status: number, headers: Record<string, string> = {}) {
  const page = Object.assign(new EventTarget(), {
    fetch: async () => new Response("{}", { status, headers }),
  }) as unknown as Window;
  let announced = 0;
  page.addEventListener(SIGNED_OUT_EVENT, () => (announced += 1));
  watchForSignOut(page);
  return { page, announced: () => announced };
}

test("announces the end of a session and passes the answer on", async () => {
  const { page, announced } = pageThatAnswers(401, { "X-Carlina-Session": "ended" });
  assert.equal((await page.fetch("/api/anything")).status, 401);
  assert.equal(announced(), 1);
});

test("does not take another refusal for the end of the session", async () => {
  for (const [status, headers] of [
    [401, {}],
    [403, { "X-Carlina-Session": "ended" }],
    [200, {}],
  ] as const) {
    const { page, announced } = pageThatAnswers(status, headers);
    await page.fetch("/api/anything");
    assert.equal(announced(), 0);
  }
});

test("the sign-in page leads back to the same page", () => {
  assert.equal(
    signInAddress({ pathname: "/documents/12", search: "?page=3&x=a b", hash: "#note-2" } as Location),
    "/login?next=%2Fdocuments%2F12%3Fpage%3D3%26x%3Da%20b%23note-2",
  );
});

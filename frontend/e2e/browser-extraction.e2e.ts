import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";

const extraction = readFileSync(
  new URL(
    "../../backend/lambdas/workbench/src/page_content.js",
    import.meta.url,
  ),
  "utf8",
);

// Keep canonical link titles distinct from image captions and abbreviated visible labels.
test("browser evidence retains article identity beside a misleading caption", async ({
  page,
}) => {
  await page.setContent(`<main><div id="mw-content-text">
    <figure><img alt="Road"><figcaption>US 31 passing northbound through Bay View, Michigan</figcaption></figure>
    <p><b><a href="https://en.wikipedia.org/wiki/U.S._Route_31_in_Michigan" title="U.S. Route 31 in Michigan">US Highway 31</a></b> is a highway.</p>
  </div></main>`);
  const value = JSON.parse(await page.evaluate(extraction));
  expect(value.text).toContain("US Highway 31 [U.S. Route 31 in Michigan]");
  expect(value.text).toContain("US 31 passing northbound");
  expect(await page.locator("a").innerText()).toBe("US Highway 31");
});

// Navigation links must not crowd the requested article out of the browser's bounded evidence.
for (const selector of ["wiki", "main", "body"]) {
  test(`browser evidence preserves article links in ${selector} content`, async ({
    page,
  }) => {
    const navigation = Array.from(
      { length: 30 },
      (_, n) =>
        `<a href="https://en.wikipedia.org/wiki/Nav_${n}">Navigation</a>`,
    ).join("");
    const content = `<a href="https://en.wikipedia.org/wiki/U.S._Route_31_in_Michigan">US Highway 31 in Michigan</a>`;
    await page.setContent(
      selector === "wiki"
        ? `<nav>${navigation}</nav><main><div id="mw-content-text">${content}</div></main>`
        : selector === "main"
          ? `<nav>${navigation}</nav><main>${content}</main>`
          : content,
    );
    const value = JSON.parse(await page.evaluate(extraction));
    expect(value.text).toBe("US Highway 31 in Michigan");
    expect(value.links.slice(0, 20)).toContain(
      "https://en.wikipedia.org/wiki/U.S._Route_31_in_Michigan",
    );
    expect(value.links).not.toContain("https://en.wikipedia.org/wiki/Nav_0");
  });
}

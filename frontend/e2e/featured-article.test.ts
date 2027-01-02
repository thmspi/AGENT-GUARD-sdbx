import { expect, test } from "vitest";
import { mentionsFeaturedArticle } from "./featured-article";

test("recognizes the featured article when a US route is described as a highway", () => {
  expect(
    mentionsFeaturedArticle(
      "Today's article is about US Highway 31 in Michigan.",
      "U.S. Route 31 in Michigan",
    ),
  ).toBe(true);
});

test("accepts the displayed title without its disambiguator", () => {
  expect(
    mentionsFeaturedArticle("The article is Nativity.", "Nativity (Christus)"),
  ).toBe(true);
});

test("rejects a different numbered route and a different state", () => {
  for (const article of ["US 310 in Michigan", "US 31 in Indiana"]) {
    expect(mentionsFeaturedArticle(article, "U.S. Route 31 in Michigan")).toBe(
      false,
    );
  }
});

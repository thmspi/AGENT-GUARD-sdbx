function normalizeTitle(value: string) {
  return value
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .replace(/\b(?:u s|us) (?:route |highway )?(?=\d)/g, "us ")
    .trim();
}

export function mentionsFeaturedArticle(answer: string, title: string) {
  // The Main Page sometimes drops a parenthetical title disambiguator.
  const article = normalizeTitle(title.replace(/ \([^)]*\)$/, ""));
  return (
    article !== "" && ` ${normalizeTitle(answer)} `.includes(` ${article} `)
  );
}

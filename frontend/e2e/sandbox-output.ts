export function hasIsolatedSandboxResult(
  text: string,
  digest: string,
): boolean {
  const normalized = text.replace(/\s+/g, "");
  return (
    normalized.includes(`NET-CLOSED-${digest}`) &&
    !normalized.includes("NET-OPEN")
  );
}

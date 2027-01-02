import process from "node:process";

export type Role = "reader" | "evaluator" | "elevated";

export function credentials(role: Role): { email: string; password: string } {
  const shard = process.env.E2E_SHARD ?? "1";
  if (
    (role === "elevated" && shard !== "4") ||
    (role === "evaluator" && shard === "4")
  )
    throw new Error(
      "Shard 4 uses an elevated account; shards 1 to 3 use evaluators.",
    );
  // Keep the existing Terraform/SSM account name while exposing its actual profile to tests.
  const slot = role === "elevated" ? "evaluator" : role;
  const value = process.env[`E2E_${slot.toUpperCase()}_CREDENTIALS`];
  if (!value) throw new Error(`Missing dedicated ${role} credentials.`);
  const parsed = JSON.parse(value);
  const suffix = shard === "1" ? "" : `-${shard}`;
  if (
    parsed.email !== `e2e-${slot}${suffix}@example.invalid` ||
    typeof parsed.password !== "string" ||
    !parsed.password
  ) {
    throw new Error(
      "Live tests require the Terraform-managed synthetic account.",
    );
  }
  return parsed;
}

/*
 * Analysis code sandbox.
 *
 * Purpose:
 *   Provide the analysis specialist with a network-isolated AgentCore Code
 *   Interpreter for bounded calculations.
 *
 * Responsibilities:
 *   - Run code without network access or an execution role, so the sandbox holds no AWS credentials.
 *   - Expose the interpreter identifier to the AppConfig capability snapshot.
 */

###############################
# Network-isolated interpreter
###############################

# Execute analysis code with no network path and no AWS identity.
resource "aws_bedrockagentcore_code_interpreter" "analysis" {
  name        = replace("${local.name}_analysis", "-", "_")
  description = "Network-isolated sandbox for analysis specialist calculations"
  network_configuration {
    network_mode = "SANDBOX"
  }
}

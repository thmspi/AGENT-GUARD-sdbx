# Repository rules

These rules apply throughout this repository.

## Ponytail coding rules

Apply these rules to all coding tasks in this repository. They implement [Ponytail's full mode](https://github.com/DietrichGebert/ponytail/blob/main/skills/ponytail/SKILL.md).

- Before editing, trace affected callers, tests, fixtures, configuration, and exports. Check for compatibility breaks, data loss, and data exposure. For a bug fix, search for every caller and fix the root cause in the shared code.
- Drop unrequested features, options, and flexibility. For an underspecified feature, implement the smallest version that serves its purpose. Touch every file needed for a complete change and leave unrelated code alone.
- Reuse an existing project helper, component, service, or pattern first. Then consider the standard library or platform, then an installed dependency. Write new code only where needed. Avoid adding a dependency for work a few readable lines can do.
- Keep the existing layers, interfaces, and conventions. Preserve native value types where possible. Skip unnecessary wrappers, conversions, configuration, boilerplate, and fallbacks. Prefer deletion when it solves the problem. Use a single line only when it reads clearly, and favor correct edge-case behavior when equally simple options exist.
- Beyond the documentation required by the commenting guidelines below, use a one-line comment only for a reason the code cannot convey. Document a deliberate shortcut with a known limit as `shortcut: <limit>, <when to revisit>`.
- Preserve trust-boundary validation, error handling that prevents data loss, security, accessibility, hardware calibration where applicable, and required behavior when editing, moving, or merging code.
- Add a focused test or assert-based self-check for new nontrivial logic such as a branch, loop, parser, financial calculation, security decision, or new script. Add a regression test for a bug fix when needed. Trivial changes need no new tests.
- Close the handoff with any relevant work skipped, checks left unrun, or risks the user needs to know.

## Commenting guidelines

- Start each authored Python and Terraform file, including tests and fixtures, with file-level documentation: a short descriptive title, a `Purpose:` paragraph, and a `Responsibilities:` list specific to the file. Describe its role rather than repeat its filename or list implementation details. Exclude generated files and dependencies.
- Use a triple-quoted module docstring for Python and a `/* ... */` block with ` *` prefixes for Terraform. Use the same structure with `#` comments for the Lambda bootstrap, immediately after its shebang. Preserve shebangs and encoding declarations in their required positions. Leave a blank line after the file header before code.
- Group related infrastructure resources and test assertions by purpose. Use a section banner with `###############################` above and below its title. When a group needs an explanation, put that short explanation inside the banner beneath the title. Leave a blank line before and after the banner; avoid repeating its explanation in another comment.
- Write concise, meaningful one-line comments that explain the purpose of resource groups, individual resources where useful, and each WAF rule. Put a blank line **above** the comment and place the comment **directly against** the declaration it describes, with no blank line between them. Apply this placement to data sources, providers, and other documented blocks too.
- Put a one-line description above every Python test function and every Terraform test run and assertion. State the behavior or requirement being verified. Attach the comment directly to the function or block; for decorated tests, place it directly above the first decorator. Separate it from the preceding code with the language formatter's required blank lines.
- Keep section banners separate from individual comments: file headers and banners have space below them; test and resource comments stay attached to their code. Preserve required placement of security annotations and tool directives.
- Keep comments accurate when behavior, resource grouping, or tests change. Preserve explanations of security constraints and deliberate exceptions. Run the existing formatters and linters without weakening their rules to accommodate comments.

Python file header:

```python
"""User identity validation.

Purpose:
    Extract the authenticated caller from Cognito authorizer claims.

Responsibilities:
    - Require a valid user subject.
    - Expose the caller identifier and email.
"""
```

Terraform section and resource comment placement:

```hcl
###############################
# Execution role:
# Allow the API runtime to access its application services.
###############################

# Allow Lambda to assume its runtime role.
resource "aws_iam_role" "lambda" {
  # Resource configuration.
}
```

## Feature development workflow

- Develop each feature completely on its own branch. Trace affected code and requirements before implementation, and use test-driven development: add or update focused failing tests first, then implement and refactor until they pass.
- Add or update end-to-end tests for applicable user flows, including browser regression tests for shipped UI flows. Run applicable local checks before committing or pushing.
- Commit and push the feature branch autonomously, then open a pull request using the repository template. Monitor the pull request and fix the code and tests until all required checks pass; repeat local checks before each push. Do not merge without explicit authorization. CI dispatches, reruns, cancellations, approvals and other CI writes still require explicit manual approval, except deployment approvals covered by the standing runner plan authorization below.

## Test locally before using CI

- Run the relevant tests and checks locally after each change, including docs checks for docs-only changes when available. Use the same commands and configuration as CI. Fix failures locally before any authorized commit, push, or CI run. Batch related changes to minimize commits and runner usage.
- Enforce at least **85% line coverage** across the project's Python application code with pytest and pytest-cov. Fail the local coverage check and CI below 85%. Never narrow the measured source or add exclusions to make the gate pass.
- Require the applicable checks in GitHub Actions. Use pytest and pytest-cov for tests and coverage, Ruff for linting and formatting, Bandit for Python security, Checkov for Terraform and other supported infrastructure-as-code checks, Gitleaks for secrets, and Trivy for dependency and container image vulnerabilities where applicable.
- Use Playwright Chromium for browser UI regression tests of shipped user flows. Run `npm run test:browser` from `frontend/` after `npm ci` and `npx playwright install chromium --only-shell` (add `--with-deps` on Linux CI). Require the offline suite in frontend CI and retain the HTML report, screenshots and failure traces. Run the live Playwright suite automatically across four isolated acceptance shards (the fourth covers tools and orchestration) after a successful playground Terraform apply (`needs: apply`), on the same serialized state. Use dedicated Terraform-generated synthetic accounts, keep credentials and traces private, and include the bounded model calls and test-data cleanup in the deployment approval.
- Use mutmut to report whether backend tests detect changes to application behavior. Run it as a separate reporting job on backend pull requests, outside the required CI gate. Review survivors for meaningful test gaps and equivalent mutations.
- Report failures and checks you could not run. All required CI checks must pass before merge. Never bypass or weaken a check to pass it.

## Pull request descriptions

Use the [pull request template](.github/pull_request_template.md) and replace its prompts with details a reviewer can act on.

- **What** describes the observable change and who it affects.
- **Why** explains the problem or goal and how the change addresses it.
- **Changes** summarizes the implementation and decisions reviewers may want to inspect.
- **Tests** gives the commands or manual scenarios, their results, and any required checks still pending.
- **Notes** captures relevant rollout steps, compatibility, limitations, or follow-up. Keep optional categories only when they add information for reviewers.

## Local frontend preview

- From `frontend/`, run `npm ci` if needed, then `npx vite --host 127.0.0.1 --config local-preview/vite.config.ts`. Open the URL Vite prints for the login page, or add `?view=chat` for the authenticated chat state. The preview uses simulated authentication and API responses; entering an email and password also opens the simulated chat. Do not enter real credentials.
- For real Cognito authentication, run `npm run dev` with the public `runtime-config.json` from an approved environment served at `/runtime-config.json`; the ordinary Vite server does not generate this file. Never put credentials in frontend configuration.

## Standing runner plan authorization

When carrying out my requested work, review the complete runner-generated Terraform plan for coherence with the authorized scope, target environment, exact source commit and deployment artifacts, resource actions, data safety, security and expected cost. If the plan is coherent and the required checks pass, approve its existing GitHub Actions deployment gate without asking me again. This authorization covers applying that exact reviewed plan on the runner and its documented bounded acceptance tests and synthetic-data cleanup.

Do not approve from a resource-count summary alone or approve a stale, incomplete or incoherent plan. Unrequested destructive operations, changes outside the authorized scope, direct AWS mutations, operational IAM policy changes, CI dispatches/reruns/cancellations/settings changes and merging still require separate explicit approval. Keep the protected deployment environment and runner-only Terraform requirement in place.

## Terraform and AWS access

- Manage infrastructure through Terraform code. Run Terraform operations that can change infrastructure or Terraform state only on a GitHub Actions runner, after explicit manual approval or under the standing runner plan authorization above. This includes apply, destroy, import, and state changes. The restriction applies to the local terminal, scripts, MCP tools, and any other execution path. Never make direct application infrastructure changes outside Terraform.
- Maintain operational IAM policies for existing GitHub Actions planning and deployment roles directly in AWS, with explicit manual approval for each policy change. Application resources and their IAM policies remain Terraform-managed.
- When a runner plan or deployment fails because its operational role lacks a permission, identify the exact role, action and resource from the failure and inspect its existing policies. Validate a minimal policy correction with IAM Access Analyzer, then apply the explicitly authorized change directly in AWS using the CLI. Keep this operational-role repair outside application Terraform; preserve unrelated permissions and trust policies, and verify the resulting authorization. Obtain separate approval for CI reruns and infrastructure changes; a policy repair does not authorize either.
- Edit Terraform files locally and run non-mutating checks such as `terraform fmt -check`, `terraform validate`, and static scans. Local plans may use read-only access if they leave remote state and backend locks untouched. Review the runner-generated plan before approving an apply.
- Read-only AWS operations are permitted without asking the user. Every AWS operation that modifies resources, data, permissions, or configuration requires explicit manual approval for that operation, except Terraform changes executed on the runner under the standing runner plan authorization above. Approval does not override the runner requirement for Terraform.

## Information sources and remote actions

- Always prefer the CLI for direct service access. Use `gh` for GitHub, including GitHub Actions, and `aws` for AWS. Use another access method only when the CLI is unavailable or cannot perform the required operation. The same approval requirements apply regardless of access method.
- Prefer the Strands MCP server for Strands Agents and AgentCore guidance when it covers the topic. Prefer the Terraform MCP server for Terraform providers, resources, and modules. Use official AWS or HashiCorp documentation when the relevant MCP server is unavailable or does not answer the question. Inspect the repository and deployed configuration for project-specific facts.
- Read-only GitHub Actions operations are permitted without asking the user. Get explicit manual approval before any CI write, including dispatching, rerunning, cancelling, approving, or deleting a run, or editing remote workflow settings, secrets, variables, or environments, except deployment approvals covered by the standing runner plan authorization above.
- The user authorizes agents to commit and push feature branches autonomously. Merging and CI writes remain subject to the separate approval rules above, including the standing runner plan authorization exception.

## Public repository and secrets

- Treat repository content, commits, pull requests, and CI output as public. Keep secrets, credentials, personal data, and other sensitive information out of all of them.
- Use GitHub Actions secrets or an appropriate external secrets manager. Keep sensitive values out of Terraform configuration, examples, and logs. Never commit Terraform state.
- If sensitive information is exposed, stop and report it without repeating the value. Removing it from the latest commit leaves it in Git history.

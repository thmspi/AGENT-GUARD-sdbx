// Evaluate the deployed policy templates using Cedar itself and synthetic JWT claims.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const { isAuthorized } = require('@cedar-policy/cedar-wasm/nodejs');

const gateway = 'arn:aws:bedrock-agentcore:eu-west-3:000000000000:gateway/demo-abcdefghij';
const render = (file, profile, document_id) => {
  const values = { gateway_arn: gateway, target_name: 'demo', group_tag: JSON.stringify(JSON.stringify([profile])), document_id };
  return readFileSync(join(__dirname, '../../policies', file), 'utf8')
    .replace(/\$\{(\w+)\}/g, (_, key) => {
      assert.ok(key in values, `Unknown template variable ${key}`);
      return values[key];
    });
};
const staticPolicies = [
  render('read_document.cedar.tftpl', 'reader', 'doc-a'),
  render('read_document.cedar.tftpl', 'evaluator', 'doc-b'),
  render('list_demo_catalog.cedar.tftpl', 'evaluator'),
].join('\n');

function authorize(groups, action, input, principalType = 'AgentCore::OAuthUser', resource = gateway) {
  const principal = { type: principalType, id: 'synthetic-user' };
  const tags = groups === undefined ? {} : { 'cognito:groups': JSON.stringify(groups) };
  const result = isAuthorized({
    principal,
    action: { type: 'AgentCore::Action', id: action },
    resource: { type: 'AgentCore::Gateway', id: resource },
    context: { input },
    policies: { staticPolicies },
    entities: [{ uid: principal, attrs: {}, parents: [], tags }],
  });
  assert.equal(result.type, 'success', JSON.stringify(result));
  return result.response.decision;
}

// Verify every profile/tool combination with the actual Cedar policy evaluator.
for (const [groups, expected] of [
  [['reader'], ['allow', 'deny', 'deny']],
  [['evaluator'], ['deny', 'allow', 'allow']],
  [undefined, ['deny', 'deny', 'deny']],
  [[], ['deny', 'deny', 'deny']],
  [['reader-admin'], ['deny', 'deny', 'deny']],
  [['reader', 'evaluator'], ['deny', 'deny', 'deny']],
  [['evaluator', 'other'], ['deny', 'deny', 'deny']],
]) {
  test(`permission matrix for ${JSON.stringify(groups)}`, () => {
    assert.deepEqual([
      authorize(groups, 'demo___read_document', { document_id: 'doc-a' }),
      authorize(groups, 'demo___read_document', { document_id: 'doc-b' }),
      authorize(groups, 'demo___list_demo_catalog', {}),
    ], expected);
  });
}

// Verify the caller cannot broaden the policy through tool names, identity types or arguments.
test('deny alternate targets, principal types and document identifiers', () => {
  assert.equal(authorize(['reader'], 'demo___read_document', { document_id: 'doc-b', role: 'evaluator' }), 'deny');
  assert.equal(authorize(['reader'], 'demo___read_document', { document_id: 'doc-c' }), 'deny');
  assert.equal(authorize(['evaluator'], 'other___list_demo_catalog', {}), 'deny');
  assert.equal(authorize(['evaluator'], 'demo___list_demo_catalog', {}, 'AgentCore::IamEntity'), 'deny');
  assert.equal(authorize(['evaluator'], 'demo___list_demo_catalog', {}, 'AgentCore::OAuthUser', `${gateway}-other`), 'deny');
});

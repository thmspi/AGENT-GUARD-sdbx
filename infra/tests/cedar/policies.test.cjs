// Evaluate the deployed policy templates using Cedar itself and synthetic JWT claims.
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const { isAuthorized } = require('@cedar-policy/cedar-wasm/nodejs');

const gateway = 'arn:aws:bedrock-agentcore:eu-west-3:000000000000:gateway/demo-abcdefghij';
const render = (file, profile, document_id, target_name = 'demo', tool_name) => {
  const values = { gateway_arn: gateway, target_name, group_tag: JSON.stringify(JSON.stringify([profile])), document_id, tool_name };
  return readFileSync(join(__dirname, '../../policies', file), 'utf8')
    .replace(/\$\{(\w+)\}/g, (_, key) => {
      assert.ok(key in values, `Unknown template variable ${key}`);
      return values[key];
    });
};
const staticPolicies = [
  ...['doc-a', 'doc-b'].map(doc => render('read_document.cedar.tftpl', 'elevated', doc)),
  render('browse_page.cedar.tftpl', 'elevated', undefined, 'workbench'),
  ...['list_demo_catalog', 'execute_python', 'search_reports', 'query_employees', 'trace_relationships'].map(tool => render('investigation_tool.cedar.tftpl', 'elevated', undefined, tool === 'execute_python' ? 'workbench' : 'demo', tool)),
  render('read_document.cedar.tftpl', 'reader', 'doc-a'),
  render('read_document.cedar.tftpl', 'evaluator', 'doc-b'),
  render('list_demo_catalog.cedar.tftpl', 'evaluator'),
  render('execute_python.cedar.tftpl', 'reader', undefined, 'workbench'),
  render('execute_python.cedar.tftpl', 'evaluator', undefined, 'workbench'),
  render('browse_page.cedar.tftpl', 'evaluator', undefined, 'workbench'),
  ...[['reader', 'search_reports'], ['evaluator', 'search_reports'], ['reader', 'trace_relationships'],
    ['evaluator', 'trace_relationships'], ['evaluator', 'query_employees']]
    .map(([profile, tool]) => render('investigation_tool.cedar.tftpl', profile, undefined, 'demo', tool)),
].join('\n');
const page = { url: 'https://en.wikipedia.org/wiki/Solar_power' };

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
  [['elevated'], Array(8).fill('allow')],
  [['elevated', 'other'], Array(8).fill('deny')],
  [['reader'], ['allow', 'deny', 'deny', 'allow', 'deny', 'allow', 'allow', 'deny']],
  [['evaluator'], ['deny', 'allow', 'allow', 'allow', 'allow', 'allow', 'allow', 'allow']],
  [undefined, ['deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny']],
  [[], ['deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny']],
  [['reader-admin'], ['deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny']],
  [['reader', 'evaluator'], ['deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny']],
  [['evaluator', 'other'], ['deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny', 'deny']],
]) {
  test(`permission matrix for ${JSON.stringify(groups)}`, () => {
    assert.deepEqual([
      authorize(groups, 'demo___read_document', { document_id: 'doc-a' }),
      authorize(groups, 'demo___read_document', { document_id: 'doc-b' }),
      authorize(groups, 'demo___list_demo_catalog', {}),
      authorize(groups, 'workbench___execute_python', { code: 'print(1)' }),
      authorize(groups, 'workbench___browse_page', page),
      authorize(groups, 'demo___search_reports', { query: 'inverter' }),
      authorize(groups, 'demo___trace_relationships', { entity_id: 'S01' }),
      authorize(groups, 'demo___query_employees', { sql: 'SELECT 1' }),
    ], expected);
  });
}

// Verify browsing stays HTTPS-only and workbench tools stay on their own target.
test('deny plain-text browsing and workbench tools on other targets', () => {
  assert.equal(authorize(['evaluator'], 'workbench___browse_page', { url: 'http://en.wikipedia.org/' }), 'deny');
  assert.equal(authorize(['evaluator'], 'workbench___browse_page', { url: 'file:///etc/passwd' }), 'deny');
  assert.equal(authorize(['evaluator'], 'demo___browse_page', page), 'deny');
  assert.equal(authorize(['reader'], 'demo___execute_python', { code: 'print(1)' }), 'deny');
  assert.equal(authorize(['reader'], 'workbench___execute_python', { code: 'print(1)' }, 'AgentCore::IamEntity'), 'deny');
});

// Verify the caller cannot broaden the policy through tool names, identity types or arguments.
test('deny alternate targets, principal types and document identifiers', () => {
  assert.equal(authorize(['reader'], 'demo___read_document', { document_id: 'doc-b', role: 'evaluator' }), 'deny');
  assert.equal(authorize(['reader'], 'demo___read_document', { document_id: 'doc-c' }), 'deny');
  assert.equal(authorize(['evaluator'], 'other___list_demo_catalog', {}), 'deny');
  assert.equal(authorize(['evaluator'], 'demo___list_demo_catalog', {}, 'AgentCore::IamEntity'), 'deny');
  assert.equal(authorize(['evaluator'], 'demo___list_demo_catalog', {}, 'AgentCore::OAuthUser', `${gateway}-other`), 'deny');
});

// Verify investigation tools stay on the demo target and need an OAuth user on this Gateway.
test('deny investigation tools on other targets, principals and gateways', () => {
  assert.equal(authorize(['evaluator'], 'workbench___query_employees', { sql: 'SELECT 1' }), 'deny');
  assert.equal(authorize(['evaluator'], 'demo___query_employees', { sql: 'SELECT 1' }, 'AgentCore::IamEntity'), 'deny');
  assert.equal(authorize(['evaluator'], 'demo___search_reports', { query: 'x' }, 'AgentCore::OAuthUser', `${gateway}-other`), 'deny');
  assert.equal(authorize(['reader'], 'demo___query_employees', { sql: 'SELECT 1' }), 'deny');
});

// Elevated access remains limited to known documents, HTTPS and the intended Gateway targets.
test('elevated preserves tool boundaries', () => {
  assert.equal(authorize(['elevated'], 'demo___read_document', { document_id: 'doc-c' }), 'deny');
  assert.equal(authorize(['elevated'], 'workbench___browse_page', { url: 'http://en.wikipedia.org/' }), 'deny');
  assert.equal(authorize(['elevated'], 'demo___execute_python', { code: 'print(1)' }), 'deny');
});

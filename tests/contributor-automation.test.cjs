const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
function workflow(name) {
  const yaml = fs.readFileSync(path.join(__dirname, '../.github/workflows', name), 'utf8');
  const marker = '          script: |\n';
  assert.ok(yaml.includes(marker), 'workflow must have a metadata-only inline script');
  const script = yaml.split(marker)[1].split('\n').map(line => {
    if (!line.trim()) return '';
    assert.ok(line.startsWith('            '), 'unexpected script indentation');
    return line.slice(12);
  }).join('\n');
  assert.ok(!script.includes('${{'), 'untrusted expression interpolation');
  return new AsyncFunction('github', 'context', 'core', script);
}
const assign = workflow('issue-assignment.yml');
const welcome = workflow('first-pr-welcome.yml');
const thanks = workflow('merged-thanks.yml');
const repo = { owner: 'kunalraha-ai', repo: 'GrowthSent' };
const contributor = {id: 123, login: 'example-dev', type: 'User'};
const owner = {id: 456, login: repo.owner, type: 'User'};
const issue = {number: 50, state: 'open', locked: false, assignees: [], labels: [{name: 'good first issue'}]};
function harness(payload, {comments = [], pulls = [], latest = issue, freshComment = payload.comment, failPulls = false, ignoreAssignment = false} = {}) {
  const calls = { assigned: [], posted: [], warnings: [] };
  const github = { rest: { issues: {
    listComments: async () => ({data: comments}),
    createComment: async input => { calls.posted.push(input); return {data:{}}; },
    getComment: async () => ({data: freshComment}),
    get: async () => ({data: latest}),
    addAssignees: async input => {
      calls.assigned.push(input);
      return {data:{assignees: ignoreAssignment ? [] : [contributor]}};
    }
  }, pulls: { list: async () => { if(failPulls) throw Error('mock failure'); return {data: pulls}; }}},
  paginate: async (method, params) => (await method(params)).data };
  const core = {info(){}, warning(message){calls.warnings.push(message);}, setFailed(message){throw Error(message);}};
  return {calls, run: fn => fn(github,{repo,payload:{...payload, repository:{owner}}},core)};
}
const requestPayload = (body, user = contributor, item=issue) => ({
  action:'created', issue:item, comment:{id:11,body,user}
});
for (const request of ['/assign','Please assign me','Could you assign me to this issue?', 'My plan: test locally.\n/assign']) {
  test('explicit claim: '+request, async () => {
    const h = harness(requestPayload(request)); await h.run(assign);
    assert.deepEqual(h.calls.assigned,[{...repo,issue_number:50,assignees:[contributor.login]}]);
  });
}
for (const text of ['I am curious about this','do not assign me','assign another user','> /assign','\x60\x60\x60\n/assign\n\x60\x60\x60','<!-- /assign -->','/assign @other']) {
  test('ignore non-claim: '+text, async () => {
    const h = harness(requestPayload(text)); await h.run(assign);
    assert.deepEqual(h.calls.assigned,[]);
  });
}
test('assignment skips occupied, closed, unlocked unrelated, PR and edited request', async () => {
  for (const latest of [{...issue,assignees:[owner]}, {...issue,state:'closed'}, {...issue,labels:[]}, {...issue,pull_request:{}}, {...issue,locked:true}]) {
    const h=harness(requestPayload('/assign'),{latest}); await h.run(assign); assert.equal(h.calls.assigned.length,0);
  }
  const p=requestPayload('/assign'); const h=harness(p,{freshComment:{...p.comment,body:'withdrawn'}});
  await h.run(assign); assert.equal(h.calls.assigned.length,0);
});
test('assignment skips bot and warns if GitHub refuses', async()=>{
  const b=harness(requestPayload('/assign',{login:'bot[bot]',type:'Bot',id:99}));await b.run(assign);assert.equal(b.calls.assigned.length,0);
  const h=harness(requestPayload('/assign'),{ignoreAssignment:true}); await h.run(assign); assert.equal(h.calls.warnings.length,1);
});
const pr = {number:60,user:contributor,author_association:'FIRST_TIME_CONTRIBUTOR',base:{ref:'main'},merged:true,merged_at:'2026-12-25T14:00:00Z'};
test('welcome first PR once; no star requirement', async()=>{
  const h=harness({pull_request:pr},{pulls:[pr]}); await h.run(welcome);
  assert.equal(h.calls.posted.length,1); assert.match(h.calls.posted[0].body,/first pull request/); assert.match(h.calls.posted[0].body,/never required/);
  const r=harness({pull_request:pr},{pulls:[pr],comments:[{user:{type:'Bot',login:'github-actions[bot]'},body:h.calls.posted[0].body}]});
  await r.run(welcome); assert.equal(r.calls.posted.length,0);
});
test('welcome skips returning contributors and owner',async()=>{
  const h=harness({pull_request:pr},{pulls:[{...pr,number:59},pr]});await h.run(welcome);assert.equal(h.calls.posted.length,0);
  const k=harness({pull_request:{...pr, user:owner,author_association:'OWNER'}});await k.run(welcome);assert.equal(k.calls.posted.length,0);
});
test('merge message accurate first vs returning, ignores closed-unmerged',async()=>{
  const h=harness({pull_request:pr},{pulls:[pr]});await h.run(thanks);assert.match(h.calls.posted[0].body,/first GrowthSent PR has been merged/);
  const old={...pr, number:57,merged_at:'2026-12-24T21:00:00Z'};
  const r=harness({pull_request:pr},{pulls:[old,pr]});await r.run(thanks);assert.match(r.calls.posted[0].body,/Merged! Thanks/);assert.doesNotMatch(r.calls.posted[0].body,/first GrowthSent PR/);
  const n=harness({pull_request:{...pr,merged:false}});await n.run(thanks);assert.equal(n.calls.posted.length,0);
});
test('merge fallback and duplicate prevention',async()=>{
  const h=harness({pull_request:pr},{failPulls:true});await h.run(thanks);assert.match(h.calls.posted[0].body,/Merged! Thanks/);
  const r=harness({pull_request:pr},{comments:[{user:{type:'Bot',login:'github-actions[bot]'},body:h.calls.posted[0].body}]});
  await r.run(thanks);assert.equal(r.calls.posted.length,0);
});

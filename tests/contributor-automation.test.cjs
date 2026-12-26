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
function harness(payload, {comments = [], pulls = [], latest = issue, freshComment = payload.comment, failPulls = false, ignoreAssignment = false, beginnerIssues = [], issueEvents = [], historyFailure = false, finalIssue = latest} = {}) {
  const calls = { assigned: [], posted: [], warnings: [] };
  let issueReads = 0;
  const github = { rest: { issues: {
    listForRepo: async (params) => { assert.equal(params.state, 'all'); assert.equal(params.labels, 'good first issue'); if(historyFailure === true) throw Error('history unavailable'); return {data: beginnerIssues}; },
    listComments: async (params) => ({data: Array.isArray(comments) ? comments : comments[params.issue_number] ?? []}),
    createComment: async input => { calls.posted.push(input); return {data:{}}; },
    getComment: async () => ({data: freshComment}),
    get: async () => ({data: ++issueReads === 1 ? latest : finalIssue}),
    addAssignees: async input => {
      calls.assigned.push(input);
      return {data:{assignees: ignoreAssignment ? [] : [contributor]}};
    }
  }, pulls: { list: async () => { if(failPulls) throw Error('mock failure'); return {data: pulls}; }}},
  paginate: async (method, params) => {
    if (method === 'GET /repos/{owner}/{repo}/issues/events') { if (historyFailure === 'events') throw Error('events unavailable'); return issueEvents; }
    return (await method(params)).data;
  } };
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
const now = new Date().toISOString();
const earlier = new Date(Date.now() - 3600000).toISOString();
const pr = {number:60,user:contributor,author_association:'FIRST_TIME_CONTRIBUTOR',base:{ref:'main'},state:'open',created_at:now,merged_at:null,locked:false};
const merged = {...pr,state:'closed',merged_at:now};
const bot = body => ({user:{type:'Bot',login:'github-actions[bot]'},body});
test('welcome first PR once; no star requirement', async()=>{
  const h=harness({}, {pulls:[pr]}); await h.run(welcome);
  assert.equal(h.calls.posted.length,1); assert.match(h.calls.posted[0].body,/first pull request/); assert.match(h.calls.posted[0].body,/never required/);
  const r=harness({}, {pulls:[pr],comments:[bot(h.calls.posted[0].body)]});
  await r.run(welcome); assert.equal(r.calls.posted.length,0);
});
test('welcome skips returning contributors, closed PRs, owner, bots, wrong base and stale PRs',async()=>{
  const old={...pr,number:59, state:'closed',created_at:earlier};
  const h=harness({}, {pulls:[old,pr]});await h.run(welcome);assert.equal(h.calls.posted.length,0);
  for (const candidate of [merged,{...pr,user:owner,author_association:'OWNER'},{...pr,user:{...contributor,type:'Bot'}},{...pr,base:{ref:'dev'}},{...pr,locked:true},{...pr,created_at:'2020-01-01T00:00:00Z'},{...pr,user:{...contributor,login:'bad@name'}}]) {
    const k=harness({}, {pulls:[candidate]});await k.run(welcome);assert.equal(k.calls.posted.length,0);
  }
});
test('contributor-supplied marker cannot suppress welcome or thanks',async()=>{
  for (const [fn,candidate,marker] of [[welcome,pr,'<!-- growthsent:welcome-first-pr:v1 -->'],[thanks,merged,'<!-- growthsent:merged-thank-you:v1 -->']]) {
    const h=harness({}, {pulls:[candidate],comments:[{user:contributor,body:marker}]});await h.run(fn);assert.equal(h.calls.posted.length,1);
  }
});
test('merge message accurately distinguishes first from returning; ignores closed-unmerged',async()=>{
  const h=harness({}, {pulls:[merged]});await h.run(thanks);assert.match(h.calls.posted[0].body,/first GrowthSent PR has been merged/);
  const old={...merged,number:57,merged_at:'2020-01-01T00:00:00Z'};
  const r=harness({}, {pulls:[old,merged]});await r.run(thanks);assert.equal(r.calls.posted.length,1);assert.match(r.calls.posted[0].body,/Merged! Thanks/);assert.doesNotMatch(r.calls.posted[0].body,/first GrowthSent PR/);
  const n=harness({}, {pulls:[{...merged,merged_at:null}]});await n.run(thanks);assert.equal(n.calls.posted.length,0);
});
test('merge ignores old, locked, nonhuman, wrong-target and internal PRs',async()=>{
  for(const candidate of [{...merged,merged_at:'2020-01-01T00:00:00Z'},{...merged,locked:true},{...merged,user:{...contributor,type:'Bot'}},{...merged,base:{ref:'dev'}},{...merged,user:owner,author_association:'OWNER'},{...merged,author_association:'MEMBER'}]) {
    const k=harness({}, {pulls:[candidate]});await k.run(thanks);assert.equal(k.calls.posted.length,0);
  }
});
test('same-second merges only congratulate the first once; closed unmerged is not a previous merge',async()=>{
  const old={...merged,number:57}, prior={...merged,number:56,merged_at:null};
  const h=harness({}, {pulls:[prior,old,merged]});await h.run(thanks);
  assert.equal(h.calls.posted.length,2);assert.match(h.calls.posted[0].body,/first GrowthSent PR/);assert.match(h.calls.posted[1].body,/Merged! Thanks/);
});
test('merge backfill, idempotency and separate conversations',async()=>{
  const another={...merged,number:61,user:{...contributor,id:789,login:'another-dev'}};
  const h=harness({}, {pulls:[merged,another]});await h.run(thanks);assert.equal(h.calls.posted.length,2);
  const r=harness({}, {pulls:[merged,another],comments:{60:[bot(h.calls.posted[0].body)],61:[]}});
  await r.run(thanks);assert.equal(r.calls.posted.length,1);assert.equal(r.calls.posted[0].issue_number,61);
});
test('no comments when discovery fails; next scan can retry',async()=>{
  for(const fn of [welcome,thanks]) {
    const h=harness({}, {failPulls:true});await assert.rejects(()=>h.run(fn));assert.equal(h.calls.posted.length,0);
  }
});
test('workflows use only trusted main events and metadata-only scripts',()=>{
  for(const name of ['first-pr-welcome.yml','merged-thanks.yml']){
    const yaml=fs.readFileSync(path.join(__dirname,'../.github/workflows',name),'utf8');
    assert.doesNotMatch(yaml,/pull_request_target|actions\/checkout|\srun:/);
    assert.match(yaml,/schedule:/);assert.match(yaml,/workflow_dispatch:/);assert.match(yaml,/push:/);
    assert.match(yaml,/github\.ref == 'refs\/heads\/main'/);assert.match(yaml,/pull-requests: write/);
  }
});

test('lifetime slot denies a second beginner issue even after closing the first', async () => {
  for (const state of ['open','closed']) {
    const h=harness(requestPayload('/assign'),{beginnerIssues:[{...issue,number:12,state,assignees:[contributor]}]});
    await h.run(assign); assert.equal(h.calls.assigned.length,0); assert.equal(h.calls.posted.length,1);assert.match(h.calls.posted[0].body,/one in total/);
  }
});
test('lifetime slot survives unassignment, label removal and username changes', async () => {
  const old={...issue,number:12,labels:[],state:'closed'};
  const history=[{event:'assigned',issue:old,assignee:{...contributor,login:'previous-name'}},{event:'unassigned',issue:old,assignee:contributor},{event:'unlabeled',issue:old,label:{name:'good first issue'}}];
  const h=harness(requestPayload('/assign'),{issueEvents:history});await h.run(assign);assert.equal(h.calls.assigned.length,0);assert.equal(h.calls.posted.length,1);
});
test('release without closing still consumes the slot; another contributor remains eligible', async () => {
  const old={...issue,number:12};
  const event={event:'assigned',issue:old,assignee:contributor};
  const h=harness(requestPayload('/assign'),{beginnerIssues:[old],issueEvents:[event]});await h.run(assign);assert.equal(h.calls.assigned.length,0);
  const other={...contributor,id:789,login:'second-dev'};
  const k=harness(requestPayload('/assign',other),{beginnerIssues:[old],issueEvents:[event]});await k.run(assign);assert.equal(k.calls.assigned.length,1);assert.equal(k.calls.assigned[0].assignees[0],other.login);
});
test('regular issues and pull requests do not consume a beginner slot',async()=>{
  const regular={...issue,number:12,labels:[{name:'bug'}]};
  const prIssue={...issue,number:13,pull_request:{}};
  const h=harness(requestPayload('/assign'),{beginnerIssues:[{...prIssue,assignees:[contributor]}],issueEvents:[{event:'assigned',issue:regular,assignee:contributor},{event:'assigned',issue:prIssue,assignee:contributor}]});
  await h.run(assign);assert.equal(h.calls.assigned.length,1);
});
test('repeat denial only posts once per contributor and issue',async()=>{
  const prior={...issue,number:12,assignees:[contributor]};
  const h=harness(requestPayload('/assign'),{beginnerIssues:[prior]});await h.run(assign);
  const body=h.calls.posted[0].body;
  const r=harness(requestPayload('/assign'),{beginnerIssues:[prior],comments:[{user:{type:'Bot',login:'github-actions[bot]'},body}]});await r.run(assign);assert.equal(r.calls.posted.length,0);assert.equal(r.calls.assigned.length,0);
  const f=harness(requestPayload('/assign'),{beginnerIssues:[prior],comments:[{user:contributor,body}]});await f.run(assign);assert.equal(f.calls.posted.length,1);
});
test('fail closed if either historic lookup fails',async()=>{
  for(const historyFailure of [true,'events']) {
    const h=harness(requestPayload('/assign'),{historyFailure});await assert.rejects(()=>h.run(assign));assert.equal(h.calls.assigned.length,0);assert.equal(h.calls.posted.length,0);
  }
});
test('recheck the target after historical lookup before assigning',async()=>{
  const h=harness(requestPayload('/assign'),{finalIssue:{...issue,assignees:[owner]}});
  await h.run(assign);assert.equal(h.calls.assigned.length,0);
});
test('global queued claim concurrency serializes different issues and same-user requests',()=>{
  const yaml=fs.readFileSync(path.join(__dirname,'../.github/workflows','issue-assignment.yml'),'utf8');
  assert.match(yaml,/group: growthsent-issue-claim-global/);assert.match(yaml,/queue: max/);assert.match(yaml,/cancel-in-progress: false/);
  assert.doesNotMatch(yaml,/group:.*event\.issue\.number/);
});

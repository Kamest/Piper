import './_sandbox.mjs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { references, terminalReferences, referenceProjects, mentionedProjects, piperUrl, piperTarget, relativeFile, fileMatches, gitlabUrl, referenceUrl, sessionScope, markdownText, fileUrlReference } from '../../piper/web/dist/references.js';

import { projectFileTargets } from '../../piper/web/dist/references.js';

test('terminal hard wraps reconstruct only continuous file and URL tokens, with displayed offsets', () => {
  const text = 'Open helper-\n  kit/.gitlab-ci.yml and development/feedback-\n  companion-ci.patch.\nSee https://example.com/long-\n  reference?q=one&\n  page=2.';
  const hits = terminalReferences(text);
  assert.deepEqual(hits.map(x => x.ref), [
    {kind:'file',path:'helper-kit/.gitlab-ci.yml',line:0},
    {kind:'file',path:'development/feedback-companion-ci.patch',line:0},
    {kind:'url',url:'https://example.com/long-reference?q=one&page=2'},
  ]);
  assert.equal(text.slice(hits[0].start,hits[0].end),'helper-\n  kit/.gitlab-ci.yml');
  assert.equal(hits[0].text,'helper-kit/.gitlab-ci.yml');
  assert.deepEqual(terminalReferences('src/first.ts\n  src/second.ts').map(x=>x.ref.path),['src/first.ts','src/second.ts']);
  assert.deepEqual(terminalReferences('A well-\n  known sentence.\n\nNext paragraph.').map(x=>x.ref),[]);
  assert.deepEqual(terminalReferences('src/\n\n  next.ts').map(x=>x.ref.path),['src/','next.ts']);
  assert.deepEqual(terminalReferences('https://example.com/first\n  https://other.example/second').map(x=>x.ref.url),['https://example.com/first','https://other.example/second']);
});

test('a terminal-width hard break can split inside a token, but ordinary newlines cannot', () => {
  const text = 'src/VeryLongCompo\n  nent.java:12';
  assert.deepEqual(terminalReferences(text, new Set([text.indexOf('\n')])).map(x=>x.ref),[{kind:'file',path:'src/VeryLongComponent.java',line:12}]);
  assert.notDeepEqual(terminalReferences(text).map(x=>x.ref),[{kind:'file',path:'src/VeryLongComponent.java',line:12}]);
  // A prose word ending at the edge is indistinguishable from a split first segment: the join is tried first,
  // the part on the next row stays the fallback, so both readings open.
  const prose = 'Please open the\n  src/second.ts';
  assert.deepEqual(terminalReferences(prose, new Set([prose.indexOf('\n')])).map(x=>x.ref), [{kind:'file',path:'thesrc/second.ts',line:0,fallback:'src/second.ts'}]);
  assert.deepEqual(terminalReferences(prose).map(x=>x.ref.path), ['src/second.ts'], 'not at the edge: no join');
  const separate = 'src/first.ts\n  src/second.ts';
  assert.deepEqual(terminalReferences(separate, new Set([separate.indexOf('\n')])).map(x=>x.ref.path), ['src/first.ts','src/second.ts']);
});

test('a CLI break inside the first path segment keeps one reference, with the trailing colon outside it', () => {
  // reported: "- … in dev" | "  elopment/all-projects-session/:" opened "elopment/all-projects-session"
  const text = '- The screenshots are saved in dev\n  elopment/all-projects-session/:\n  before-picker.png,';
  const hits = terminalReferences(text, new Set([text.indexOf('\n')]));
  assert.deepEqual(hits[0].ref, {kind:'file',path:'development/all-projects-session/',line:0,fallback:'elopment/all-projects-session/'});
  assert.equal(text.slice(hits[0].start, hits[0].end), 'dev\n  elopment/all-projects-session/');
  assert.deepEqual(hits.slice(1).map(x=>x.ref.path), ['before-picker.png']);
  const slash = 'see development/all-\n  projects-session/:';
  assert.deepEqual(terminalReferences(slash).map(x=>x.ref), [{kind:'file',path:'development/all-projects-session/',line:0}], 'a punctuation break is certain, no fallback');
  const file = 'see the file README.md\n  src/a.ts';
  assert.deepEqual(terminalReferences(file, new Set([file.indexOf('\n')])).map(x=>x.ref.path), ['README.md','src/a.ts'], 'a complete file name never joins');
  // A full path row followed by a sentence used to append the sentence's first word to the path.
  const sentence = '● Draft: /Users/u/acme/development/1234-terminal-note.md.\n  Do not share the draft yet.';
  assert.deepEqual(terminalReferences(sentence, new Set([sentence.indexOf('\n')])).map(x=>x.ref.path),
    ['/Users/u/acme/development/1234-terminal-note.md'], 'a full stop after a complete file name ends the reference');
  const notes = 'see development/notes.\n  Do it now';
  assert.deepEqual(terminalReferences(notes, new Set([notes.indexOf('\n')])).map(x=>x.ref.path),
    ['development/notes'], 'a capitalised word after a full stop starts a sentence');
  const split = 'see src/app.\n  ts:4';
  assert.deepEqual(terminalReferences(split, new Set([split.indexOf('\n')])).map(x=>x.ref),
    [{kind:'file',path:'src/app.ts',line:4}], 'a name broken at its dot still joins');
});

test('terminal-width breaks preserve standalone GitLab issue and MR boundaries after URLs and paths', () => {
  const url = 'https://example.com/' + 'x'.repeat(48);
  assert.equal(url.length, 68);
  const path = 'src/' + 'LongComponent'.repeat(5);
  for (const left of [url, path, url + '/', 'src/']) {
    for (const token of ['#12', '!34', 'acme/other#12', 'acme/sub/other!34']) {
      const text = left + '\n  ' + token + '.\nNext line';
      const hits = terminalReferences(text, new Set([left.length]));
      const issue = references(token)[0].ref;
      assert.deepEqual(hits.map(hit=>hit.ref), [
        left.startsWith('https:') ? {kind:'url',url:left} : {kind:'file',path:left,line:0}, issue,
      ], text);
      assert.equal(hits[1].text, token);
      assert.equal(text.slice(hits[1].start, hits[1].end), token);
    }
  }
});

test('terminal hard wraps still join URL fragments and query continuations', () => {
  for (const [left, right] of [
    ['https://example.com/page', '#section'],
    ['https://example.com/page#', '12'],
    ['https://example.com/page?query=', 'value#section'],
    ['https://example.com/page?query=value&', 'page=2'],
  ]) {
    const text = left + '\n  ' + right;
    assert.deepEqual(terminalReferences(text, new Set([left.length])).map(hit=>hit.ref), [
      {kind:'url',url:left + right},
    ], text);
  }
});

test('registered project names resolve relative sibling references without escaping or choosing ambiguous roots', () => {
  const projects = [{key:'acme/helper-kit',path:'/projects/helper-kit'},{key:'other/helper-kit',path:'/other/helper-kit'}];
  assert.deepEqual(projectFileTargets('helper-kit/.gitlab-ci.yml',projects),[
    {project:'acme/helper-kit',path:'/projects/helper-kit/.gitlab-ci.yml'},
    {project:'other/helper-kit',path:'/other/helper-kit/.gitlab-ci.yml'},
  ]);
  assert.deepEqual(projectFileTargets('acme/helper-kit/src/a.ts',projects),[{project:'acme/helper-kit',path:'/projects/helper-kit/src/a.ts'}]);
  for(const text of ['helper-kit/../private.txt','../helper-kit/a.ts','/helper-kit/a.ts','helper-kit-other/a.ts']) assert.deepEqual(projectFileTargets(text,projects),[]);
});

test('terminal references include full web and local file URLs without parsing embedded issue numbers', () => {
  const text = 'See https://example.com/acme/base/-/issues/12 and file:///fixtures/my%20report.md#L8.';
  assert.deepEqual(terminalReferences(text).map(x => x.ref), [
    {kind:'url',url:'https://example.com/acme/base/-/issues/12'},
    {kind:'file',path:'/fixtures/my report.md',line:8},
  ]);
  assert.deepEqual(terminalReferences('file://other-host/secret.txt'), []);
});

test('issue project resolution respects explicit references, the linked issue and other granted repositories', () => {
  const session = {gitlab:['acme/app'],gitlab_extra:['acme/base'],issue:{gl:'acme/base',iid:12,type:'issue'}};
  const ref = {kind:'gitlab',resource:'issues',id:'12'};
  assert.deepEqual(referenceProjects({...ref,project:'other/repo'}, session), ['other/repo']);
  assert.deepEqual(referenceProjects(ref, session), ['acme/base']);
  assert.deepEqual(referenceProjects({...ref,id:'13'}, session), ['acme/app','acme/base']);
  assert.deepEqual(referenceProjects({...ref,resource:'merge_requests'}, session), ['acme/app','acme/base']);
  assert.deepEqual(referenceProjects(ref,{gitlab:['acme/app'],gitlab_extra:['acme/app']}), ['acme/app']);
});

test('a project that keeps its issues elsewhere opens issues there and merge requests in its repository', () => {
  const session = {gitlab:['acme/portal','acme/tracker'],issue_projects:['acme/tracker'],issue:null};
  const ref = {kind:'gitlab',resource:'issues',id:'44'};
  assert.deepEqual(referenceProjects(ref, session), ['acme/tracker']);
  assert.deepEqual(referenceProjects({...ref,resource:'merge_requests'}, session), ['acme/portal']);
  assert.deepEqual(referenceProjects({...ref,resource:'pipelines'}, session), ['acme/portal']);
  assert.deepEqual(referenceProjects({...ref,project:'acme/portal'}, session), ['acme/portal']);
  assert.deepEqual(referenceProjects(ref, {...session,issue_projects:['other/unscoped']}), ['acme/portal','acme/tracker']);
});

test('a bare #N opens the project the same output already named with that number', () => {
  const text = 'Reported in <https://gitlab.example.com/acme/ui-\n  kit/-/work_items/2456> and acme/lib!77.\nIssue #2456 is the same bug; see acme/other#9 and https://github.com/acme/x/issues/31.';
  const mentioned = mentionedProjects(text, 'gitlab.example.com');
  assert.deepEqual(mentioned, [
    {project:'acme/ui-kit',resource:'issues',id:'2456'},
    {project:'acme/lib',resource:'merge_requests',id:'77'},
    {project:'acme/other',resource:'issues',id:'9'},
  ]);
  const session = {gitlab:['acme/portal'],issue:null};
  const issue = {kind:'gitlab',resource:'issues',id:'2456'};
  assert.deepEqual(referenceProjects(issue, session, mentioned), ['acme/ui-kit']);
  assert.deepEqual(referenceProjects(issue, session, mentionedProjects(text, 'https://gitlab.example.com/')), ['acme/ui-kit']);
  assert.deepEqual(referenceProjects({...issue,id:'77'}, session, mentioned), ['acme/portal'], 'an MR with the number is no issue');
  assert.deepEqual(referenceProjects({...issue,resource:'merge_requests',id:'77'}, session, mentioned), ['acme/lib']);
  assert.deepEqual(referenceProjects({...issue,project:'acme/portal'}, session, mentioned), ['acme/portal'], 'an explicit project wins');
  const linked = {...session,issue:{gl:'acme/portal',iid:2456,type:'issue'}};
  assert.deepEqual(referenceProjects(issue, linked, mentioned), ['acme/portal'], 'the linked issue wins');
  const both = mentionedProjects(text + '\nalso https://gitlab.example.com/acme/portal/-/issues/2456', 'gitlab.example.com');
  assert.deepEqual(referenceProjects(issue, session, both), ['acme/ui-kit','acme/portal'], 'two named projects: a choice');
  assert.deepEqual(mentionedProjects('https://elsewhere.example.org/acme/ui-kit/-/issues/2456', 'gitlab.example.com'), [], 'another host');
});

// what a click on every number in `text` opens; `output` = the rest of the session's terminal
const opens = (session, text, output = text) => references(text).filter(x => x.ref.kind === 'gitlab').map(({ref}) =>
  referenceProjects(ref, session, mentionedProjects(output, 'gitlab.example.com', session))
    .map(p => referenceUrl('gitlab.example.com', p, ref.resource, ref.id)));
const hub = (repo, path) => `https://github.com/${repo}/${path}`;
const lab = (project, path) => `https://gitlab.example.com/${project}/-/${path}`;

test('a session of a GitHub repository opens its numbers on GitHub', () => {
  const session = {gitlab:[],github:['Acme/Shop'],issue:null};
  assert.deepEqual(opens(session, 'PR #20, issue 22, !9 and pipeline 1234567'), [
    [hub('Acme/Shop','issues/20')], [hub('Acme/Shop','issues/22')], [hub('Acme/Shop','pull/9')], [hub('Acme/Shop','actions/runs/1234567')]]);
  assert.deepEqual(opens(session, 'acme/shop#20 other/lib#3 github.com/acme/kit#4'),
    [[hub('Acme/Shop','issues/20')], [hub('other/lib','issues/3')], [hub('acme/kit','issues/4')]], 'an explicit repository');
  assert.deepEqual(opens(session, 'acme/group/app#4'), [[lab('acme/group/app','issues/4')]], 'GitHub has no nested groups');
  // the linked issue: a pull request and an issue share one sequence of numbers
  for (const type of ['issue','mr']) assert.deepEqual(opens({...session,issue:{gl:'gh:acme/kit',iid:22,type}}, '#22 #23'),
    [[hub('acme/kit','issues/22')], [hub('Acme/Shop','issues/23')]]);
});

test('a bare number opens the GitHub repository the output already named with it', () => {
  const session = {gitlab:[],github:['Acme/Shop'],issue:null};
  assert.deepEqual(opens(session, '#31', 'See https://github.com/acme/kit/issues/31.'), [[hub('acme/kit','issues/31')]]);
  assert.deepEqual(opens(session, '#31', 'Merged https://github.com/acme/kit/pull/31/files'), [[hub('acme/kit','issues/31')]]);
  assert.deepEqual(opens(session, '#31', 'Failed: https://github.com/acme/kit/actions/runs/31'), [[hub('Acme/Shop','issues/31')]], 'a run is no issue');
  assert.deepEqual(opens(session, '#20', 'https://github.com/acme/shop/pull/20 is ACME/shop#20'), [[hub('acme/shop','issues/20')]], 'one repository, any case');
  assert.deepEqual(opens(session, '#31', 'https://github.example.org/acme/kit/issues/31'), [[hub('Acme/Shop','issues/31')]], 'another host');
  // a URL also tells the forge of a short reference
  const both = {gitlab:['acme/app'],github:['acme/shop'],issue:null};
  assert.deepEqual(opens(both, 'acme/kit#5', 'https://github.com/acme/kit/pull/1 then acme/kit#5'), [[hub('acme/kit','issues/5')]]);
  assert.deepEqual(opens(both, 'acme/kit#5', 'https://gitlab.example.com/acme/kit/-/issues/1 then acme/kit#5'), [[lab('acme/kit','issues/5')]]);
});

test('a session with GitLab and GitHub repositories offers both, unless the number tells', () => {
  const session = {gitlab:['acme/app'],github:['acme/shop'],issue:null};
  assert.deepEqual(opens(session, '#5'), [[lab('acme/app','issues/5'), hub('acme/shop','issues/5')]]);
  assert.deepEqual(opens(session, '!5'), [[lab('acme/app','merge_requests/5')]], '!N is GitLab notation');
  // ... also with that number named or linked on GitHub, and for a repository on either forge
  assert.deepEqual(opens(session, '!5', 'https://github.com/acme/shop/issues/5'), [[lab('acme/app','merge_requests/5')]]);
  assert.deepEqual(opens({...session,issue:{gl:'gh:acme/shop',iid:5,type:'issue'}}, '!5 #5'), [[lab('acme/app','merge_requests/5')], [hub('acme/shop','issues/5')]]);
  assert.deepEqual(opens(session, 'acme/kit!5'), [[lab('acme/kit','merge_requests/5')]]);
  assert.deepEqual(opens(session, 'acme/shop!5'), [[hub('acme/shop','pull/5')]], 'a repository known to be on GitHub wins over the notation');
  assert.deepEqual(opens({...session,github:['acme/app']}, 'acme/app!5 acme/app#5'), [[lab('acme/app','merge_requests/5')], [lab('acme/app','issues/5'), hub('acme/app','issues/5')]], 'a mirror');
  assert.deepEqual(opens(session, 'acme/app#5 acme/shop#5'), [[lab('acme/app','issues/5')], [hub('acme/shop','issues/5')]]);
  assert.deepEqual(opens(session, 'acme/kit#5'), [[lab('acme/kit','issues/5'), hub('acme/kit','issues/5')]]);
  // the code on GitHub, the issues in a GitLab project
  const tracker = {gitlab:['acme/tracker'],issue_projects:['acme/tracker'],github:['acme/shop'],issue:null};
  assert.deepEqual(opens(tracker, '#5 !6 pipeline 7'),
    [[lab('acme/tracker','issues/5'), hub('acme/shop','issues/5')], [hub('acme/shop','pull/6')], [hub('acme/shop','actions/runs/7')]]);
  const gitlabOnly = {gitlab:['acme/app'],github:[],issue:null};
  assert.deepEqual(opens(gitlabOnly, '#5 !6 other/lib#7'), [[lab('acme/app','issues/5')], [lab('acme/app','merge_requests/6')], [lab('other/lib','issues/7')]]);
});

test('GitHub Enterprise repositories keep their host', () => {
  const session = {gitlab:[],github:['github.example.org/acme/shop'],issue:null};
  const ghe = path => 'https://github.example.org/' + path;
  assert.deepEqual(opens(session, '#5 acme/shop#6 acme/kit#7 github.example.org/acme/kit#8'),
    [[ghe('acme/shop/issues/5')], [ghe('acme/shop/issues/6')], [ghe('acme/kit/issues/7')], [ghe('acme/kit/issues/8')]]);
  assert.deepEqual(opens(session, '#9', 'https://github.example.org/acme/kit/pull/9'), [[ghe('acme/kit/issues/9')]]);
  assert.deepEqual(opens({...session,github:['github.example.org/acme/shop','ghe.example.net/acme/app']}, 'acme/kit#7'),
    [[ghe('acme/kit/issues/7'), 'https://ghe.example.net/acme/kit/issues/7']], 'two hosts: a choice, never github.com');
});

test('with the GitHub module off every number is GitLab\'s, as before', () => {
  const session = {gitlab:['acme/app'],github:undefined,issue:null};
  assert.deepEqual(opens(session, '#31 acme/shop#7', 'https://github.com/acme/kit/issues/31'), [[lab('acme/app','issues/31')], [lab('acme/shop','issues/7')]]);
  assert.deepEqual(opens({...session,issue:{gl:'gh:acme/shop',iid:22,type:'issue'}}, '#22'), [[lab('acme/app','issues/22')]]);
  assert.deepEqual(opens({gitlab:[],github:undefined,issue:null}, '#20'), [[]], 'nothing to open: the GUI says so');
});

test('a GitLab URL cannot smuggle in a GitHub repository or its host', () => {
  const output = 'https://gitlab.example.com/gh%3Agithub.example.org/acme/kit/-/issues/41 and https://gitlab.example.com/gh%3Aacme/kit/-/issues/41';
  for (const github of [undefined, [], ['acme/shop']]) assert.deepEqual(mentionedProjects(output, 'gitlab.example.com', {github}), []);
  assert.deepEqual(opens({gitlab:['acme/app'],github:undefined,issue:null}, '#41', output), [[lab('acme/app','issues/41')]]);
});

test('the choice keeps the order of the text', () => {
  const session = {gitlab:['acme/app'],github:undefined,issue:null};
  assert.deepEqual(opens(session, '#5', 'acme/lib#5, then https://gitlab.example.com/acme/kit/-/issues/5'), [[lab('acme/lib','issues/5'), lab('acme/kit','issues/5')]]);
});

test('the trusted origins complete what the session recorded', () => {
  const project = (gitlab, repo, more = {}) => ({gitlab,repo,...more});
  const session = {kind:'project',gitlab:[],github:[],issue:null,repo:'gh:Acme/Shop'}, on = ['github.com'];
  const own = [project([], 'gh:Acme/Shop')];
  // created while the module was off: no recorded repository
  assert.deepEqual(opens(sessionScope(session, own, on), '#20'), [[hub('Acme/Shop','issues/20')]]);
  assert.deepEqual(opens(sessionScope(session, [], on), '#20'), [[hub('Acme/Shop','issues/20')]], 'its project is another repository by now');
  assert.deepEqual(opens(sessionScope(session, [project([], 'gh:Acme/Shop', {github:['acme/upstream']})], on), '#20'), [[hub('acme/upstream','issues/20')]], 'projects.json wins');
  assert.deepEqual(opens(sessionScope({...session,github:['acme/start']}, own, on), '#20'), [[hub('acme/start','issues/20')]], 'the recorded one stays');
  assert.deepEqual(opens(sessionScope({...session,github:undefined,repo:undefined}, [project([])], on), '#20'), [[]], 'an older piperd names no origin');
  assert.deepEqual(opens(sessionScope({...session,gitlab:['acme/app'],repo:'acme/app'}, [project([], 'acme/app')], on), '#20'), [[lab('acme/app','issues/20')]], 'a GitLab checkout');
  // the module off: exactly the session's GitLab projects
  assert.deepEqual(opens(sessionScope({...session,gitlab:['acme/app'],github:['acme/shop']}, own, null), '#20 acme/shop#7'),
    [[lab('acme/app','issues/20')], [lab('acme/shop','issues/7')]]);
});

test('the Global agent and All projects know the repositories of every project', () => {
  const all = [{gitlab:[],repo:'acme/app'}, {gitlab:[],repo:'gh:acme/shop',issues:['acme/tracker']}, {gitlab:['acme/lib'],repo:'acme/fork'}];
  for (const kind of ['advisor','workspace']) {
    const session = {kind,gitlab:['acme/lib'],github:['acme/shop'],issue:null}, scope = sessionScope(session, all, ['github.com']);
    // a discovered GitLab project must not vanish next to GitHub; a tracker keeps issues only
    assert.deepEqual(opens(scope, '#5'), [[lab('acme/lib','issues/5'), lab('acme/app','issues/5'), lab('acme/tracker','issues/5'), hub('acme/shop','issues/5')]]);
    assert.deepEqual(opens(scope, '!5 acme/tracker#6'), [[lab('acme/lib','merge_requests/5'), lab('acme/app','merge_requests/5')], [lab('acme/tracker','issues/6')]]);
    assert.deepEqual(opens(sessionScope({...session,gitlab:[]}, [all[1], all[1]], ['github.com']), '#5'), [[lab('acme/tracker','issues/5'), hub('acme/shop','issues/5')]], 'a shared tracker once');
    assert.deepEqual(opens(sessionScope({...session,gitlab:[]}, all.slice(1,2), ['github.com']), '!5 pipeline 6'), [[hub('acme/shop','pull/5')], [hub('acme/shop','actions/runs/6')]]);
    assert.deepEqual(sessionScope({...session,github:[]}, all.slice(0,1), ['github.com']).gitlab, ['acme/lib'], 'no GitHub repository: as before');
  }
});

test('a link in Markdown names its repository whatever stands around it', () => {
  const session = {gitlab:[],github:['acme/shop'],issue:null}, url = 'https://github.com/acme/kit/pull/42';
  for (const md of [`See **[PR](${url})** for`, `| [PR](${url})|`, `_[PR](<${url}>)_,`, `__[PR](${url})__`, `([PR](${url})).`, `plain ${url} and`])
    assert.deepEqual(opens(session, '#42', markdownText(md + ' #42')), [[hub('acme/kit','issues/42')]], md);
  assert.equal(markdownText('[a](docs/a.md) and [b](#x)'), '[a](docs/a.md) and [b](#x)');
});

test('a URL on a configured GitHub host is recognized without a repository there', () => {
  const session = {kind:'project',gitlab:[],github:['acme/shop'],issue:null}, output = 'https://github.example.org/acme/kit/pull/31';
  assert.deepEqual(opens(sessionScope(session, [], ['github.com','github.example.org']), '#31 github.example.org/acme/kit#7 acme/lib#8', output),
    [['https://github.example.org/acme/kit/issues/31'], ['https://github.example.org/acme/kit/issues/7'], [hub('acme/lib','issues/8')]]);
  assert.deepEqual(opens(sessionScope(session, [], ['github.com']), '#31', output), [[hub('acme/shop','issues/31')]], 'not configured');
  assert.deepEqual(opens(sessionScope(session, [], ['GitHub.example.org:443']), '#31', output), [['https://github.example.org/acme/kit/issues/31']], 'spelled with the default port');
});

test('a GitHub address is built only from a repository and a number', () => {
  assert.equal(referenceUrl('gitlab.example.com','gh:acme/shop','issues','5'), hub('acme/shop','issues/5'));
  assert.equal(referenceUrl('','gh:acme/shop','issues','5'), hub('acme/shop','issues/5'), 'no GitLab server is needed');
  assert.equal(referenceUrl('gitlab.example.com','acme/app','issues','5'), gitlabUrl('gitlab.example.com','acme/app','issues','5'));
  for (const [project, id] of [['gh:acme','5'],['gh:acme/..','5'],['gh:../shop','5'],['gh:a@b/acme/shop','5'],['gh:x/acme/shop/more','5'],['gh:acme/shop','5/../..']])
    assert.throws(() => referenceUrl('gitlab.example.com', project, 'issues', id), /Invalid GitHub reference/, project);
});

const refs = text => references(text).map(x => x.ref);
test('paths without line numbers, stacktraces, quotes and Unicode are references', () => {
  assert.deepEqual(refs('src/A.java A.java:42:8 "docs/my report.md":7 src/français.ts Dockerfile .env src/'), [
    {kind:'file',path:'src/A.java',line:0}, {kind:'file',path:'A.java',line:42},
    {kind:'file',path:'docs/my report.md',line:7}, {kind:'file',path:'src/français.ts',line:0},
    {kind:'file',path:'Dockerfile',line:0}, {kind:'file',path:'.env',line:0}, {kind:'file',path:'src/',line:0},
  ]);
  assert.deepEqual(refs('at app.Foo.run(Foo.java:25) main.ts(12,3) README.md#L8'), [
    {kind:'file',path:'Foo.java',line:25}, {kind:'file',path:'main.ts',line:12}, {kind:'file',path:'README.md',line:8},
  ]);
  const text = 'See `src/a.ts:3` and docs/a.http';
  for (const span of references(text)) assert.equal(text.slice(span.start,span.end),span.text);
});
test('web URLs never yield misleading path, commit or issue references', () => {
  assert.deepEqual(refs('https://gitlab.test/g/r/-/issues/12 https://example.test/src/file.ts#L2'), []);
  assert.deepEqual(refs('file:///work/project/a.ts'), []);
});
test('GitLab short references retain resource and explicit project; pipelines are not issues', () => {
  assert.deepEqual(refs('#12 !34 pipeline #56 group/repo!7 issue 8 MR !9'), [
    {kind:'gitlab',resource:'issues',id:'12'}, {kind:'gitlab',resource:'merge_requests',id:'34'},
    {kind:'gitlab',resource:'pipelines',id:'56'}, {kind:'gitlab',resource:'merge_requests',id:'7',project:'group/repo'},
    {kind:'gitlab',resource:'issues',id:'8'}, {kind:'gitlab',resource:'merge_requests',id:'9'},
  ]);
  assert.equal(gitlabUrl('gitlab.test','g/sub/repo','pipelines','123'),'https://gitlab.test/g/sub/repo/-/pipelines/123');
  assert.throws(()=>gitlabUrl('javascript:alert(1)','g/r','issues','1'));
});
test('DB refs are qualified names or table/SQL cues; commit and session refs stay distinct', () => {
  assert.deepEqual(refs('SELECT * FROM public.users JOIN orders ON 1=1; tabulka inventory'), [
    {kind:'db',name:'public.users'}, {kind:'db',name:'orders'}, {kind:'db',name:'inventory'},
  ]);
  assert.deepEqual(refs('session ab123456 commit a12bc34'), [{kind:'session',id:'ab123456'},{kind:'commit',hash:'a12bc34'}]);
  assert.deepEqual(refs('ordinary text and 12345678'), []);
});
test('Piper URLs match exact trusted origins, including aliases, never unrelated localhost apps', () => {
  const here = 'https://piper.example/';
  const origins = ['http://localhost:17895', 'http://127.0.0.1:17895'];
  for (const url of ['/?session=ab12',here+'?view=files','http://localhost:17895/?view=db']) assert.ok(piperUrl(url,here,origins));
  for (const url of ['https://piper.example.evil/', 'https://piper.example@evil.test/', 'http://localhost:8080/', 'javascript:alert(1)', 'https://evil.test/?next='+here]) assert.equal(piperUrl(url,here,origins),null);
});
test('internal routes resolve query, hash and session paths without adopting a token', () => {
  assert.deepEqual(piperTarget(new URL('http://localhost:17895/?session=s1&view=files&path=src%2Fa.ts&line=23#token=ignored')), {
    session:'s1',view:'files',path:'src/a.ts',line:23,connection:'',table:'',commit:'',
  });
  assert.equal(piperTarget(new URL('https://piper.test/#/sessions/s2/http?path=a.http')).session,'s2');
  assert.equal(piperTarget(new URL('https://piper.test/sessions/s3/db?table=public.users')).table,'public.users');
});
test('mobile homepage is a web link while explicit Piper destinations and desktop aliases stay internal', () => {
  const here = 'https://piper.kamest.dev/?session=current', aliases = ['http://localhost:17895'];
  for (const url of ['https://piper.kamest.dev', 'https://piper.kamest.dev/', 'https://piper.kamest.dev/#'])
    assert.equal(piperUrl(url, here, aliases, true), null);
  for (const suffix of ['?session=fixture', '?view=convo', '#session=fixture', '#token=fixture', 'sessions/fixture/convo'])
    assert.ok(piperUrl('https://piper.kamest.dev/' + suffix, here, aliases, true));
  assert.ok(piperUrl('http://localhost:17895/', here, aliases, true));
  assert.ok(piperUrl('https://piper.kamest.dev/', here, aliases));
});
test('file resolution stays inside the emitting checkout and preserves ambiguous stacktrace matches', () => {
  assert.equal(relativeFile('/work/project/src/../a.ts','/work/project'),'a.ts');
  for (const path of ['../other/a.ts','/work/project-other/a.ts','/work/project/../../a.ts']) assert.equal(relativeFile(path,'/work/project'),null);
  assert.deepEqual(fileMatches(['src/A.java','test/A.java'],'A.java'),['src/A.java','test/A.java']);
  assert.deepEqual(fileMatches(['A.java','src/A.java'],'A.java'),['A.java']);
});


test('hash-like file names, emoji paths and quoted table names do not overlap', () => {
  assert.deepEqual(refs('src/deadbeef12.ts deadbeef12.ts docs/emoji-🎉.md'), [
    {kind:'file',path:'src/deadbeef12.ts',line:0}, {kind:'file',path:'deadbeef12.ts',line:0}, {kind:'file',path:'docs/emoji-🎉.md',line:0},
  ]);
  assert.deepEqual(refs('`users` commit deadbeef'), [{kind:'db',name:'users'},{kind:'commit',hash:'deadbeef'}]);
});


test('compiler and Python stacktrace references preserve diagnostic source positions', () => {
  assert.deepEqual(refs('[ERROR] src/App.java:[12,3] cannot find symbol'), [{kind:'file',path:'src/App.java',line:12,diagnostic:true}]);
  assert.deepEqual(refs('main.ts(8,2): error TS1001'), [{kind:'file',path:'main.ts',line:8,diagnostic:true}]);
  assert.deepEqual(refs('File "/work/app.py", line 32, in run'), [{kind:'file',path:'/work/app.py',line:32}]);
  assert.deepEqual(fileUrlReference('file:///work/app.js:12:3'),{kind:'file',path:'/work/app.js',line:12});
  assert.deepEqual(fileUrlReference('file:///work/my%20file.md#L8'),{kind:'file',path:'/work/my file.md',line:8});
  assert.throws(()=>fileUrlReference('file://other-host/work/a.js'));
});

test('counts and ratios are not file links', () => {
  assert.deepEqual(references('Hotovo 3/4, testy 10/10, 459/0/0/2, 100%/90%').filter(x => x.ref.kind === 'file'), []);
  assert.deepEqual(references('see 040390/040390_0.jpg').map(x => x.ref.path), ['040390/040390_0.jpg']);
});

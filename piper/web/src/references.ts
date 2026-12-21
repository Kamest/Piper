// Session output is untrusted text. Recognition never runs a request or a command;
// project-relative targets are resolved by the GUI only after the user's click.
export type Reference =
  | { kind: 'file'; path: string; line: number; diagnostic?: boolean; fallback?: string }
  | { kind: 'db'; name: string }
  | { kind: 'commit'; hash: string }
  // a number on a forge, in GitLab's words; which forge it is, referenceProjects decides on the click
  | { kind: 'gitlab'; resource: 'issues' | 'merge_requests' | 'pipelines'; id: string; project?: string }
  | { kind: 'session'; id: string };
export interface ReferenceSpan { start: number; end: number; text: string; ref: Reference }
export type TerminalLinkTarget = Extract<Reference, { kind: 'file' }> | { kind: 'url'; url: string };
type TerminalTarget = Reference | TerminalLinkTarget;
interface TerminalReferenceSpan extends Omit<ReferenceSpan, 'ref'> { ref: TerminalTarget; shorter?: TerminalLinkTarget }
const EXT = /\.(?:[cm]?[jt]sx?|java|kt|kts|py|go|rs|rb|php|c|h|cpp|hpp|cs|swift|scala|sh|bash|zsh|fish|sql|http|rest|json|jsonl|ya?ml|xml|toml|ini|cfg|conf|properties|env|lock|md|txt|log|csv|tsv|html?|css|scss|vue|svelte|gradle|patch|diff|png|jpe?g|gif|webp|svg|ico|bmp|pdf|zip|gz|xlsx?|docx?|pptx?)$/i;

/** Where a session's numbers live. `github` (`owner/repo`, `host/owner/repo` on GitHub Enterprise) is set only while the
 *  GitHub module is on; undefined = every number is GitLab's. A GitHub repository is returned as `gh:owner/repo`. */
export interface ReferenceScope {
  gitlab?: string[]; gitlab_extra?: string[]; issue_projects?: string[]; github?: string[] | undefined;
  issue?: { gl: string; iid: number; type: string } | null;
  /** GitLab projects that only keep issues, beside the `gitlab` ones of the Global agent (sessionScope) */
  trackers?: string[];
  /** the GitHub hosts of the settings: a URL on one is recognized also without a repository there */
  github_hosts?: string[];
}
type ForgeReference = Extract<Reference, { kind: 'gitlab' }>;
export interface Mention { project: string; resource: ForgeReference['resource']; id: string }

const GH = 'gh:', GITHUB = 'github.com';
export const onGithub = (project: string): boolean => project.startsWith(GH);

/** as URL.host writes it: lower case, https without its port */
const hostName = (host: string): string => host.toLowerCase().replace(/:443$/, '');
/** as github.split (piper/github.py): two parts are github.com, three name their host first */
function githubRepo(entry: string): { host: string; repo: string } {
  const parts = (onGithub(entry) ? entry.slice(GH.length) : entry).split('/');
  return parts.length > 2 ? { host: hostName(parts[0]!), repo: parts.slice(1).join('/') } : { host: GITHUB, repo: parts.join('/') };
}
const githubProject = (host: string, repo: string): string => GH + (host === GITHUB ? '' : host + '/') + repo;
/** the hosts of the scope's repositories */
const githubHosts = (scope: ReferenceScope): Set<string> => new Set((scope.github ?? []).map(r => githubRepo(r).host));
/** every host whose address is GitHub's */
const knownHosts = (scope: ReferenceScope): Set<string> =>
  scope.github ? new Set([GITHUB, ...githubHosts(scope), ...(scope.github_hosts ?? []).map(hostName)]) : new Set();

/** GitHub names are case-insensitive: Acme/Shop and acme/shop are one repository, spelled as first seen. */
function distinct(projects: string[]): string[] {
  const seen = new Set<string>();
  return projects.filter(p => {
    const { host, repo } = githubRepo(p), key = onGithub(p) ? `${GH}${host}/${repo}`.toLowerCase() : p;
    return !seen.has(key) && !!seen.add(key);
  });
}

interface ProjectRepos { gitlab: string[]; issues?: string[]; github?: string[]; repo?: string | null }
/** The repositories a session's numbers can mean; `hosts` = the GitHub hosts, null while the module is off. `projects`:
 *  its own project, every one for the Global agent and All projects. A session created while the module was off recorded
 *  no GitHub repository and those two know only the GitLab projects of projects.json - the trusted origins say the rest. */
export function sessionScope(session: ReferenceScope & { kind: string; repo?: string | null }, projects: ProjectRepos[], hosts: string[] | null): ReferenceScope {
  if (!hosts) return { ...session, github: undefined };
  // a repository from projects.json wins over the origin, on either forge
  const githubOrigin = (repo?: string | null) => repo && onGithub(repo) ? [repo.slice(GH.length)] : [];
  const gitlabOrigin = (repo?: string | null) => repo && !onGithub(repo) ? [repo] : [];
  const recorded = session.github ?? [];
  const known = projects.flatMap(p => p.github?.length ? p.github : githubOrigin(p.repo));
  if (session.kind === 'project') {
    const github = [recorded, known, githubOrigin(session.repo)].find(list => list.length) ?? [];
    return { ...session, github_hosts: hosts, github };
  }
  const github = [...recorded, ...known];
  if (!github.length) return { ...session, github_hosts: hosts, github };
  const gitlab = [...(session.gitlab ?? []), ...projects.flatMap(p => p.gitlab.length ? p.gitlab : gitlabOrigin(p.repo))];
  const trackers = distinct(projects.flatMap(p => p.issues ?? []).filter(t => !gitlab.includes(t)));
  return { ...session, github_hosts: hosts, github, gitlab, trackers };
}

/** "!N" and "MR N" are GitLab's words: where both forges are possible they mean its merge request. */
function inWordsOf(resource: Mention['resource'], projects: string[]): string[] {
  const gitlab = resource === 'merge_requests' ? projects.filter(p => !onGithub(p)) : [];
  return gitlab.length ? gitlab : projects;
}

/** `owner/repo#N` does not name its forge: a repository of the session, else one whose URL the output names, else
 *  wherever the session's repositories are - several forges are a choice. */
function namedProjects(project: string, resource: Mention['resource'], scope: ReferenceScope, mentioned: Mention[]): string[] {
  if (!scope.github) return [project];
  const hosts = githubHosts(scope), parts = project.split('/'), host = hostName(parts[0]!);
  if (parts.length === 3 && knownHosts(scope).has(host)) return [githubProject(host, parts.slice(1).join('/'))];
  const name = project.toLowerCase();
  const same = (p: string) => (onGithub(p) ? githubRepo(p).repo : p).toLowerCase() === name;
  const gitlab = [...(scope.gitlab ?? []), ...(scope.gitlab_extra ?? []), ...(scope.trackers ?? [])];
  const own = [...gitlab, ...scope.github.map(r => GH + r)].filter(same);
  if (own.length) return inWordsOf(resource, distinct(own));
  const named = mentioned.map(m => m.project).filter(same);
  if (named.length) return inWordsOf(resource, distinct(named));
  if (!hosts.size || parts.length !== 2) return [project];   // GitHub has no nested groups
  return inWordsOf(resource, [...(gitlab.length ? [project] : []), ...[...hosts].map(h => githubProject(h, project))]);
}

/** An explicit repository wins; otherwise a linked issue identifies its own number, never a same-number MR.
 *  A project that keeps its issues in another GitLab project (`issue_projects`) sends issues there and
 *  merge requests / pipelines to its own repositories. Several results are the user's choice. */
export function referenceProjects(ref: ForgeReference, session: ReferenceScope, mentioned: Mention[] = []): string[] {
  if (ref.project) return namedProjects(ref.project, ref.resource, session, mentioned);
  const all = [...new Set([...(session.gitlab ?? []), ...(session.gitlab_extra ?? [])])];
  const issues = (session.issue_projects ?? []).filter(g => all.includes(g));
  const code = all.filter(g => !issues.includes(g));
  const gitlab = ref.resource === 'issues' ? [...(issues.length ? issues : code), ...(session.trackers ?? [])] : code;
  const github = distinct((session.github ?? []).map(r => GH + r));
  // GitHub numbers issues and pull requests in one sequence: #12 is either, only a run differs. "!12" is GitLab's
  const githubToo = !!session.github && !(ref.resource === 'merge_requests' && gitlab.length);
  const means = (project: string, resource: Mention['resource'], id: string) => id === ref.id
    && (onGithub(project) ? githubToo && (resource === 'pipelines') === (ref.resource === 'pipelines') : resource === ref.resource);
  const issue = session.issue;
  if (issue && means(issue.gl, issue.type === 'mr' ? 'merge_requests' : 'issues', String(issue.iid))) return [issue.gl];
  // "#2456" after the output named acme/ui-kit/-/work_items/2456: the bare number means that project
  const named = distinct(mentioned.filter(m => means(m.project, m.resource, m.id)).map(m => m.project));
  if (named.length) return inWordsOf(ref.resource, named);
  if (!github.length) return gitlab.length ? gitlab : all;
  return inWordsOf(ref.resource, [...gitlab, ...github]);
}

function gitlabBaseUrl(server: string): URL {
  const base = new URL(server.includes('://') ? server : `https://${server}`);
  if (!/^https?:$/.test(base.protocol) || base.username || base.password) throw new Error('Invalid GitLab reference');
  return base;
}

/** Markdown with its link targets as plain words: in `**[PR](https://…/42)**` the marks would become part of the URL */
export const markdownText = (md: string): string => md.replace(/\]\(\s*<?(https?:\/\/[^\s<>]+?)>?\)(?=[^a-z\d/]|$)/gi, '] $1 ');

/** the pages of both forges in the words of a Mention */
const PAGES: Record<string, Mention['resource']> = { issues: 'issues', work_items: 'issues', merge_requests: 'merge_requests',
  pull: 'merge_requests', pipelines: 'pipelines', 'actions/runs': 'pipelines' };
/** the issue / MR / PR / pipeline page a URL is, on the GitLab server or one of the GitHub hosts */
function urlMention(raw: string, gitlab: string, github: ReadonlySet<string>): Mention | undefined {
  try {
    const url = new URL(raw);
    if (url.host === gitlab) {
      const m = /^\/(.+?)\/-\/(issues|work_items|merge_requests|pipelines)\/(\d+)(?:\/|$)/.exec(url.pathname);
      const project = m ? decodeURIComponent(m[1]!) : '';
      // a path spelled gh%3A… must not become a GitHub repository
      if (m && !onGithub(project)) return { project, resource: PAGES[m[2]!]!, id: m[3]! };
    } else if (github.has(url.host)) {
      const m = /^\/([\w.-]+\/[\w.-]+)\/(issues|pull|actions\/runs)\/(\d+)(?:\/|$)/.exec(url.pathname);
      if (m) return { project: githubProject(url.host, m[1]!), resource: PAGES[m[2]!]!, id: m[3]! };
    }
  } catch { /* not a URL */ }
  return undefined;
}

/** Issues / MRs / PRs / pipelines the text names with their project: URLs on the GitLab server, on GitHub while
 *  `scope.github` is set, and `group/project#N`. */
export function mentionedProjects(text: string, server: string, scope: ReferenceScope = {}): Mention[] {
  const gitlab = server ? gitlabBaseUrl(server).host : '';
  const github = knownHosts(scope);
  const out: Mention[] = [], seen = new Set<string>();
  const add = (m: Mention) => { const k = `${m.project} ${m.resource} ${m.id}`; if (!seen.has(k)) { seen.add(k); out.push(m); } };
  const hits = terminalReferences(text).map(({ ref }) => ({ ref, url: ref.kind === 'url' ? urlMention(ref.url, gitlab, github) : undefined }));
  const urls = hits.flatMap(hit => hit.url ?? []);   // they also tell the forge of a short `owner/repo#N`
  for (const { ref, url } of hits) {
    if (url) add(url);
    else if (ref.kind === 'gitlab' && ref.project) {
      for (const project of namedProjects(ref.project, ref.resource, scope, urls)) add({ project, resource: ref.resource, id: ref.id });
    }
  }
  return out;
}

/** TUI word wrapping emits real line breaks after '-' and '/', unlike xterm's soft wraps.
 * Keep displayed offsets while joining only a continuous reference token. Ordinary newlines,
 * paragraphs and independently rooted references retain their boundaries. */
function terminalText(text: string, fullWidthBreaks: ReadonlySet<number>): { value: string; offsets: number[]; tentative: Set<number>; ambiguous: number[] } {
  const chars: string[] = [], offsets: number[] = [], tentative = new Set<number>(), ambiguous: number[] = [];
  for (let i = 0; i < text.length; i++) {
    if (text[i] === '\n') {
      let end = chars.length, next = i + 1;
      while (end && /[ \t\r]/.test(chars[end - 1]!)) end--;
      while (/[ \t]/.test(text[next] ?? '') && next - i <= 17) next++;
      let start = end;
      while (start && /[^\s"'`<>()]/.test(chars[start - 1]!)) start--;
      const left = chars.slice(start, end).join('');
      const right = /^[^\s"'`<>()]+/.exec(text.slice(next))?.[0] ?? '';
      // A standalone issue/MR starts a new reference even when the preceding row filled the terminal.
      const separate = references(right).some(hit => hit.ref.kind === 'gitlab' && hit.start === 0
        && /^[.,;!?]*$/.test(right.slice(hit.end)));
      const url = /^(?:https?|file):\/\//i.test(left);
      // wrap-ansi cuts only a word longer than its row: a word (with its quotes and brackets) that fits the content
      // of this full row was wrapped whole, so "… in" | "src/b.ts" and "config.js" | "on" are two words
      let word = end;
      while (word && /\S/.test(chars[word - 1]!)) word--;
      const row = text.slice(text.lastIndexOf('\n', i - 1) + 1, i).trimEnd();
      const nextWord = /^\S+/.exec(text.slice(next))?.[0] ?? '';
      const indent = next - i - 1, width = row.length - indent;
      const goesOn = text[next + nextWord.length] === '\n' && fullWidthBreaks.has(next + nextWord.length);
      // the word starts at its first character, or after a tentative join (the prose word was not part of it)
      const full = fullWidthBreaks.has(i) && [word, ...[...tentative].filter(t => t > word && t < end)].some(from => {
        const joined = end - from + nextWord.length;
        return joined > width && (goesOn || cutFits(text, offsets[from] ?? i, indent, width, joined));
      });
      const candidate = (left + right).replace(/[.,;:!?]+$/, '');
      // "(https" | "://example.com/…", "https:" | "//…": the cut fell inside the scheme
      const scheme = !url && full && /^(?:https?|file):\/\/[^\s/]/i.test(candidate);
      const link = url || scheme;
      const punctuation = /[-/]$/.test(left) || link && /[?&=#%]$/.test(left);
      const continuous = link || references(candidate).some(hit => hit.ref.kind === 'file' && hit.start === 0 && hit.end === candidate.length);
      const bare = left.replace(/[.,;:!?]+$/, '');
      // a single word that adds no folder, dot or line: "Do", "and", "Next" (wrap-ansi cuts a long path anywhere)
      const plain = /^[\p{L}\p{N}_-]+(?::\d+(?::\d+)?)?[.,;:!?]*$/u.test(right)
        && !(text[next + right.length] === '\n' && fullWidthBreaks.has(next + right.length));   // a cut word goes on
      // prose, never the rest of a link: a capitalised word or one with letters a URL does not carry unencoded
      const prose = /[^\x00-\x7f]/.test(right) || plain && /^\p{Lu}/u.test(right);
      // "(…/term.ts" | ":706)": a line number on the next row belongs to the name before it
      const lineTail = /^:\d+(?::\d+)?[.,;:!?]*$/.test(right) && EXT.test(left);
      // "…/AddressForm.ts" | "x:12:5": the cut fell inside a longer extension
      const extCut = full && !link && plain && bare === left && EXT.test(left) && /^[\p{L}\p{N}]/u.test(right)
        && EXT.test(candidate.replace(/:\d+(?::\d+)?$/, ''));
      // A row cut right before '/' ("…/acme/shop" | "/development/…") continues the path, never a new absolute one.
      const rooted = /^(?:\.{0,2}\/|~\/|(?:https?|file):\/\/)/i.test(right)
        && !(scheme || full && /^\/(?!\/)/.test(right) && bare === left && !EXT.test(left));
      // A CLI breaks a word longer than its width inside the first segment ("dev" | "elopment/…"). A prose word
      // that merely ends at the edge looks the same, so that join stays tentative: the right part is the fallback.
      const midWord = full && !link && !left.includes('/') && right.includes('/') && !EXT.test(left) && bare === left;
      // Ending punctuation is a sentence ("…/stav.md." | "Do", "…/session/." | "src/b.ts") unless the right part only
      // completes the name: a cut extension ("src/app." | "ts:4"), line ("term.ts:" | "706") or port, a dotted host.
      const completes = /:$/.test(left) && /^\d+(?::\d+)?[.,;:!?]*$/.test(right) && (link || EXT.test(bare))
        || !EXT.test(bare) && (plain ? !link && EXT.test(candidate.replace(/:\d+(?::\d+)?$/, ''))
          : right.includes('/') && /[\p{L}\p{N}_-]\.$/u.test(left) && !(link && /:\/\/[^/]+\//.test(left)));
      const sentence = !scheme && (link ? /[.,;:!]$/ : /[.,;:!?]$/).test(left) && !completes;
      // After '/' or '-' a lone word can start the next sentence ("…/session/" | "Next").
      const lone = link ? prose : /[-/]$/.test(left) && plain && !/^(?:Dockerfile|Makefile|README|LICENSE)\b/.test(right);
      if (left && right && !separate && !sentence && !lone && next - i <= 17 && !rooted
        && (punctuation || lineTail || extCut || full && (link ? !(plain && EXT.test(left)) : left.includes('/') && !EXT.test(left))
          || midWord) && continuous) {
        // Either a complete target and the next word, or one target hard-wrapped inside its last part.
        if (full && (url && !goesOn && /^(?:[a-z0-9]|\/(?!\/))/i.test(right)
          || !link && /:(?:\d+(?::\d+)?)?$/.test(left) && /^\d/.test(right))) ambiguous.push(end);
        chars.length = end; offsets.length = end;
        if (midWord && !punctuation) tentative.add(end);
        i = next - 1;
        continue;
      }
    }
    chars.push(text[i]!); offsets.push(i);
  }
  return { value: chars.join(''), offsets, tentative, ambiguous };
}

/** Could wrap-ansi `{hard: true}` have laid out one word of `length` (> `width`) starting at text offset `start`?
 * A long word starts on its row only when that costs no extra break; otherwise it moves to the next row. So a word
 * sitting alone at a continuation row's start after a short row, or one begun mid-row where moving was cheaper,
 * was a different, shorter word: "…app:" | "https://…/4321" | "viz" never was "https://…/4321viz". */
function cutFits(text: string, start: number, indent: number, width: number, length: number): boolean {
  const rowStart = text.lastIndexOf('\n', start - 1) + 1, before = text.slice(rowStart, start);
  const breaks = (used: number) => {
    const thisLine = 1 + Math.floor((length - (width - used) - 1) / width), nextLine = Math.floor((length - 1) / width);
    return nextLine < thisLine;   // true: wrap-ansi moves the word to the next row
  };
  if (before.length > indent) return !breaks(before.length - indent);   // begun mid-row: it stayed there
  if (!rowStart || before.length !== indent || /\S/.test(before)) return true;   // first row of a paragraph or item
  const previous = text.slice(text.lastIndexOf('\n', rowStart - 2) + 1, rowStart - 1).trimEnd();
  if (previous.length <= indent) return true;
  return breaks(previous.length - indent + 1);   // at a continuation row's start: it was moved off the row above
}

/** Terminal providers include whole soft wraps and bounded, explicit TUI hard-wrap continuations. */
export function terminalReferences(text: string, fullWidthBreaks: ReadonlySet<number> = new Set()): TerminalReferenceSpan[] {
  const { value, offsets, tentative, ambiguous } = terminalText(text, fullWidthBreaks);
  const out: TerminalReferenceSpan[] = references(value).map(hit => {
    const join = [...tentative].find(j => j > hit.start && j < hit.end);
    if (hit.ref.kind !== 'file' || join === undefined || !hit.text.startsWith(hit.ref.path)) return hit;
    return { ...hit, ref: { ...hit.ref, fallback: hit.ref.path.slice(join - hit.start) } };
  });
  for (const hit of value.matchAll(/(?:https?|file):\/\/[^\s<>"`]+/gi)) {
    const link = terminalUrl(hit[0]);
    if (link) out.push({ start: hit.index!, end: hit.index! + link.text.length, ...link });
  }
  return out.map(hit => {
    const result = { ...hit, start: offsets[hit.start]!, end: offsets[hit.end - 1]! + 1 };
    const split = ambiguous.filter(end => end > hit.start && end < hit.end).at(-1);
    if (split === undefined) return result;
    const prefix = value.slice(hit.start, split);
    if (hit.ref.kind === 'url') {
      const short = terminalUrl(prefix);
      if (short?.ref.kind === 'url' && new URL(short.ref.url).href !== new URL(hit.ref.url).href) result.shorter = short.ref;
    } else if (hit.ref.kind === 'file') {
      const short = references(prefix.replace(/:$/, ''))[0]?.ref;
      if (short?.kind === 'file' && short.path === hit.ref.path && short.line !== hit.ref.line) {
        result.shorter = { ...hit.ref, line: short.line };
      }
    }
    return result;
  }).sort((a, b) => a.start - b.start);
}

function terminalUrl(text: string): { text: string; ref: Extract<TerminalTarget, { kind: 'url' | 'file' }> } | undefined {
  let raw = text;
  // "(…/4321)." and "(…/4321.)": an unbalanced closing parenthesis and the punctuation around it end the link.
  for (let prev = ''; prev !== raw;) {
    prev = raw;
    raw = raw.replace(/[.,;:!?]+$/, '');
    if (raw.endsWith(')') && (raw.match(/\)/g)?.length ?? 0) > (raw.match(/\(/g)?.length ?? 0)) raw = raw.slice(0, -1);
  }
  try {
    const url = new URL(raw);
    if (url.username || url.password) return;
    const ref = url.protocol === 'file:' ? fileUrlReference(raw) : { kind: 'url' as const, url: raw };
    return { text: raw, ref };
  } catch { /* An invalid or non-local file URL never becomes a guessed local path. */ }
}

/** Human references may prefix a file with a registered project key or checkout folder name.
 * Callers first check the emitting checkout and filter projects to the same host. */
export function projectFileTargets(path: string, projects: { key: string; path: string }[]): { project: string; path: string }[] {
  if (/^(?:\/|\.{1,2}\/|~\/)/.test(path)) return [];
  const found: { project: string; path: string; prefix: number }[] = [];
  for (const project of projects) {
    const root = project.path.replace(/\/$/, '');
    for (const prefix of new Set([project.key, root.split('/').at(-1)!])) {
      if (!prefix || !path.startsWith(prefix + '/')) continue;
      const relative = relativeFile(path.slice(prefix.length + 1), root);
      if (relative !== null) found.push({ project: project.key, path: root + '/' + relative, prefix: prefix.length });
    }
  }
  const longest = Math.max(0, ...found.map(x => x.prefix));
  return [...new Map(found.filter(x => x.prefix === longest).map(({ project, path }) => [path, { project, path }])).values()];
}

export function references(text: string): ReferenceSpan[] {
  const out: ReferenceSpan[] = [];
  const urls = [...text.matchAll(/(?:https?|file|piper):\/\/[^\s<>"`]+/gi)].map(m => [m.index!, m.index! + m[0].length]);
  const add = (start: number, value: string, ref: Reference) => {
    const end = start + value.length;
    if ([...urls, ...out.map(x => [x.start, x.end])].some(([a, b]) => start < b! && end > a!)) return;
    out.push({ start, end, text: value, ref });
  };
  for (const m of text.matchAll(/\b(issue|MR|merge request|pipeline)\s+([#!]?\d+)\b/gi)) {
    add(m.index!, m[0], { kind: 'gitlab', resource: /^pipeline$/i.test(m[1]!) ? 'pipelines' : /^(MR|merge request)$/i.test(m[1]!) ? 'merge_requests' : 'issues', id: m[2]!.replace(/^[#!]/, '') });
  }
  for (const m of text.matchAll(/(?:^|[\s(`])((?:[\w.-]+\/[\w./-]+)?([#!])(\d+))\b/g)) {
    const raw = m[1]!, project = raw.slice(0, raw.lastIndexOf(m[2]!));
    add(m.index! + m[0].indexOf(raw), raw, { kind: 'gitlab', resource: m[2] === '!' ? 'merge_requests' : 'issues', id: m[3]!, ...(project ? { project } : {}) });
  }
  for (const m of text.matchAll(/\bsession\s+([a-f\d]{6,64})\b/gi)) add(m.index!, m[0], { kind: 'session', id: m[1]! });
  for (const m of text.matchAll(/(?:^|[\s(`])([0-9a-f]{7,40})(?!\.[\w])(?=$|[\s)`.,;:])/g)) {
    if (/[a-f]/.test(m[1]!)) add(m.index! + m[0].indexOf(m[1]!), m[1]!, { kind: 'commit', hash: m[1]! });
  }
  // Quoted paths include spaces. Bare paths include Unicode names, dotfiles and extensionless build files.
  const file = (raw: string, start: number) => {
    const m = /^(.*?)(?::(\d+)(?::\d+)?|#L(\d+)|\((\d+)(?:,\d+)?\)|:\[(\d+),\d+\])?$/.exec(raw)!;
    const path = m[1]!;
    // counts and ratios (`10/10`, `3/4`, `459/0/0/2`) are numbers, not folders
    if (!path || /^(?:https?|file|piper):/i.test(path) || /^\d+(?:[.,]\d+)?%?(?:\/\d+(?:[.,]\d+)?%?)+$/.test(path)) return;
    if (path.includes('/') || EXT.test(path) || /^(?:Dockerfile|Makefile|README|LICENSE|\.env(?:\.[\w-]+)?|\.gitignore)$/i.test(path)) {
      const line = Number(m[2] || m[3] || m[4] || m[5] || 0);
      const end = text.indexOf('\n', start);
      const context = text.slice(text.lastIndexOf('\n', start) + 1, end < 0 ? text.length : end);
      add(start, raw, { kind: 'file', path, line, ...(line && /\b(?:error|warning)\b/i.test(context) ? { diagnostic: true } : {}) });
    }
  };
  for (const m of text.matchAll(/(["'`])([^\n"'`]+)\1(?::\d+(?::\d+)?|, line \d+)?/g)) {
    const suffix = m[0].slice(m[2]!.length + 2).replace(/^, line (\d+)$/, ':$1');
    // Include quotes in the clickable span, but not in the resolved path.
    const before = out.length;
    file(m[2]! + suffix, m.index!);
    if (out.length > before) { out.at(-1)!.text = m[0]; out.at(-1)!.end = m.index! + m[0].length; }
    else if (m[1] === '`' && /^[\p{L}_][\p{L}\p{N}_$]*$/u.test(m[2]!)) add(m.index!, m[0], { kind: 'db', name: m[2]! });
  }
  for (const m of text.matchAll(/(?:^|[\s(["'`=])((?:\.{0,2}\/|\/)?[\p{L}\p{N}\p{M}\p{S}\u200D\uFE0F_@.~-]+(?:\/[\p{L}\p{N}\p{M}\p{S}\u200D\uFE0F_@.~-]+)*\/?(?::\d+(?::\d+)?|#L\d+|\(\d+(?:,\d+)?\)|:\[\d+,\d+\])?)/gu)) {
    // a backtick is a code quote, not part of the name (its pair may sit on the next terminal row)
    const lead = /^`*/.exec(m[1]!)![0].length;
    const raw = m[1]!.slice(lead).replace(/[.,;`]+$/, '');
    if (raw) file(raw, m.index! + m[0].indexOf(m[1]!) + lead);
  }
  // Bare table names require an SQL/table cue; qualified schema.table is unambiguous enough to resolve on click.
  for (const m of text.matchAll(/\b(?:FROM|JOIN|UPDATE|INTO|TABLE|tabulka|tabulky)\s+([`"]?[\p{L}_][\p{L}\p{N}_$]*[`"]?(?:\.[`"]?[\p{L}_][\p{L}\p{N}_$]*[`"]?)?)/giu)) {
    const raw = m[1]!;
    add(m.index! + m[0].lastIndexOf(raw), raw, { kind: 'db', name: raw.replace(/[`"]+/g, '') });
  }
  for (const m of text.matchAll(/(?:^|[\s(`])([\p{L}_][\p{L}\p{N}_$]*\.[\p{L}_][\p{L}\p{N}_$]*)\b(?![.(])/gu))
    add(m.index! + m[0].indexOf(m[1]!), m[1]!, { kind: 'db', name: m[1]! });
  return out.sort((a, b) => a.start - b.start);
}

/** Exact origins only: localhost on another port, lookalike hosts and embedded credentials are not Piper. */
export function piperUrl(raw: string, here: string, origins: string[] = [], mobile = false): URL | null {
  try {
    const u = new URL(raw, here);
    if (u.username || u.password || !/^https?:$/.test(u.protocol)) return null;
    const current = new URL(here).origin;
    // The public mobile homepage is also an ordinary web link in agent answers.
    // Explicit routes (including pairing fragments) and desktop aliases stay internal.
    if (mobile && u.origin === current && u.pathname === '/' && !u.search && !u.hash) return null;
    return [current, ...origins].includes(u.origin) ? u : null;
  } catch { return null; }
}

export function relativeFile(path: string, root: string): string | null {
  const base = root.replace(/\/$/, '');
  if (path.startsWith('/')) {
    if (path === base) return '.';
    if (!path.startsWith(base + '/')) return null;
    path = path.slice(base.length + 1);
  }
  const parts: string[] = [];
  for (const part of path.split('/')) {
    if (!part || part === '.') continue;
    if (part === '..') { if (!parts.length) return null; parts.pop(); }
    else parts.push(part);
  }
  return parts.join('/') || '.';
}

export function fileMatches(files: string[], path: string): string[] {
  if (files.includes(path)) return [path];
  const n = path.normalize('NFC');
  return files.filter(f => f.normalize('NFC') === n || f.normalize('NFC').endsWith('/' + n));
}

export function gitlabUrl(host: string, project: string, resource: 'issues' | 'merge_requests' | 'pipelines', id: string): string {
  const base = gitlabBaseUrl(host);
  if (!/^\d+$/.test(id) || !/^[\w.-]+(?:\/[\w.-]+)+$/.test(project)) throw new Error('Invalid GitLab reference');
  return `${base.origin}/${project.split('/').map(encodeURIComponent).join('/')}/-/${resource}/${id}`;
}

/** The page of a number in a project referenceProjects returned: `gh:…` on GitHub, any other on the GitLab server.
 *  GitHub redirects /issues/N to the pull request with that number. */
export function referenceUrl(server: string, project: string, resource: Mention['resource'], id: string): string {
  if (!onGithub(project)) return gitlabUrl(server, project, resource, id);
  const { host, repo } = githubRepo(project);
  const valid = /^\d+$/.test(id) && /^[a-z\d.-]+(?::\d+)?$/.test(host) && /^[\w.-]+\/[\w.-]+$/.test(repo) && !repo.split('/').some(part => /^\.\.?$/.test(part));
  if (!valid) throw new Error('Invalid GitHub reference');
  const page = { issues: 'issues', merge_requests: 'pull', pipelines: 'actions/runs' }[resource];
  return `https://${host}/${repo}/${page}/${id}`;
}

export interface PiperTarget { session: string; view: string; path: string; line: number; connection: string; table: string; commit: string }
/** Stable shareable routes use /?session=<id>&view=files&path=...&line=...; path/hash forms are accepted too. */
export function piperTarget(url: URL): PiperTarget {
  const hash = url.hash.slice(1);
  const hashPath = hash.startsWith('/') ? new URL(hash, url.origin) : null;
  const q = new URLSearchParams(url.search);
  for (const [k, v] of (hashPath?.searchParams ?? new URLSearchParams(hash))) if (k !== 'token') q.set(k, v);
  const path = (hashPath ?? url).pathname;
  const match = /^\/(?:sessions?|s)\/([^/]+)(?:\/([^/]+))?\/?$/.exec(path);
  return { session: q.get('session') || q.get('sid') || (match ? decodeURIComponent(match[1]!) : ''),
    view: q.get('view') || match?.[2] || '', path: q.get('path') || q.get('file') || '',
    line: Math.max(0, Number(q.get('line')) || 0), connection: q.get('connection') || '',
    table: q.get('table') || '', commit: q.get('commit') || '' };
}


export function fileUrlReference(raw: string): Extract<Reference, { kind: 'file' }> {
  const url = new URL(raw);
  if (url.protocol !== 'file:' || url.host && url.host !== 'localhost') throw new Error('Only local file links can be opened');
  const at = /^(.*?):(\d+)(?::\d+)?$/.exec(url.pathname);
  return { kind: 'file', path: decodeURIComponent(at?.[1] ?? url.pathname),
    line: Number(url.hash.replace(/^#L?/, '')) || Number(at?.[2]) || 0 };
}

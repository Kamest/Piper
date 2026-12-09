'use strict';
const { BLOCKING } = require('./notify.cjs');
const { cardChoices, subjectSession } = require('./cards.cjs');

/** Accept only the local service's root URL, never credentials or a foreign port. */
function parseServiceURL(value, port) {
  const lines = String(value).trim().split(/\r?\n/);
  if (lines.length !== 1) throw new Error('Piper did not return one local URL');
  let u;
  try { u = new URL(lines[0]); } catch { throw new Error('Piper returned an invalid URL'); }
  const token = new URLSearchParams(u.hash.slice(1)).get('token');
  if (u.origin !== `http://127.0.0.1:${port}` || u.pathname !== '/' || u.search || u.username || u.password || !/^[\w-]{16,512}$/.test(token || '')) {
    throw new Error('Piper returned an invalid local URL');
  }
  return { url: u.href, origin: u.origin, token };
}

/** Redact at the process boundary, including installer output and CLI errors. */
function redact(value) {
  return String(value).replace(/((?:#|[?&])token=)[^\s&]+/gi, '$1[redacted]')
    .replace(/(Bearer\s+)\S+/gi, '$1[redacted]')
    .replace(/((?:token|password|secret|api[_-]?key)\s*[=:]\s*)[^\s,]+/gi, '$1[redacted]')
    .replace(/(https?:\/\/)[^/\s@]+@/g, '$1[redacted]@');
}

/**
 * internal: the local service's own pages; external: a web or mail link for the OS; deny: anything else.
 * `idea://open?file=…` is the GUI's "Open in IntelliJ" (Files, terminal links): JetBrains' URL handler opens the
 * file, as Safari / Chrome hand it to the OS. Only that one command of that scheme.
 * PRIVACY_FILES is Notes' "Open Privacy settings" (macOS refused the notes folder): that exact pane, nothing else.
 */
const PRIVACY_FILES = 'x-apple.systempreferences:com.apple.preference.security?Privacy_FilesAndFolders';
function navigation(url, origin) {
  if (url === PRIVACY_FILES) return 'external';
  try {
    const u = new URL(url);
    if (u.origin === origin && !u.username && !u.password) return 'internal';
    if (['https:', 'http:', 'mailto:'].includes(u.protocol) && !u.username && !u.password) return 'external';
    if (u.protocol === 'idea:' && u.host === 'open' && !u.username && !u.password && !u.hash && u.searchParams.get('file')) return 'external';
  } catch { /* invalid URL */ }
  return 'deny';
}

/** Packaged Store apps are updated exclusively by the Store. */
function updatesEnabled(packaged, windowsStore) {
  return packaged && windowsStore !== true;
}

/** The desktop channel uses desktop-v tags, separate from core releases. */
function updateDecision(platform, signed, version, url) {
  if (!/^desktop-v\d+\.\d+\.\d+(?:[-+][\w.-]+)?$/.test(version || '')) return 'ignore';
  try {
    const u = new URL(url);
    if (u.origin !== 'https://github.com' || !u.pathname.startsWith('/Kamest/Piper/releases/')) return 'ignore';
  } catch { return 'ignore'; }
  return platform === 'darwin' && !signed ? 'download' : 'install-on-quit';
}

/**
 * API queue actions are authoritative; session states are a fallback for old piperd. The badge counts only what
 * blocks work (confirmation cards, permission/trust, blocked or security actions; an action without a level too).
 * Sessions waiting at their prompt and the inbox (CI, forge, production) are separate counts.
 */
function trayModel(state, online = true) {
  const sessions = Array.isArray(state?.sessions) ? state.sessions : [];
  const actions = Array.isArray(state?.queue?.actions) ? state.queue.actions : null;
  let needs, waiting, inbox;
  if (actions) {
    needs = actions.filter(a => !a.level || BLOCKING.includes(a.level));
    waiting = actions.filter(a => a.level === 'waiting').length;
    inbox = actions.length - needs.length - waiting;
  } else {
    const pending = Array.isArray(state?.pending) ? state.pending : [];
    needs = [...pending, ...sessions.filter(s => ['attention', 'trust', 'blocked'].includes(s.state))];
    waiting = sessions.filter(s => s.state === 'waiting').length;
    inbox = 0;
  }
  const label = a => String(a.title || a.text || a.label || a.kind || 'Waiting for you').slice(0, 140);
  // entries: the tray's rows - a card it can answer (cardChoices) or the session a row opens;
  // list: the sessions "Open Session in New Window" offers
  // the title's "N sessions": running ones only - /api/state also lists every ended session until it is removed
  // (`alive`, sessions.ACTIVE); an older piperd without it: everything that has not exited
  const live = sessions.filter(s => s && (typeof s.alive === 'boolean' ? s.alive : s.state !== 'exited')).length;
  return { online, sessions: live, count: needs.length, waiting, inbox,
    items: needs.slice(0, 8).map(label),
    entries: needs.slice(0, 8).map(a => ({ label: label(a), card: cardChoices(a), session: subjectSession(a) || String(a.session || (a.state ? a.id : '') || '') })),
    list: sessions.filter(s => s && s.id && !s.hidden).slice(0, 30)
      .map(s => ({ id: String(s.id), title: String(s.title || s.project || s.id).slice(0, 80), state: String(s.state || '') })),
    poll: online ? 5000 : 30000 };
}

module.exports = { PRIVACY_FILES, parseServiceURL, redact, navigation, updatesEnabled, updateDecision, trayModel };

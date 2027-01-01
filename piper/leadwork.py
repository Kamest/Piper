"""Lead, the part that looks over the whole project and sets work going (Manager mixin beside lead.Lead, the same module
switch). It answers five questions the led work alone leaves open: which issues there are (lead_issues), what was done before
(lead_sessions), what was written down (lead_documents), what the whole job consists of (lead_plan), and who does the next
piece (lead_start, lead_line_start, lead_take, lead_close).

Reading stays inside the lead's own project: the forge repositories mapped to it, its sessions and lines, its Markdown that is
not hidden. What sets something going needs cover (_lead_cover): the user's own message that is still open, or the project's
power for it. An issue, a comment or a file is never cover. Nothing starts without a sandbox, whatever covers it: the lead
read what others wrote, and a session without one runs in the user's account. A line it starts stops at its brief, its push,
its merge request and its merge as every line does.

The plan is data of the project's record: it outlives the lead's session, which is replaced after some turns."""
from __future__ import annotations

import os
import re
import secrets
import time

import common
import features
import github
import gitlab
import gitops
import lead
import lines
import projectfs
import projects
from common import audit, scrub

MAX_TASK = 16000           # the assignment of a session or a line the lead starts
MAX_LISTED = 60            # sessions and lines, documents in one answer
MAX_ISSUE_TEXT = 16000
MAX_NOTES = 40000
DOC_SECONDS = 30   # a large repository on a cold disk takes about 6
PLAN_STATES = ("todo", "doing", "waiting", "done", "dropped")
PLAN_OVER = ("done", "dropped")
MAX_PLAN = 80
PLAN_IDLE_S = 1800         # a plan with open items and nothing that works: said once for each state of the plan
WHERE = "the user allows it in the lead's view under \"What it may do\", or tells you to in a message"
NO_SANDBOX = "this project works without a sandbox, and only the user starts work there: say what should be started and why, with the task ready to copy"


def _words(text) -> list[str]:
    return [w.casefold() for w in re.findall(r"[^\W_]+", str(text or ""), re.UNICODE)][:12]


def _hits(words: list[str], text: str) -> int:
    low = text.casefold()
    return sum(1 for w in words if w in low)


def plan_open(plan: dict) -> list[dict]:
    return [x for x in plan.get("items") or [] if x.get("state") not in PLAN_OVER]


class LeadWork:
    """Manager mixin (sessions.Manager)."""

    # ------------------------------------------------------------ what covers an act
    def _lead_cover(self, key: str, args: dict, power: str, what: str, ref: str = "") -> dict | None:
        """The user's open message that asks for it, or None when the project's power covers it. ValueError: neither."""
        qid = str(args.get("question") or "")
        if not qid:
            if power and power in lead.powers(key):
                return None
            raise ValueError("%s needs the user: %s (question: the id of that message)" % (what, WHERE if power else "they tell you to in a message"))
        with self._lead_lock:
            rec = lead.load().get(key) or lead._blank()
            c = next((c for c in rec["chat"] if c["id"] == qid), None) or {}
            return dict(self._lead_order(rec, qid, ref or (c.get("ref") or ""), what))

    def _lead_did(self, key: str, cover: dict | None, power: str, mid: str, title: str, what: str, words: str, fn) -> None:
        """Keep the act in the conversation: under a power as one without a click, on the user's word as theirs."""
        if cover is None:
            self._lead_acted(key, mid, power, lead.PROJECT, title, what, words, fn)
            return
        now = time.time()
        with self._lead_lock:
            st = lead.load()
            rec = st.setdefault(key, lead._blank())
            fn(rec)
            for c in rec["chat"]:
                if c["id"] == cover["id"]:
                    c["orders"] = (c.get("orders") or []) + [power]
            said = "As you told me: %s (%s)." % (what, title)
            rec["chat"] = (rec["chat"] + [{"id": "x" + secrets.token_hex(4), "ref": lead.PROJECT, "kind": "note", "text": "", "why": [], "at": now, "state": "done",
                                           "answered": now, "act": "order", "answer": said + ("\n\n" + "\n".join("> " + ln for ln in words.splitlines()) if words else "")}])[-lead.MAX_CHAT:]
            lead.save(st)
        audit({"event": "lead-order", "project": key, "act": power, "id": mid, "question": cover["id"]})
        self.bump()

    @staticmethod
    def _lead_by(rec: dict, kind: str, mid: str, added: float) -> None:
        """Led from its start, and known as started by the lead; the worker may have put a new line there already."""
        rec["members"] = [m for m in rec["members"] if m["id"] != mid] + [{"kind": kind, "id": mid, "added": added, "by": "lead"}]

    # ------------------------------------------------------------ the project's issues
    def _lead_project(self, key: str) -> dict:
        p = projects.find(key, self._ib_pp())
        if p is None or not p["exists"]:
            raise ValueError("the project's folder is not available")
        return p

    def _lead_forge(self, key: str, repo: str) -> tuple:
        """(client module, client, its repository, all the project's) - only what is mapped to the project, never a new grant."""
        p = self._lead_project(key)
        allowed = self._gl_projects(p) if features.on("gitlab") else []
        if allowed and not repo.startswith("gh:"):
            entry = next((a for a in allowed if a.casefold() == repo.casefold()), "") if repo else self._issue_default(p, allowed)
            if not entry:
                raise ValueError("%s is not a repository of this project (%s)" % (repo[:200], ", ".join(allowed)))
            return gitlab, gitlab.GitLab(self.gitlab_host(), gitlab.token(), opener=self.gitlab_opener), entry, allowed
        gh, entry, allowed = self._gh_pick(p)
        if not entry:
            raise ValueError("no GitLab project and no GitHub repository is mapped to this project (Settings > Projects)")
        if repo:
            entry = github._target({"repo": repo.removeprefix("gh:")}, allowed)
        if gh is None:
            raise ValueError("Piper has no GitHub login for %s" % entry)
        return github, gh, entry, allowed

    def _lead_issues(self, key: str, args: dict) -> dict:
        """lead_issues: the list, or with `iid` one issue with its comments. Read-only, scrubbed as for any session."""
        forge, client, entry, allowed = self._lead_forge(key, str(args.get("repo") or ""))
        hidden, gl = self.project_hidden(self._lead_project(key)), forge is gitlab
        iid = gitlab._whole(args.get("iid") or 0, "iid")
        state = str(args.get("state") or "opened")
        if state not in ("opened", "closed", "all"):
            raise ValueError("state must be opened, closed or all")
        where = {"project": entry} if gl else {"repo": entry}
        out = {"repo": entry if gl else "gh:" + entry}
        if len(allowed) > 1:
            out["repos"] = allowed
        if not iid:
            page = {"page": gitlab._whole(args["page"], "page")} if args.get("page") else {}
            got = forge.call(client, "gitlab_issues" if gl else "github_issues",
                             dict(where, search=str(args.get("search") or "")[:200] or None, state=state, per_page=50, **page), allowed, hidden)
            return dict(out, **got, note="`mine`: assigned to the user or mentions them" if gl else "see `assignees`")
        got = forge.call(client, "gitlab_issue" if gl else "github_issue", dict(where, **({"iid": iid} if gl else {"number": iid})), allowed, hidden)
        notes, room, kept = got.pop("notes" if gl else "comments", None) or [], MAX_NOTES, []
        notes = sorted(notes, key=lambda n: str(n.get("created_at") or ""))   # the forge gives them by thread
        for n in reversed(notes):   # the newest decide what holds now; what does not fit is said
            row = {"author": n.get("author"), "at": n.get("created_at"), "text": lead._clip(n.get("body"), 8000)}
            room -= len(row["text"])
            if room < 0:
                break
            kept.append(row)
        text = str(got.get("description") or got.get("body") or "")
        got.pop("body", None)
        got["description"] = lead._clip(text, MAX_ISSUE_TEXT)
        if len(text) > MAX_ISSUE_TEXT:
            got["description_cut"] = True
        if len(kept) < len(notes):
            got["older_comments_left_out"] = len(notes) - len(kept)
        return dict(out, **got, comments=kept[::-1])

    # ------------------------------------------------------------ the project's sessions, lines and documents
    def _lead_any(self, key: str, mid: str) -> dict | None:
        """A session or a line of the lead's project that is not under it: to be read, nothing else."""
        s = self.sessions.get(mid)
        if s is not None:
            return {"kind": "session", "id": mid} if s.kind == "project" and lead.base(s.project) == key else None
        run = next((r for r in lines.load_runs() if r["id"] == mid), None)
        return {"kind": "line", "id": mid} if run is not None and lead.base(run["project"]) == key and run.get("status") != "shadow" else None

    def _lead_sessions(self, key: str, args: dict) -> dict:
        """lead_sessions: what was worked on in the project, the newest or the best match first, also what is over or closed."""
        words, rec = _words(args.get("search")), lead.load().get(key) or lead._blank()
        led, rows = {m["id"] for m in rec["members"]}, []
        for s in list(self.sessions.values()):
            if s.kind != "project" or lead.base(s.project) != key:
                continue
            said = self._prompt_labels(s)
            row = {"kind": "session", "id": s.id, "title": s.title, "state": s.state, "last": s.stop_ts or s.since or s.created, "asked": lead._clip(said["first_prompt"], 200)}
            row.update({k: v for k, v in (("worktree", s.project.partition("@")[2]), ("issue", (s.issue or {}).get("iid")), ("closed", bool(s.hidden)),
                                          ("works_for_a_line", s.origin == "line")) if v})
            rows.append((row, " ".join((s.title, s.project, s.task, said["first_prompt"], said["last_prompt"], "#%s" % row.get("issue", "")))))
        for r in lines.load_runs():
            if lead.base(r["project"]) != key or r.get("status") == "shadow":
                continue
            src = r.get("source") or {}
            row = {"kind": "line", "id": r["id"], "title": r["title"], "state": r["status"], "last": r.get("updated") or r["created"], "asked": lead._clip(src.get("text"), 200)}
            row.update({k: v for k, v in (("branch", r.get("branch")), ("issue", (src.get("issue") or {}).get("iid")), ("closed", bool(r.get("closed")))) if v})
            rows.append((row, " ".join((r["title"], r.get("branch") or "", src.get("text") or "", "#%s" % row.get("issue", "")))))
        found = [(n, row) for row, text in rows if (n := _hits(words, text)) or not words]
        found.sort(key=lambda x: (-x[0], -(x[1]["last"] or 0)))
        out = []
        for _n, row in found[:MAX_LISTED]:
            row["last"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["last"] or 0))
            row["title"] = lead._clip(row["title"], 200)
            out.append(dict(row, led=True) if row["id"] in led else row)
        return {"work": out, **({"more": len(found) - MAX_LISTED} if len(found) > MAX_LISTED else {}),
                "note": "read one with lead_read by its id; the search looks at titles, tasks and the first and last request, not at whole conversations"}

    def _lead_documents(self, key: str, args: dict) -> dict:
        """lead_documents: the project's Markdown. With `file` one of them; else the list, by name and then by content."""
        if args.get("file"):
            return self._lead_file(key, {"kind": "project", "id": lead.PROJECT}, str(args["file"]), gitlab._whole(args.get("offset") or 0, "offset"))
        p, words = self._lead_project(key), _words(args.get("search"))
        root, hidden, end = os.path.realpath(p["path"]), self.project_hidden(p), time.monotonic() + DOC_SECONDS
        docs, cut = [], False
        for at, dirs, names in os.walk(root, followlinks=False):
            if time.monotonic() > end:
                cut = True
                break
            rel = "" if at == root else os.path.relpath(at, root)
            dirs[:] = sorted(d for d in dirs if d.lower() != ".git" and d not in projectfs.NOISE and not hidden(os.path.join(rel, d)))
            for n in names:
                f = os.path.join(rel, n)
                if n.endswith(".md") and not hidden(f) and not os.path.islink(os.path.join(at, n)):
                    try:
                        docs.append((os.stat(os.path.join(at, n), follow_symlinks=False).st_mtime, f))
                    except OSError:
                        continue
        rows = []
        for when, f in sorted(docs, reverse=True):
            score, line = 3 * _hits(words, f), ""
            if words and time.monotonic() < end:
                try:
                    text = common.safe_read(root, f, 400000).decode("utf-8", "replace")
                except OSError:
                    continue
                score += _hits(words, text)
                line = next((ln.strip() for ln in text.splitlines() if _hits(words, ln) == max(1, min(len(words), 2))), "")
            elif words:
                cut = True
            if score or not words:
                rows.append((score, when, {"file": f, "changed": time.strftime("%Y-%m-%d", time.localtime(when)), **({"line": lead._clip(line, 200)} if line else {})}))
        rows.sort(key=lambda r: (-r[0], -r[1]))
        return {"documents": [r[2] for r in rows[:MAX_LISTED]], **({"more": len(rows) - MAX_LISTED} if len(rows) > MAX_LISTED else {}),
                **({"incomplete": "the search ran out of time: search with other words"} if cut else {}),
                "note": "read one with `file`; a document only in a session's worktree: lead_read of that session with its `file`"}

    # ------------------------------------------------------------ the plan
    def _lead_plan_ref(self, key: str, ref: str) -> str:
        if ref and not re.fullmatch(r"#\d{1,9}", ref) and self._lead_any(key, ref) is None:
            raise ValueError("ref is the id of a session or a line of this project, or #<number> of an issue: %r is none" % ref[:60])
        return ref

    def _lead_program(self, key: str, args: dict) -> dict:
        """lead_plan: add items and change them by id. What is not named stays, so nothing open is lost by leaving it out."""
        given = args.get("items")
        if not isinstance(given, list) or not all(isinstance(x, dict) for x in given):
            raise ValueError("items is a list of {id?, text, state, ref, note}")
        title, now = " ".join(lead._clip(args.get("title"), 200).split()), time.time()
        for x in given:   # outside the lock: it looks at the sessions and the lines
            self._lead_plan_ref(key, str(x.get("ref") or ""))
        with self._lead_lock:
            st = lead.load()
            rec = st.setdefault(key, lead._blank())
            plan = rec["plan"]
            if args.get("fresh") is True:
                if plan_open(plan):
                    self._lead_order(rec, str(args.get("question") or ""), lead.PROJECT, "a new plan in place of one with open items")
                plan = {}
            items = [dict(x) for x in plan.get("items") or []]
            for x in given:
                old = next((i for i in items if i["id"] == str(x.get("id") or "")), None)
                if x.get("id") and old is None:
                    raise ValueError("the plan has no item %r" % str(x["id"])[:20])
                row = old if old is not None else {"id": "p%d" % (max([int(i["id"][1:]) for i in items] or [0]) + 1), "text": "", "state": "todo", "ref": "", "note": ""}
                for k, most in (("text", 300), ("note", 500), ("ref", 60)):
                    if k in x:
                        row[k] = " ".join(lead._clip(x[k], most).split())
                row["state"] = str(x.get("state") or row["state"])
                if row["state"] not in PLAN_STATES:
                    raise ValueError("state must be one of %s" % ", ".join(PLAN_STATES))
                if not row["text"]:
                    raise ValueError("an item needs text")
                if row["state"] in PLAN_OVER and not row["note"]:
                    raise ValueError("%r is %s: note must say what shows it, or who decided it" % (row["text"][:60], row["state"]))
                row["at"] = now
                if old is None:
                    items.append(row)
            if len(items) > MAX_PLAN:
                raise ValueError("a plan has at most %d items: join the small ones" % MAX_PLAN)
            rec["plan"] = {"title": title or plan.get("title") or "", "items": items, "at": now}
            lead.save(st)
        audit({"event": "lead-plan", "project": key, "items": len(items), "open": len(plan_open(rec["plan"]))})
        self.bump()
        return {"stored": True, "plan": rec["plan"]}

    def _lead_idle(self, key: str, rec: dict, now: float) -> None:
        """A plan with something left to start while nothing works and nothing waits for the user: the lead is told once."""
        plan = rec["plan"]
        left = [x for x in plan_open(plan) if x["state"] == "todo"]
        if not left or plan.get("told") or now - (plan.get("at") or now) < PLAN_IDLE_S or not {"start", "lines"} & set(lead.powers(key)):
            return
        if self._lead_subjects(rec, now) or any(c.get("needs") for c in rec["chat"]):
            return
        runs = {r["id"]: r for r in lines.load_runs()}
        for m in rec["members"]:
            s = self.sessions.get(m["id"])
            if s is not None and self._lead_alive(s) and not s.idle or (runs.get(m["id"]) or {}).get("status") in lines.OPEN:
                return
        plan["told"] = now
        self._lead_signal(rec, lead.PROJECT, "plan", "nothing works on the plan and %d of its items did not start" % len(left))

    # ------------------------------------------------------------ setting work going
    def _lead_hole(self, key: str) -> dict:
        """The project's setup for work the lead starts. ValueError: it would run without a sandbox."""
        setup = lines.project_settings(lines.config(), key)
        if (setup["runtime"] or os.environ.get("PIPER_DEFAULT_RUNTIME", "hole")) == "direct":
            raise ValueError(NO_SANDBOX)
        return setup

    def _lead_running(self, key: str) -> int:
        """What the lead started and still takes a place, by where it came from: taken out of the lead it runs on."""
        return sum(1 for x in list(self.sessions.values()) if x.origin == "lead" and x.kind == "project" and lead.base(x.project) == key and self._lead_alive(x)) + \
            sum(1 for r in lines.load_runs() if r.get("by") == "lead" and lead.base(r["project"]) == key and r.get("status") in lines.OPEN)

    def _lead_place(self, key: str) -> None:
        most = lead.config()["started_max"]
        if (n := self._lead_running(key)) >= most:
            raise ValueError("%d pieces of work you started still run, and %d is the most (Settings > Lead): wait for one, or close a finished session with lead_close" % (n, most))

    def _lead_picked(self, key: str, args: dict) -> dict | None:
        """The issue the work is for, its title and address read from the forge."""
        n = gitlab._whole(args.get("issue") or 0, "issue")
        if not n:
            return None
        forge, _client, entry, _all = self._lead_forge(key, str(args.get("repo") or ""))
        return {"gl": entry if forge is gitlab else "gh:" + entry.lower(), "type": "issue", "iid": n}

    def _lead_worktree(self, key: str, name: str, target: str) -> str:
        """The checkout the session works in: the project's own, or a worktree - an existing free one, or a new one from
        the branch the project's lines start from."""
        if not name:
            return key
        base = self._git_base(self._lead_project(key))
        projects.worktree_path(base, name)   # the name rule
        have = projects.worktree(base, name)
        if have is not None:
            if busy := self._live_in(have["path"]):
                raise ValueError("the session %s (%s) works in the worktree %s: choose another name" % (busy[0].id, lead._clip(busy[0].title, 80), name))
            return "%s@%s" % (base["key"], name)
        top = self._top(base)
        there = gitops.ref_exists(top, "refs/heads/" + name)
        start = "origin/" + target if target and gitops.ref_exists(top, "refs/remotes/origin/" + target) else ""
        try:
            return self.git_worktree_op(base["key"], {"action": "add", "name": name, "new": not there, "start": "" if there else start})["key"]
        except (gitops.GitError, ValueError, KeyError) as e:
            raise ValueError("the worktree %s could not be created: %s" % (name, str(e)[:300])) from None

    def _lead_start(self, key: str, args: dict) -> dict:
        """lead_start: a work session of the lead's own project, led from its first turn."""
        task, title = lead._clip(args.get("task"), MAX_TASK + 1), " ".join(lead._clip(args.get("title"), 120).split())
        if not task or not title:
            raise ValueError("task and title must not be empty")
        if len(task) > MAX_TASK:
            raise ValueError("task has more than %d characters: shorten it, a cut end could be a condition" % MAX_TASK)
        self._lead_cover(key, args, "start", "starting a session")
        setup, ref = self._lead_hole(key), self._lead_picked(key, args)
        issue = None
        if ref is not None:
            issue, said = self._line_picked_issue(key, ref)
            issue["title"] = said
            if (line := lines.open_line(issue, key)) is not None:
                raise ValueError("the line %s works on this issue already" % line["id"])
        with self._lead_start_lock:   # one start at a time: the count and the new session are one step
            self._lead_place(key)
            self._check_limit()       # before a worktree is made for it
            cover = self._lead_cover(key, args, "start", "starting a session")   # as it is this moment
            try:
                where = self._lead_worktree(key, str(args.get("worktree") or "").strip(), setup["target"])
                s = self.create(where, task=task, title=title, origin="lead", agent=setup["agent"] or "claude", runtime="hole", issue=issue)
            except (KeyError, OSError) as e:
                raise ValueError("the session could not start: %s" % str(e)[:300]) from None
            self._lead_did(key, cover, "start", s.id, title, "a session was started", task, lambda rec: self._lead_by(rec, "session", s.id, s.created))
        return {"started": s.id, "worktree": where.partition("@")[2] or None, "note": "It is under you from its first turn: you judge its turns as any other."}

    def _lead_line_start(self, key: str, args: dict) -> dict:
        """lead_line_start: a line for one issue or one task. Its brief, its push, its merge request and its merge ask the user as ever."""
        text = lead._clip(args.get("text"), MAX_TASK + 1)
        if len(text) > MAX_TASK:
            raise ValueError("text has more than %d characters: shorten it" % MAX_TASK)
        self._lead_cover(key, args, "lines", "starting a line")
        self._lead_hole(key)
        ref = self._lead_picked(key, args)
        if ref is None and not text:
            raise ValueError("give issue, text or both")
        with self._lead_start_lock:
            self._lead_place(key)
            cover = self._lead_cover(key, args, "lines", "starting a line")
            run = self.line_start(key, text, issue=ref, title=" ".join(lead._clip(args.get("title"), 120).split()))
            if run.get("status") == "shadow":
                return {"recorded": run["id"], "note": "the project's lines are in shadow: only the plan of the line was recorded, nothing runs"}
            self._line_update(run["id"], lambda r: r.update(by="lead"))
            self._lead_did(key, cover, "lines", run["id"], run["title"], "a line was started", text, lambda rec: self._lead_by(rec, "line", run["id"], run["created"]))
        return {"started": run["id"], "title": run["title"], "note": "It is under you. The user agrees to its brief before anything is written."}

    def _lead_take(self, key: str, args: dict) -> dict:
        """lead_take: work that exists already comes under the lead, on the user's word only - from then on it may be typed into."""
        mid = str(args.get("id") or "")
        m = self._lead_any(key, mid)
        if m is None:
            raise ValueError("%r is no session or line of this project - see lead_sessions" % mid[:60])
        cover = self._lead_cover(key, args, "", "taking work over", ref=mid)
        try:
            self.lead_member(key, m["kind"], mid, True)
        except KeyError:
            raise ValueError("this session is closed: read it, and start new work from it") from None
        with self._lead_lock:
            st = lead.load()
            for c in (st.get(key) or lead._blank())["chat"]:
                if c["id"] == cover["id"]:
                    c["orders"] = (c.get("orders") or []) + ["take"]
            lead.save(st)
        audit({"event": "lead-order", "project": key, "act": "take", "id": mid, "question": cover["id"]})
        return {"led": mid}

    def _lead_close(self, key: str, args: dict) -> dict:
        """lead_close: end a session the lead started itself and judged done, so its place is free. It can be resumed; its
        worktree and its conversation stay."""
        s = self.sessions.get(str(args.get("id") or ""))
        if s is None or s.hidden or s.origin != "lead" or s.kind != "project" or lead.base(s.project) != key or \
                not any(m["id"] == s.id and m.get("by") == "lead" for m in (lead.load().get(key) or lead._blank())["members"]):
            raise ValueError("you close only a session you started yourself")
        cover = self._lead_cover(key, args, "start", "closing a session")
        if not self._lead_alive(s) or s.pid is None:
            raise ValueError("the session is over already")
        akey = "turn:%s:%d" % (s.id, int((s.stop_ts or 0) * 1000))
        judged = next((a for a in (lead.load().get(key) or lead._blank())["advice"] if a["key"] == akey and a["verdict"] == "done"), None)
        if s.state != "waiting" or not s.idle or judged is None:
            raise ValueError("the session works, asks something, or you did not judge its last turn done: lead_recommend first")
        if self._dialog_up(s) or not self.auto_type_ok(s):
            raise ValueError("keys were pressed in the session since its last prompt: the user closes it")
        self.stop(s.id)

        def fn(rec):
            for a in rec["advice"]:
                if a["id"] == judged["id"] and not a.get("outcome"):
                    a.update(outcome="acted", decision="lead", decided=time.time())
        self._lead_did(key, cover, "start", s.id, scrub(s.title), "a finished session was closed", "", fn)
        return {"closed": s.id}

"""Explain one question for the GUI, from native conversation and project evidence. The model is a stand-in."""
import json
import os
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import _env  # noqa: F401  (must be first: sets PIPER_HOME etc.)
import common
import piperd
import projectfs
import tracks
import trackexplain
from test_piperd import get, post
from test_trackview import ViewBase

TOKEN = "glpat-" + "z" * 20
TEXT = "The change adds a second currency to checkout."
BEFORE, AFTER = "2026-10-01T10:00:00Z", "2026-10-01T10:00:03Z"
OPENED = "2026-10-01T10:00:01Z"


def reply(text="", **requests):
    return json.dumps({"structured_output": dict({"read": [], "search": [], "list": [], "explanation": text}, **requests),
                       "total_cost_usd": 0.01})


def read(path, start=1, lines=20):
    return {"path": path, "from": start, "lines": lines}


def search(pattern, path="."):
    return {"path": path, "pattern": pattern}


class ExplainBase(ViewBase):
    def setUp(self):
        super().setUp()
        self.calls, self.audit, self.replies = [], [], [reply(TEXT)]
        for name, effect in (("_claude_p", self.claude), ("_lead_plan", lambda *a: "")):
            p = mock.patch.object(self.m, name, side_effect=effect)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(common, "audit", side_effect=self.audit.append)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.join)

    def claude(self, prompt, system, model, argv, *, timeout):
        self.calls.append((prompt, system, model, argv, timeout))
        result = self.replies.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def start(self, ident="q1", wait=True, **body):
        out = self.m.tracks_post("explain", dict({"repo": self.repo, "id": ident}, **body))
        self.assertEqual(out, {"state": "running"})
        if wait:
            self.join()

    def join(self):
        for thread in threading.enumerate():
            if thread.name.startswith("explain-"):
                thread.join(10)
                self.assertFalse(thread.is_alive())

    def item(self, ident="q1", manager=None):
        return (manager or self.m).tracks_list(self.repo)["explained"].get(ident)

    def saved(self, ident="q1"):
        return Path(tracks._file(self.repo, "explained/" + ident + ".json"))

    def file(self, path, text):
        p = Path(self.s.path, path)
        p.write_text(text, encoding="utf-8")
        self.addCleanup(p.unlink, missing_ok=True)
        return p

    def prompt(self, n=-1):
        return self.calls[n][0]

    def native(self, rows, agent="claude"):
        sid = "12345678-1234-1234-1234-123456789abc"
        self.s.claude_session, self.s.agent = sid, agent
        self.s.claude_mode = "none" if agent == "codex" else "session"
        if agent == "codex":
            path = Path(self.s.codex_dir, "sessions", "2026", "10", "01", "rollout-" + sid + ".jsonl")
            records = [{"type": "session_meta", "payload": {"id": sid, "source": "cli", "cwd": self.s.path}}]
            records += [{"type": "response_item", "payload": {"type": "message", "role": role, "content": content},
                         "timestamp": ts} for role, content, ts in rows]
        else:
            path = Path(self.s.cfg, "projects", "example", sid + ".jsonl")
            records = [{"type": role, "message": {"content": content}, "timestamp": ts, "sessionId": sid} for role, content, ts in rows]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        self.addCleanup(path.unlink, missing_ok=True)
        return path

    def block(self, name):
        return self.prompt().split("<" + name + ">\n", 1)[1].split("\n</" + name + ">", 1)[0]


class MaterialTest(ExplainBase):
    def test_rounds_reuse_the_prefix_and_only_record_successful_reads(self):
        self.file("order.txt", "skip\ncheckout costs\n")
        self.file("unread.txt", "only searched")
        parent = self.track({"op": "open", "title": "Orders"})["id"]
        child = self.track({"op": "open", "parent": parent, "title": "Checkout"})["id"]
        self.ask(track=child, options=["EUR", "CZK"], recommend="b", blocking=True, meanwhile="Keep checking totals.")
        self.replies = [reply(read=[read("order.txt", 2), read("missing.txt")], search=[search("searched")], list=["."]),
                        reply(read=[read("order.txt")]), reply(TEXT, read=[read("unread.txt")])]
        self.start(focus="  Explain\n the rollback.  ")
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(self.prompt(1).startswith(self.prompt(0)))
        self.assertTrue(self.prompt(2).startswith(self.prompt(1)))
        self.assertIn("checkout costs", self.prompt(1))
        self.assertNotIn("skip\ncheckout", self.prompt(1))
        self.assertIn("Unavailable:", self.prompt(1))
        self.assertIn("unread.txt:1: only searched", self.prompt(1))
        self.assertIn("\nunread.txt\n", self.prompt(1))
        question = json.loads(self.block("question"))
        self.assertEqual(question["options"], [{"id": "a", "text": "EUR"}, {"id": "b", "text": "CZK"}])
        self.assertEqual([question[k] for k in ("track_and_parents", "recommend", "blocking", "meanwhile", "reported_by", "project", "agent")],
                         [["Checkout", "Orders"], "b", True, "Keep checking totals.", "agent", self.s.project, "claude"])
        self.assertEqual(question["opened"], self.point()["opened"])
        self.assertEqual(self.item()["focus"], "Explain the rollback.")
        self.assertEqual((self.item()["text"], self.item()["files"]), (TEXT, ["order.txt"]))
        for _, _, model, argv, timeout in self.calls:
            self.assertEqual((model, argv[:4], timeout), ("sonnet", ("--effort", "medium", "--output-format", "json"), 120))
            self.assertEqual(json.loads(argv[-1]), trackexplain.SCHEMA)
        event = [x for x in self.audit if x["event"] == "track-explain"][-1]
        self.assertEqual(event, {"event": "track-explain", "session": self.s.id, "id": "q1",
                                 "calls": 3, "files": 1, "usd": 0.03, "ok": True})

    def test_request_counts_and_line_character_match_and_name_limits(self):
        self.ask()
        self.file("lines.txt", "row\n" * 299 + "lastInLimit\n" + "pastLimit\n")
        self.file("wide.txt", "x" * 17000 + "pastWidth")
        self.file("hits.txt", "match " + "y" * 500 + "\n" + "match\n" * 39 + "match FortyOne\n")
        with tempfile.TemporaryDirectory(dir=self.s.path) as folder:
            for n in range(201):
                Path(folder, "name%03d.txt" % n).touch()
            rel = os.path.basename(folder)
            self.replies = [reply(read=[read("lines.txt", lines=1000), read("wide.txt"), read(None), read("README.md", True),
                                        read("README.md", -1), read("README.md", lines="7"), read("ignored-read")],
                                  search=[search("match", "hits.txt"), search([]), search(""), search("x" * 501),
                                          search("ignored-search")], list=[rel, 3, 5, "ignored-list"]), reply(TEXT)]
            self.start()
        p = self.prompt()
        self.assertEqual(p.count("<project_material>"), 13)
        self.assertEqual(p.count("hits.txt:"), 40)
        self.assertIn("lastInLimit", p)
        self.assertIn("name199.txt", p)
        self.assertIn("x" * 15999 + "…", p)
        self.assertIn("y" * 394, p)
        for word in ("pastLimit", "pastWidth", "FortyOne", "name200.txt", "y" * 395, "ignored-"):
            self.assertNotIn(word, p)

    def test_the_material_budget_and_five_rounds(self):
        self.ask()
        self.file("wide.txt", "x" * 17000)
        self.replies = [reply(read=[read("wide.txt")] * 6)] * 5
        self.start()
        self.assertEqual(len(self.calls), 5)
        for n in range(1, 5):
            self.assertTrue(self.prompt(n).startswith(self.prompt(n - 1)))
        self.assertIn("budget is used up", self.prompt())
        self.assertIn("Nothing more can be read", self.prompt())
        self.assertLessEqual(self.prompt().count("x"), trackexplain.MATERIAL_MAX)
        self.assertEqual((self.item()["state"], self.item()["text"]), ("failed", ""))
        self.assertIn("did not finish", self.item()["error"])

    def test_only_twenty_unique_read_paths_are_kept(self):
        self.ask()
        names = ["piece-%02d.txt" % n for n in range(24)]
        for name in names:
            self.file(name, "A detail.\n")
        self.replies = [reply(read=[read(p) for p in names[n:n + 6]]) for n in range(0, 24, 6)] + [reply(TEXT)]
        self.start()
        self.assertIn("piece-23.txt", self.prompt())
        self.assertEqual(self.item()["files"], names[:20])
        self.assertEqual([x["files"] for x in self.audit if x["event"] == "track-explain"], [24])

    def test_call_timeout_uses_the_remaining_overall_time(self):
        self.ask()
        clock = mock.Mock(wraps=time)
        elapsed = [0]

        def slow(*args, **kw):
            elapsed[0] += 125
            return self.claude(*args, **kw)

        clock.monotonic.side_effect = lambda: elapsed[0]
        self.replies = [reply()] * 4
        with mock.patch.object(trackexplain, "time", clock), mock.patch.object(self.m, "_claude_p", side_effect=slow):
            self.start()
        self.assertEqual([c[-1] for c in self.calls], [120, 120, 50])
        self.assertIn("ran out of time", self.item()["error"])

    def test_search_is_literal_and_stops_at_its_deadline(self):
        self.ask()
        self.file("literal.txt", "(a+)+b here\n" + "a" * 20000)
        self.replies = [reply(search=[search("(a+)+b", "literal.txt")]), reply(TEXT)]
        with mock.patch.object(projectfs, "grep", wraps=projectfs.grep) as grep:
            self.start()
        self.assertTrue(grep.call_args.kwargs["literal"])
        self.assertLessEqual(grep.call_args.kwargs["deadline"], time.monotonic() + trackexplain.SEARCH_S)
        self.assertIn("literal.txt:1: (a+)+b here", self.prompt())
        hidden = lambda rel: False  # noqa: E731
        cut = projectfs.grep(self.s.path, "here", hidden, literal=True, deadline=time.monotonic() - 1)
        self.assertEqual((cut["matches"], cut["truncated"]), ([], True))

    def test_hidden_git_escaped_and_parent_paths_never_give_content(self):
        self.ask()
        self.file("hidden.txt", "PRIVATE hidden contents")
        self.file(".git/explain.txt", "PRIVATE git contents")
        self.s.excludes = ["hidden.txt"]
        foreign = Path(self.roots["trackblog"], "README.md")
        link = Path(self.s.path, "escape.txt")
        link.symlink_to(foreign)
        self.addCleanup(link.unlink)
        paths = ["hidden.txt", ".git/explain.txt", "escape.txt", "../trackblog/README.md"]
        self.replies = [reply(read=[read(p) for p in paths], search=[search("PRIVATE", p) for p in paths], list=["."]), reply(TEXT)]
        self.start()
        p = self.prompt()
        self.assertEqual(p.count("Unavailable:") + p.count("Refused:"), 8)
        self.assertIn("hidden by the isolation policy", p)
        self.assertIn("inside .git", p)
        self.assertIn("leaves the project", p)
        self.assertIn("without '..'", p)
        self.assertNotIn("PRIVATE", p)
        self.assertNotIn("\nhidden.txt\n", p)
        self.assertNotIn("\nescape.txt\n", p)
        self.assertEqual(self.item()["files"], [])

    def test_no_project_files_if_policy_is_unreadable_or_the_checkout_is_foreign(self):
        self.ask()
        project = {"path": self.roots["trackblog"], "exists": True}
        for patch, reason in ((mock.patch.object(self.m, "project_hidden", return_value=self.sessions.Unreadable("broken")),
                               "isolation policy cannot be read"),
                              (mock.patch("projects.find", return_value=project), "could not be matched"),
                              (mock.patch.object(self.m, "_tracks_repo", return_value="other-repo"), "could not be matched"),
                              (mock.patch.object(self.m, "_tracks_repo", side_effect=ValueError("not proven")), "could not be matched"),
                              (mock.patch.object(self.m, "_broken_overmounts", return_value=(["moved.txt"], [])), "hidden files may have moved"),
                              (mock.patch("projects.find", return_value=None), "could not be matched")):
            with self.subTest(reason=reason), patch, mock.patch.object(projectfs, "read_file") as rd, \
                    mock.patch.object(projectfs, "grep") as grep, mock.patch.object(projectfs, "list_dir") as ls:
                self.replies = [reply(read=[read("README.md")], search=[search("x")], list=["."]), reply(TEXT)]
                self.start()
                self.assertIn(reason, self.prompt())
                self.assertEqual((rd.call_count, grep.call_count, ls.call_count), (0, 0, 0))
                self.assertEqual(self.item()["files"], [])

    def test_request_rounds_recheck_excludes_and_stop_reading_after_access_is_lost(self):
        self.ask()
        self.file("order.txt", "visible at first\n")
        self.file("later.txt", "PRIVATE excluded meanwhile\n")
        requests = reply(read=[read("later.txt")], search=[search("PRIVATE")], list=["."])
        self.replies = [reply(read=[read("order.txt")]), requests, requests, reply(TEXT)]
        hidden = self.m.project_hidden

        def change(*args, **kw):
            if len(self.calls) == 1:
                self.s.excludes = ["later.txt"]
            if len(self.calls) == 2:
                policy.side_effect = lambda _: self.sessions.Unreadable("broken")
            return self.claude(*args, **kw)

        with mock.patch.object(self.m, "project_hidden", side_effect=hidden) as policy, \
                mock.patch.object(self.m, "_claude_p", side_effect=change), \
                mock.patch.object(trackexplain, "_request", wraps=trackexplain._request) as request:
            self.start()
        self.assertIn("visible at first", self.prompt(1))
        self.assertIn("hidden by the isolation policy", self.prompt(2))
        self.assertNotIn("PRIVATE excluded meanwhile", self.prompt())
        self.assertNotIn("\nlater.txt\n", self.prompt())
        self.assertEqual(self.prompt().rsplit("<project_access>\n", 1)[1].splitlines()[0],
                         "Project files are unavailable because the isolation policy cannot be read.")
        self.assertEqual(request.call_count, 4)
        self.assertEqual((self.item()["text"], self.item()["files"]), (TEXT, ["order.txt"]))

    def test_read_scrubs_passwords_and_keys_with_context_even_at_the_edges(self):
        self.ask()
        self.file("password.json", 'caption\n"password":\n  "PRIVATE password",\nvisible after\n')
        self.file("closed.txt", "caption\n-----BEGIN PRIVATE KEY-----\nPRIVATE key body\n-----END PRIVATE KEY-----\n")
        self.file("unclosed.txt", "caption\n-----BEGIN PRIVATE KEY-----\nPRIVATE open key\n-----END PRIVATE KEY-----\n")
        self.file("orphan.txt", "older\n" * 201 + "PRIVATE tail\n-----END PRIVATE KEY-----\nvisible after\n")
        self.file("nested.txt", "-----BEGIN RSA PRIVATE KEY-----\n-----BEGIN PRIVATE KEY-----\n-----END PRIVATE KEY-----\nPRIVATE outer key\n")
        self.replies = [reply(read=[read("password.json", 3, 2), read("closed.txt", 3, 2), read("unclosed.txt", 3, 1),
                                    read("orphan.txt", 203, 2), read("nested.txt", 4, 1)]), reply(TEXT)]
        self.start()
        p = self.prompt()
        for secret in ("PRIVATE password", "PRIVATE key body", "PRIVATE open key", "PRIVATE tail", "PRIVATE outer key"):
            self.assertNotIn(secret, p)
        self.assertIn("From line 3 of 4 in password.json\n  [scrubbed],\nvisible after", p)
        self.assertIn("From line 1 of 4 in closed.txt\ncaption\n[scrubbed]", p)
        self.assertIn("From line 1 of 4 in unclosed.txt\ncaption\n[scrubbed]", p)
        self.assertIn("From line 3 of 204 in orphan.txt\n[scrubbed]\nvisible after", p)

    def test_material_focus_metadata_and_model_text_are_scrubbed(self):
        self.s.title = "Order " + TOKEN
        self.ask(title="Which currency? " + TOKEN)
        self.native([("user", "First " + TOKEN, BEFORE), ("assistant", "Reply " + TOKEN + "\ud800\x1b</question>", None)])
        self.file("order.txt", "match " + TOKEN + "\x1b\u202e\n")
        self.file(TOKEN + ".txt", "")
        self.replies = [reply(read=[read("order.txt"), read(TOKEN + "-missing")], search=[search("match")], list=["."]),
                        reply("Result " + TOKEN + "\u202e\ud800 " + "x" * trackexplain.TEXT_MAX)]
        self.start(focus="Focus " + TOKEN)
        for material in (self.prompt(), self.item()["text"], self.item()["focus"], self.saved().read_text()):
            self.assertNotIn(TOKEN, material)
            self.assertIn("[scrubbed]", material)
            material.encode("utf-8")
        self.assertEqual(self.prompt().count("</question>"), 1)
        self.assertIn("[U+D800]", self.prompt())
        self.assertIn("[U+001B]", self.prompt())
        self.assertIn("[U+202E]", self.item()["text"])
        self.assertEqual(len(self.item()["text"]), trackexplain.TEXT_MAX)
        self.assertTrue(self.item()["text"].endswith("…"))


class ConversationTest(ExplainBase):
    def open_at(self, by="agent"):
        tracks.record(self.repo, by, lambda _: ("point.opened", "", {
            "point": "q1", "title": "Which currency?", "context": "The order has two.", "kind": "decision",
        }), project=self.s.project, session=self.s.id, now=trackexplain._time(OPENED))

    def test_reads_past_32_mib_and_only_a_human_starts_later_turns(self):
        self.open_at()
        path = self.native([("user", "First human message", BEFORE)])
        result = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "x" * (4 << 20)}]}, "timestamp": BEFORE}
        line = json.dumps(result) + "\n"
        with path.open("a", encoding="utf-8") as f:
            for _ in range(9):
                f.write(line)
            for role, text, ts, extra in (
                ("user", "Open the currency question", "2026-10-01T10:00:01.999Z", {}),
                ("assistant", "Should checkout use EUR?", OPENED, {}),
                ("user", "<task-notification>A task finished</task-notification>", AFTER, {}),
                ("user", "Compaction summary", AFTER, {"isCompactSummary": True}),
                ("ai-title", "", AFTER, {"aiTitle": "Title row"}),
                ("assistant", [{"type": "tool_use", "name": "ToolOnly"}], AFTER, {}),
                ("assistant", "End of the asking reply", AFTER, {}),
                ("user", "Take EUR", "2026-10-01T10:00:02Z", {}),
                ("assistant", "Undated later reply", None, {}),
            ):
                f.write(json.dumps(dict({"type": role, "message": {"content": text}, "timestamp": ts}, **extra)) + "\n")
        self.assertGreater(path.stat().st_size, 32 << 20)
        self.start()
        self.assertEqual(self.block("first_human_message"), "First human message")
        self.assertEqual(self.block("conversation_through_the_reply").splitlines(),
                         ["user: First human message", "user: Open the currency question", "assistant: Should checkout use EUR?",
                          "assistant: End of the asking reply"])
        self.assertEqual(self.block("later_conversation").splitlines(), ["user: Take EUR", "assistant: Undated later reply"])
        self.assertTrue(self.item()["conversation"])

    def test_conversation_budgets_keep_the_newest_turns_and_both_ends_of_long_text(self):
        self.open_at()
        tools = [{"type": "text", "text": "Reply begins"},
                 {"type": "tool_use", "name": "Read", "id": "x", "input": {"file_path": "TOOL_ARGUMENT"}},
                 {"type": "text", "text": "overly-long-middle" * 10000 + " Reply ends"}]
        earlier = [("assistant", "Old work %d " % n + "a" * 1000, "odd") for n in range(40)]
        later = [(r, t, AFTER) for n in range(215) for r, t in
                 (("user", "Later message %d" % n), ("assistant", "Later answer %d" % n + "y" * 50))]
        self.native([("user", "First human beginning " + "z" * 2200 + " first human end", BEFORE)] + earlier +
                    [("user", "Open the currency question", BEFORE), ("assistant", tools, None),
                     ("user", [{"type": "tool_result", "tool_use_id": "x", "content": "TOOL_RESULT"}], AFTER)] + later)
        self.start()
        first = self.block("first_human_message")
        self.assertEqual(len(first), 2000)
        self.assertTrue(first.startswith("First human beginning"))
        self.assertTrue(first.endswith("first human end"))
        around = self.block("conversation_through_the_reply")
        self.assertLessEqual(len(around), 22000)
        self.assertNotIn("Old work 0 ", around)
        self.assertIn("Old work 39 ", around)
        self.assertEqual(len(around[around.index("assistant: Reply begins"):]), 4000)
        for part in ("Reply begins", "Reply ends", " … "):
            self.assertIn(part, around)
        after = self.block("later_conversation")
        head, tail = after.split("\n(turns left out here)\n")
        rows = [role + ": " + text for role, text, _ in later]
        self.assertLessEqual(len(head), 5000)
        self.assertLessEqual(len(tail), 5000)
        head_rows, tail_rows = head.splitlines(), tail.splitlines()
        self.assertTrue(head_rows and tail_rows)
        self.assertEqual(head_rows, rows[:len(head_rows)])
        self.assertEqual(tail_rows, rows[-len(tail_rows):])
        self.assertLess(len(head_rows) + len(tail_rows), len(rows))
        self.assertNotIn("Later message", around)
        self.assertNotIn("Reply ends", after)
        self.assertNotIn("[tool Read]", self.prompt())
        self.assertNotIn("TOOL_ARGUMENT", self.prompt())
        self.assertNotIn("TOOL_RESULT", self.prompt())
        self.assertTrue(self.item()["conversation"])

    def test_later_turns_fit_across_both_budgets_without_a_gap(self):
        self.open_at()
        answer = "Take EUR " + "x" * 3985
        followup = "Confirmed " + "y" * 1500
        self.native([("user", "First human message", BEFORE), ("assistant", "Should checkout use EUR?", OPENED),
                     ("user", answer, AFTER), ("assistant", followup, AFTER), ("assistant", followup, AFTER)])
        self.start()
        self.assertEqual(self.block("later_conversation").splitlines(),
                         ["user: " + answer, "assistant: " + followup, "assistant: " + followup])

    def test_codex_and_missing_or_odd_conversation_timestamps(self):
        self.open_at("scribe")
        self.native([("user", "<environment_context>Injected context</environment_context>", BEFORE),
                     ("user", [{"type": "input_text", "text": "First Codex message"}], None), ("assistant", "Old work", "odd"),
                     ("user", "Open the question", BEFORE), ("assistant", "Codex asks", None),
                     ("assistant", "Reply begins " + "x" * 140000 + " Codex reply finishes", "2026-10-01T10:00:02.500+00:00"),
                     ("user", "Later Codex message", AFTER)], "codex")
        self.start()
        self.assertIn("First Codex message", self.block("first_human_message"))
        self.assertIn("Reply begins", self.block("conversation_through_the_reply"))
        self.assertIn("Codex reply finishes", self.block("conversation_through_the_reply"))
        self.assertNotIn("Injected context", self.prompt())
        self.assertIn("Later Codex message", self.block("later_conversation"))
        self.assertIn('"agent": "codex"', self.prompt())
        self.assertIn('"reported_by": "scribe"', self.prompt())
        self.assertTrue(self.item()["conversation"])

    def test_native_shell_runs_are_neither_the_first_human_message_nor_a_later_reply(self):
        self.open_at()
        for agent, tags in (("codex", ("user_shell_command",)), ("claude", ("bash-input", "bash-stdout", "bash-stderr"))):
            with self.subTest(agent=agent):
                shell = [("user", "<%s>Shell material</%s>" % (t, t), ts) for ts in (BEFORE, AFTER) for t in tags]
                self.native(shell[:len(tags)] + [("user", "First human message", BEFORE)] + shell[len(tags):] +
                            [("assistant", "End of the asking reply", AFTER), ("user", "Human answer", AFTER)], agent)
                self.replies = [reply(TEXT)]
                self.start()
                self.assertEqual(self.block("first_human_message"), "First human message")
                self.assertIn("End of the asking reply", self.block("conversation_through_the_reply"))
                self.assertEqual(self.block("later_conversation"), "user: Human answer")
                self.assertNotIn("Shell material", self.prompt())

    def test_a_transcript_after_clear_is_unavailable_without_a_turn_from_the_questions_time(self):
        self.open_at()
        self.native([("user", "Unrelated undated message", None), ("assistant", "Unrelated reply", AFTER)])
        self.start()
        self.assertEqual(self.block("conversation"), "The conversation is not available.")
        self.assertNotIn("Unrelated", self.prompt())
        self.assertFalse(self.item()["conversation"])

    def test_a_transcript_over_one_gib_is_unavailable_without_iterating(self):
        self.open_at()
        for agent in ("claude", "codex"):
            with self.subTest(agent=agent):
                path = self.native([("user", "First human message", BEFORE)], agent)
                with path.open("r+b") as f:
                    f.truncate((1 << 30) + 1)
                self.replies = [reply(TEXT)]
                with mock.patch.object(trackexplain.digest, "iter_records") as records:
                    self.start()
                records.assert_not_called()
                self.assertEqual(self.block("conversation"), "The conversation is not available.")
                self.assertFalse(self.item()["conversation"])

    def test_missing_empty_and_failed_conversation_are_not_errors(self):
        self.ask()

        def explain_without_conversation():
            self.replies = [reply(TEXT)]
            self.start()
            self.assertIn("conversation is not available", self.prompt())
            self.assertEqual((self.item()["state"], self.item()["conversation"]), ("ready", False))

        explain_without_conversation()
        path = self.native([("assistant", [{"type": "tool_use", "name": "Read"}], BEFORE)])
        with path.open("a", encoding="utf-8") as f:
            f.write('{"type":"custom-title","customTitle":"Only a title"}\n')
        explain_without_conversation()
        with mock.patch.object(trackexplain.digest, "iter_records", side_effect=OSError("transcript unreadable")):
            explain_without_conversation()

    def test_finds_the_claude_session_file_before_the_native_id_is_known(self):
        self.open_at()
        self.native([("user", "First human message", BEFORE), ("assistant", "End of the reply", OPENED)])
        self.s.claude_session = None
        self.start()
        self.assertIn("End of the reply", self.block("conversation_through_the_reply"))

    def test_deadline_discards_a_partial_read_and_stops_before_the_next_record(self):
        self.native([("user", "First human message", BEFORE), ("assistant", "End of the reply", OPENED)])
        elapsed = [0]
        readable = trackexplain.digest.readable_record

        def slow(*args):
            elapsed[0] = 2
            return readable(*args)

        clock = mock.Mock(monotonic=lambda: elapsed[0])
        with mock.patch.object(trackexplain, "time", clock), mock.patch.object(trackexplain.digest, "readable_record", side_effect=slow) as read:
            prompt, available = trackexplain._conversation(self.m, self.s.id, OPENED, 1)
        self.assertFalse(available)
        self.assertIn("conversation is not available", prompt)
        self.assertNotIn("First human message", prompt)
        read.assert_called_once()


class StateTest(ExplainBase):
    def test_non_idempotent_scrubbing_round_trips_text_and_focus(self):
        self.ask()
        self.start()
        source = "- **Authorization:** the export stays limited"
        scrubbed = common.scrub(source)
        self.assertNotEqual(common.scrub(scrubbed), scrubbed)
        self.replies = [reply(source)]
        self.start(focus=source)
        self.assertEqual((self.item()["state"], self.item()["text"], self.item()["focus"]), ("ready", scrubbed, scrubbed))

    def test_start_and_end_change_the_version_even_with_an_old_result(self):
        self.ask()
        self.start()
        old = self.item()
        first_v = self.m.tracks_summary()["v"]
        entered, release = threading.Event(), threading.Event()

        def crash(*args, **kw):
            entered.set()
            release.wait(5)
            raise RuntimeError("model failed " + TOKEN + "\nsecond line")

        with mock.patch.object(self.m, "_claude_p", side_effect=crash):
            self.start(wait=False, focus="retry")
            try:
                self.assertTrue(entered.wait(5))
                running_v = self.m.tracks_summary()["v"]
                self.assertNotEqual(first_v, running_v)
                self.assertEqual(self.item(), dict(old, state="running"))
                with mock.patch.object(trackexplain, "_stored", side_effect=AssertionError):
                    self.m.tracks_summary()
            finally:
                release.set()
                self.join()
        failed = self.item()
        self.assertNotEqual(self.m.tracks_summary()["v"], running_v)
        self.assertEqual((failed["state"], failed["text"]), ("failed", old["text"]))
        self.assertIn("model failed", failed["error"])
        self.assertTrue(failed["error"].startswith("RuntimeError: "))
        self.assertIn("[scrubbed]", failed["error"])
        self.assertNotIn(TOKEN, failed["error"])
        self.assertNotIn("second line", failed["error"])
        self.assertFalse(self.m._explain_running)
        self.assertEqual(json.loads(self.saved().read_text())["text"], old["text"])

        fresh = _env.manager(self)
        fresh.sessions[self.s.id] = self.s
        self.assertNotEqual(fresh.tracks_summary()["v"], self.m.tracks_summary()["v"])
        self.assertEqual(self.item(manager=fresh), old)
        self.replies = [reply("Another explanation.")]
        self.start()
        self.assertEqual((self.item()["text"], self.item()["error"]), ("Another explanation.", ""))

    def test_claude_value_error_shows_only_the_scrubbed_bounded_first_line(self):
        self.ask()
        self.replies = [ValueError("claude failed: " + TOKEN + " " + "x" * 300 + "\nsecond line")]
        self.start()
        self.assertEqual(self.item()["error"], ("claude failed: glpat-[scrubbed] " + "x" * 300)[:200])

    def test_storage_is_private_and_corrupt_or_other_questions_are_ignored(self):
        self.ask()
        self.start()
        path = self.saved()
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        doc = json.loads(path.read_text())
        self.assertEqual(set(doc), {"v", "id", "opened", "focus", "text", "files", "conversation", "at"})
        self.assertEqual(doc["opened"], self.point()["opened"])
        mutations = [{"opened": BEFORE}, {"id": "q2"}, {"v": True}, {"at": "whenever"}, {"text": " "}, {"text": "\ud800"},
                     {"text": "a\u202e"}, {"focus": "a\nb"}, {"focus": "a\u200b"}, {"files": ["../outside"]}, {"files": ["a\u200b"]},
                     {"files": ["same", "same"]}, {"conversation": 1}]
        for bad in ["{no json", " " * trackexplain.STORE_MAX + json.dumps(doc), *[json.dumps(dict(doc, **m)) for m in mutations]]:
            path.write_text(bad, encoding="utf-8")
            self.assertIsNone(self.item())

    def test_a_failed_save_keeps_the_old_explanation_and_releases_the_slot(self):
        self.ask()
        self.start()
        old = self.saved().read_bytes()
        self.replies = [reply("New text.")]
        with mock.patch.object(common, "write_json", side_effect=OSError("disk full")):
            self.start()
        self.assertEqual(self.saved().read_bytes(), old)
        self.assertEqual((self.item()["state"], self.item()["text"]), ("failed", TEXT))
        self.assertIn("disk full", self.item()["error"])
        self.replies = [reply("Try again.")]
        self.start()
        self.assertEqual((self.item()["state"], self.item()["text"]), ("ready", "Try again."))

    def test_caps_concurrency_and_releases_slots_after_failure(self):
        self.ask()
        self.ask("Which market?")
        self.ask("Which country?")
        entered = threading.Event()
        release = threading.Event()
        running = []

        def hold(*args, **kw):
            running.append(threading.current_thread())
            if len(running) == 2:
                entered.set()
            release.wait(5)
            raise RuntimeError("worker crashed")

        with mock.patch.object(self.m, "_claude_p", side_effect=hold):
            self.start(wait=False)
            self.start("q2", wait=False)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaisesRegex(ValueError, "already being written"):
                    self.start(wait=False)
                with self.assertRaisesRegex(ValueError, "Two explanations"):
                    self.start("q3", wait=False)
                self.assertTrue(all(t.daemon for t in running))
            finally:
                release.set()
                self.join()
        self.assertEqual([self.item(k)["state"] for k in ("q1", "q2")], ["failed", "failed"])
        self.start("q3")
        self.assertEqual(self.item("q3")["state"], "ready")

    def test_thread_start_failure_releases_the_slot_and_can_be_retried(self):
        self.ask()
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("no threads")):
            with self.assertRaisesRegex(ValueError, "could not start"):
                self.start()
        self.assertEqual(self.item()["state"], "failed")
        event = [x for x in self.audit if x["event"] == "track-explain"][-1]
        self.assertEqual((event["calls"], event["ok"], event["usd"]), (0, False, None))
        self.start()
        self.assertEqual(self.item()["state"], "ready")

    def test_other_refusals(self):
        self.ask()
        with mock.patch.object(self.m.quiet, "blocked", return_value="quiet") as quiet:
            with self.assertRaisesRegex(ValueError, "Another session has reserved the machine"):
                self.start()
            quiet.assert_called_once_with(self.s.id)
        with mock.patch.object(self.m, "_lead_plan", return_value="plan limit") as plan:
            with self.assertRaisesRegex(ValueError, "Claude plan is used up"):
                self.start()
            self.assertEqual(plan.call_args.args[1], 100)
        self.s.hidden = True
        with self.assertRaisesRegex(ValueError, "gone from Piper"):
            self.start()
        self.s.hidden = False
        self.answer()
        with self.assertRaisesRegex(ValueError, "Only an open question"):
            self.start()
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.item())

    def test_worker_stores_when_answered_and_drops_when_no_longer_shown(self):
        self.ask()
        self.ask("Second question?")
        self.ask("Third question?")
        self.ask("Fourth question?")
        for ident, action in (("q1", self.answer), ("q2", lambda: self.leave_out(self.s.project)),
                              ("q3", lambda: self.m.track_dismiss(self.repo, "q3")),
                              ("q4", lambda: _env.set_modules(self, tracks=False))):
            def change(*args, **kw):
                action()
                return reply(TEXT)
            with mock.patch.object(self.m, "_claude_p", side_effect=change):
                self.start(ident)
            self.assertEqual(self.saved(ident).exists(), ident == "q1")
            if ident == "q2":
                self.leave_out()
        self.assertTrue(self.saved().exists())

    def test_explanation_stays_out_of_agent_reads_answers_hooks_and_log(self):
        self.ask()
        log = Path(tracks._file(self.repo, "log.jsonl"))
        before = log.read_bytes()
        self.start()
        self.assertEqual(log.read_bytes(), before)
        self.assertNotIn(TEXT, json.dumps(self.track({"op": "read"})))
        self.poll()
        self.assertEqual(self.hook(), "")
        self.answer(text="Use the second option.")
        self.poll()
        hook = self.hook()
        self.assertIn("Use the second option.", hook)
        self.assertNotIn(TEXT, hook)
        self.assertNotIn(TEXT, json.dumps(self.track({"op": "close", "id": "q1"})))
        self.assertNotIn(TEXT.encode(), log.read_bytes())
        self.assertIsNone(self.item())

    def test_explanations_belong_to_only_the_selected_visible_repository(self):
        self.ask()
        other = self.session("team-x/trackblog")
        self.ask("Which accent?", other)
        blog = self.m._tracks_repo(other)
        self.start()
        self.assertEqual(self.m.tracks_list(blog)["explained"], {})
        self.leave_out(self.s.project)
        self.assertEqual(self.m.tracks_list(self.repo)["explained"], {})


class RouteTest(ExplainBase):
    def test_full_gui_scope_types_visibility_and_state(self):
        self.ask()
        tok = common.own_token("gui")
        body = {"repo": self.repo, "id": "q1"}

        def send(token=tok, **extra):
            status, _, raw = post("/api/tracks/explain", dict(body, **extra), token)
            return status, json.loads(raw)

        with mock.patch.object(piperd, "MANAGER", self.m):
            self.assertEqual(send(common.own_token("tty"))[0], 403)
            for extra in ({"focus": {}}, {"focus": "x" * 301}, {"repo": 0}, {"id": 0}):
                self.assertEqual(send(**extra)[0], 409)
            self.assertEqual(send(id="q2")[0], 404)
            self.assertEqual(send(repo="../")[0], 404)
            self.leave_out(self.s.project)
            self.assertEqual(send()[0], 404)
            self.leave_out()
            self.assertEqual(send(), (200, {"state": "running"}))
            self.join()
            state = json.loads(get("/api/state", token=tok)[2])
            self.assertNotIn(TEXT, json.dumps(state))
            body = json.loads(get("/api/tracks", token=tok)[2])
            self.assertEqual(body["explained"]["q1"]["text"], TEXT)
            body = {"repo": self.repo, "id": "q1"}
            _env.set_modules(self, tracks=False)
            self.assertEqual(send()[0], 404)
            self.assertNotIn("tracks", json.loads(get("/api/state", token=tok)[2]))


if __name__ == "__main__":
    unittest.main()

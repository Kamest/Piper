"""The DB client's Manager side (dbtools.py) over a real dbworker.py child with the SQLite test
driver (dbfake_sqlite.py): registry and scope, cards per class, masking, the preview gate,
idempotence, the post-approval budget, server pinning, the audit, the GUI backend and the
piperd routes."""
import json
import contextlib
import re
import os
import zlib
import socket
import sqlite3
import subprocess
import shutil
import sys
import threading
import time
import unittest
from unittest import mock

import _env
import common
import dbsql
import dbtools
import stackview

HERE = os.path.dirname(os.path.abspath(__file__))
# a long, non-periodic cell (a CMS text): a cut part of it never repeats further on
LONG = "".join(__import__("hashlib").sha1(str(i).encode()).hexdigest() for i in range(225))   # 9000 chars


def mkdb(path, server="srv-1"):
    if os.path.exists(path):
        os.unlink(path)
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE _server (id TEXT); INSERT INTO _server VALUES ('%s');
        CREATE TABLE customer (id INTEGER PRIMARY KEY, name TEXT, email TEXT, note TEXT);
        INSERT INTO customer VALUES (1, 'Ann', 'ann@example.com', 'short'), (2, 'Bob', 'bob@example.com', '%s');
        CREATE TABLE mem_cache (k TEXT, v TEXT); INSERT INTO mem_cache VALUES ('a', '1');
    """ % (server, LONG))
    c.commit()
    c.close()


class DbBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["PIPER_DB_NO_REAPER"] = "1"
        dbtools.BOUNDARY["sqlite"] = "transaction"   # the test double behaves like MySQL / PostgreSQL here
        os.environ.update({"PIPER_DB_PYTHON": sys.executable,
                           "PIPER_DB_TEST_DRIVERS": os.path.join(HERE, "dbfake_sqlite.py")})
        cls.m = _env.manager(cls)
        cls.root = _env.make_project("dbx", {
            "sql/fix.sql": "UPDATE customer SET name='A' WHERE id=1;\nUPDATE customer SET name='B' WHERE id=2;\n",
            "src/A.java": "class A {}\n"})
        for a in (["init", "-q"], ["add", "."], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "i"]):
            subprocess.run(["git"] + a, cwd=cls.root, capture_output=True)   # a second class: nothing to commit
        cls.key = "team-x/dbx"
        _env.register(cls.key, cls.root)
        cls.other_root = _env.make_project("dbo", {"src/B.java": "class B {}\n"})
        _env.register("team-x/dbo", cls.other_root)
        cls.dbs = {n: os.path.join(_env.ROOT, "%s.sqlite" % n) for n in ("dev", "test", "prod", "other")}

    @classmethod
    def tearDownClass(cls):
        for w in list(cls.m._db_workers.values()):
            w.kill()
        for k in ("PIPER_DB_PYTHON", "PIPER_DB_TEST_DRIVERS"):
            os.environ.pop(k, None)

    def setUp(self):
        for n, p in self.dbs.items():
            mkdb(p)
        conns = [
            {"name": self.key + "/local", "project": self.key, "cls": "dev", "engine": "sqlite", "host": "localhost",
             "port": 1, "database": self.dbs["dev"], "user": "u"},
            {"name": self.key + "/test", "project": self.key, "cls": "test", "engine": "sqlite", "host": "test-db",
             "port": 1, "database": self.dbs["test"], "user": "u"},
            {"name": self.key + "/prod", "project": self.key, "cls": "prod", "engine": "sqlite", "host": "prod-db",
             "port": 1, "database": self.dbs["prod"], "user": "u", "agent_write_enabled": True},
            {"name": "team-x/dbo/test", "project": "team-x/dbo", "cls": "test", "engine": "sqlite", "host": "o",
             "port": 1, "database": self.dbs["other"], "user": "u"},
        ]
        os.makedirs(dbtools.DB_DIR, exist_ok=True)
        common.write_json(dbtools.CONN_FILE, {"connections": conns, "pins": {}, "always": []})
        for c in conns:
            if c["cls"] != "dev":
                dbtools.write_secret(c["name"], "pw-" + c["cls"])
        if os.path.exists(dbtools.CONFIG_FILE):
            os.unlink(dbtools.CONFIG_FILE)
        if os.path.exists(dbtools.AUDIT_FILE):
            os.unlink(dbtools.AUDIT_FILE)
        for w in list(self.m._db_workers.values()):
            w.kill()
        self.m._db_workers.clear()
        self.m._db_ok.clear()
        self.m._db_recent.clear()
        self.m._db_gui_recent.clear()
        self.m._db_meta.clear()
        self.asked, self.answer, self.always = [], True, False

        self.cards = []

        def ask(kind, s, summary, payload, timeout=840, always="", result=None, late=False):
            self.asked.append((kind, summary, always))
            if payload.get("card"):
                self.cards.append(payload["card"])
            if result is not None:
                result["always"] = self.always and bool(always)
                result["answered"] = True
            return self.answer or (self.always and bool(always))
        self.m.ask = ask

    def session(self, key=None, root=None):
        import sessions
        s = sessions.Session(kind="project", project=key or self.key, path=root or self.root, state="ready")
        self.m.sessions[s.id] = s
        self.addCleanup(self.m.sessions.pop, s.id, None)
        return s

    def q(self, s, tool, **args):
        self.m._db_req.t0 = time.time()
        return self.m.tool(s, tool, args)

    def rows(self, db, sql):
        c = sqlite3.connect(self.dbs[db])
        try:
            return c.execute(sql).fetchall()
        finally:
            c.close()



class DbManagerTest(DbBase):
    def test_production_agent_writes_default_to_off_for_legacy_connections(self):
        name = self.key + "/prod"
        s = self.session()
        store = self.m._db_store()
        next(c for c in store["connections"] if c["name"] == name).pop("agent_write_enabled")
        self.m._db_save(store)
        for tool, args in (
            ("db_execute", {"sql": "UPDATE customer SET name='Changed' WHERE id=1"}),
            ("db_execute", {"sql": "CREATE TABLE extra (id INT)"}),
            ("db_script", {"path": "sql/fix.sql"}),
        ):
            with self.subTest(tool=tool, args=args), self.assertRaisesRegex(dbtools.DbError, "Production writes for agents are disabled"):
                self.q(s, tool, connection=name, **args)
        self.assertEqual(self.asked, [])
        self.assertFalse(self.m._db_workers)
        self.assertEqual(self.rows("prod", "SELECT name FROM customer ORDER BY id"), [("Ann",), ("Bob",)])
        self.assertEqual(self.rows("prod", "SELECT name FROM sqlite_master WHERE name='extra'"), [])
        self.assertEqual(self.q(s, "db_query", connection=name, sql="SELECT name FROM customer WHERE id=1")["rows"], [["Ann"]])
        self.assertEqual([kind for kind, *_ in self.asked], ["db_read_prod"])
        res = self.m.db_gui_execute(self.key, name, ["UPDATE customer SET name='Human' WHERE id=1"], confirm="prod")
        self.assertTrue(res["committed"])

    def test_production_agent_write_permission_is_rechecked_after_approval(self):
        name = self.key + "/prod"
        s = self.session()
        asked = []

        def approve(kind, *args, **kwargs):
            asked.append(kind)
            store = self.m._db_store()
            next(c for c in store["connections"] if c["name"] == name)["agent_write_enabled"] = False
            self.m._db_save(store)
            return True

        self.m.ask = approve
        with self.assertRaisesRegex(dbtools.DbError, "Production writes for agents are disabled"):
            self.q(s, "db_script", connection=name, path="sql/fix.sql")
        self.assertEqual(asked, ["db_write_prod"])
        self.assertEqual(self.rows("prod", "SELECT name FROM customer ORDER BY id"), [("Ann",), ("Bob",)])

    def test_production_agent_write_setting_round_trips_in_connection_editors(self):
        name = self.key + "/prod/new"
        draft = {"name": name, "cls": "prod", "host": "prod-db.example.com", "agent_enabled": True}

        def editor():
            return next(c["def"] for c in self.m.db_gui_connections(self.key)["connections"] if c["name"] == name)

        self.m.db_gui_save(self.key, draft, "pw")
        self.assertIs(editor()["agent_write_enabled"], False)
        self.m.db_gui_save(self.key, dict(editor(), agent_write_enabled=True))
        self.assertIs(editor()["agent_write_enabled"], True)
        overview = next(c["def"] for p in self.m.db_gui_all()["projects"] for c in p["connections"] if c["name"] == name)
        self.assertIs(overview["agent_write_enabled"], True)
        with self.assertRaisesRegex(dbtools.DbError, "agent_write_enabled must be a boolean"):
            self.m.db_gui_save(self.key, dict(editor(), agent_write_enabled="true"))
        self.m.db_gui_save(self.key, dict(editor(), agent_write_enabled=False))
        self.assertIs(editor()["agent_write_enabled"], False)

    def test_overview_keeps_extension_database_links_without_sql_connections(self):
        root = _env.make_project("database-dashboard", {"README.md": "dashboard only"})
        _env.register("database-dashboard", root)
        real = dbtools.extensions.collect
        link = {"label": "Database dashboard", "url": "https://db.example.com/"}
        def collect(attr, *args):
            return [link] if attr == "db_links" and args[0] == root else real(attr, *args)
        with mock.patch.object(dbtools.extensions, "collect", side_effect=collect):
            group = next((g for g in self.m.db_gui_all()["projects"] if g["project"] == "database-dashboard"), None)
        self.assertIsNotNone(group)
        self.assertEqual(group["connections"], [])
        self.assertEqual(group["links"], [link])

    def test_connection_metadata_includes_sanitized_idea_read_errors(self):
        def harvest(root, *, errors=None, subdirs=False):
            errors.append("Cannot read .idea/dataSources.xml: permission denied.")
            return []
        with mock.patch.object(self.m, "_db_idea_harvest", side_effect=harvest):
            result = self.m.db_gui_connections(self.key)
        self.assertEqual(result["idea"], [])
        self.assertEqual(result["idea_errors"], ["Cannot read .idea/dataSources.xml: permission denied."])
        self.assertTrue(result["connections"])

    def test_explicit_idea_scan_keeps_stack_databases_and_extension_links(self):
        root = _env.make_project("dbidea-stack", {
            "apps/backend/.idea/dataSources.xml": '<project><data-source name="local"><jdbc-url>jdbc:mysql://db.example.com/shop</jdbc-url></data-source></project>',
        })
        key = "acme/idea-stack"
        _env.register(key, root)
        link = {"label": "Database dashboard", "url": "https://db.example.com/"}
        stack_db = {"instance": "shop", "engine": "mysql", "host": "127.0.0.1", "port": 3306,
                    "user": "reader", "database": "shop"}
        contributions = {"db_dev": [stack_db], "db_links": [link]}
        with mock.patch.object(dbtools.extensions, "collect", side_effect=lambda hook, *_: contributions.get(hook, [])):
            basic = self.m.db_gui_connections(key)
            imported = self.m.db_gui_connections(key, scan_idea=True)
        self.assertEqual(basic["idea"], [])
        self.assertEqual([d["database"] for d in imported["idea"]], ["shop"])
        self.assertEqual(imported["links"], [link])
        self.assertEqual(imported["connections"], basic["connections"])
        self.assertEqual([d["name"] for d in imported["connections"]], [key + "/dev/shop"])
        worktree = _env.make_project("dbidea-stack-worktree", {"README.md": ""})
        session = self.session(key=key, root=worktree)
        self.assertEqual(self.m.db_gui_connections(key, session.id, scan_idea=True)["idea"], [])

    def editor(self, name):
        return next(c["def"] for c in self.m.db_gui_connections(self.key)["connections"] if c["name"] == name)

    def test_editor_probe_does_not_save_draft_password_access_mask_or_pin(self):
        name = self.key + "/test"
        store = self.m._db_store()
        next(c for c in store["connections"] if c["name"] == name).update(agent_enabled=False, mask=True)
        self.m._db_save(store)
        session = self.session()
        self.assertNotIn(name, [c["name"] for c in self.q(session, "db_connections")["connections"]])
        draft = dict(self.editor(name), agent_enabled=True, mask=False)
        before = self.m._db_store()
        secret = dbtools.read_secret(name)
        with mock.patch.object(dbtools, "ENGINES", dbtools.ENGINES + ("sqlite",)):
            result = self.m.db_gui_test(self.key, draft, "draft-password")
        self.assertTrue(result["ok"])
        self.assertTrue(result["schemas"])
        self.assertEqual(self.m._db_store(), before)
        self.assertEqual(dbtools.read_secret(name), secret)
        self.assertFalse(self.m._db_workers)
        self.assertNotIn(name, [c["name"] for c in self.q(session, "db_connections")["connections"]])

    def test_editor_probe_failure_does_not_save_or_replace_an_existing_pin(self):
        name = self.key + "/test"
        store = self.m._db_store()
        store["pins"][name] = {"server_id": "another-server", "hostname": "other"}
        self.m._db_save(store)
        draft = dict(self.editor(name), mask=False)
        with mock.patch.object(dbtools, "ENGINES", dbtools.ENGINES + ("sqlite",)):
            with self.assertRaisesRegex(dbtools.DbError, "DIFFERENT server"):
                self.m.db_gui_test(self.key, draft, "draft-password")
        self.assertEqual(self.m._db_store(), store)
        self.assertEqual(dbtools.read_secret(name), "pw-test")
        self.assertFalse(self.m._db_workers)

    def test_stale_editor_cannot_restore_revoked_agent_access_or_deleted_connection(self):
        name = self.key + "/test"
        with mock.patch.object(dbtools, "ENGINES", dbtools.ENGINES + ("sqlite",)):
            draft = self.editor(name)
            revision = draft["revision"]
            self.m.db_gui_save(self.key, dict(draft, agent_enabled=False, expected_revision=revision))
            revoked = self.m._db_store()
            with self.assertRaisesRegex(dbtools.DbError, "changed or removed"):
                self.m.db_gui_save(self.key, dict(draft, agent_enabled=True, expected_revision=revision), "stale-password")
            self.assertEqual(self.m._db_store(), revoked)
            self.assertEqual(dbtools.read_secret(name), "pw-test")
            current = self.editor(name)
            self.m.db_gui_delete(self.key, name)
            with self.assertRaisesRegex(dbtools.DbError, "changed or removed"):
                self.m.db_gui_save(self.key, dict(current, expected_revision=current["revision"]))
            self.assertFalse(any(c["name"] == name for c in self.m._db_store()["connections"]))
            self.assertEqual(dbtools.read_secret(name), "")

    def test_add_and_rename_cannot_overwrite_an_existing_connection(self):
        name = self.key + "/test"
        before = self.m._db_store()
        with mock.patch.object(dbtools, "ENGINES", dbtools.ENGINES + ("sqlite",)):
            with self.assertRaisesRegex(dbtools.DbError, "already exists"):
                self.m.db_gui_save(self.key, dict(self.editor(name), create=True), "replacement-password")
            local = self.editor(self.key + "/local")
            with self.assertRaisesRegex(dbtools.DbError, "already exists"):
                self.m.db_gui_save(self.key, dict(local, name=name, old_name=local["name"], expected_revision=local["revision"]))
        self.assertEqual(self.m._db_store(), before)
        self.assertEqual(dbtools.read_secret(name), "pw-test")

    def test_editor_rejects_invalid_explicit_ports_instead_of_defaulting(self):
        for port in ("not-a-port", 0, False, 1.5):
            with self.subTest(port=port), self.assertRaisesRegex(dbtools.DbError, "invalid port"):
                self.m.db_gui_save(self.key, {"name": self.key + "/dev/invalid", "cls": "dev", "host": "localhost", "port": port})

    def test_strict_refuses_prod_writes_and_ignores_old_read_and_unmask_grants(self):
        import security
        session = self.session()
        session.runtime = "hole"
        session.security_sandbox_rev = security.REV
        old = dict(self.m.policy)
        self.addCleanup(setattr, self.m, "policy", old)
        self.m.policy = dict(old, security_strict=True, security_scoped=True)
        self.m._db_ok.add((session.id, self.key + "/prod", "read"))
        self.m._db_ok.add((session.id, self.key + "/prod", "unmask"))
        for _ in range(2):
            result = self.q(session, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer")
            self.assertIn("masked_columns", result)
        self.assertEqual([kind for kind, *_ in self.asked], ["db_read_prod", "db_read_prod"])
        before = self.rows("prod", "SELECT name FROM customer WHERE id=1")
        with self.assertRaisesRegex(dbtools.DbError, "Strict refuses production"):
            self.q(session, "db_execute", connection=self.key + "/prod", sql="UPDATE customer SET name='Changed' WHERE id=1")
        self.assertEqual(self.rows("prod", "SELECT name FROM customer WHERE id=1"), before)

    def test_production_unmask_approval_covers_result_pages_but_not_other_results(self):
        session = self.session()
        old = dict(self.m.policy)
        self.addCleanup(setattr, self.m, "policy", old)
        self.m.policy = dict(old, security_scoped=False)
        connection = self.key + "/prod"
        self.m._db_ok.add((session.id, connection, "unmask"))  # a grant from the old version
        earlier = self.q(session, "db_query", connection=connection, sql="SELECT email FROM customer ORDER BY id", max_rows=1)
        result = self.q(session, "db_query", connection=self.key + "/prod",
                        sql="SELECT email FROM customer WHERE name != 'REDACTION_SAMPLE' AND id < 12345 ORDER BY id",
                        unmask=True, max_rows=1)
        self.assertEqual(result["rows"], [["ann@example.com"]])
        unmask_card = next(summary for kind, summary, *_ in self.asked if kind == "db_unmask")
        self.assertIn("this query result and its later pages", unmask_card)
        self.assertIn("Unmasked production data goes to the model provider.", unmask_card)
        self.assertIn("SELECT email FROM customer WHERE name != ? AND id < ? ORDER BY id", unmask_card)
        self.assertNotIn("REDACTION_SAMPLE", unmask_card)
        self.assertNotIn("12345", unmask_card)
        page = self.q(session, "db_fetch", result_id=result["result_id"], offset=1)
        self.assertEqual(page["rows"], [["bob@example.com"]])
        self.assertEqual(self.q(session, "db_cell", result_id=result["result_id"], row=1, column="email")["value"],
                         "bob@example.com")
        previous_page = self.q(session, "db_fetch", result_id=earlier["result_id"], offset=1)
        self.assertEqual(previous_page["rows"], [[dbtools.MASK]])
        with self.assertRaisesRegex(ValueError, "column email is masked"):
            self.q(session, "db_cell", result_id=earlier["result_id"], row=1, column="email")
        masked = self.q(session, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer")
        self.assertEqual(masked["rows"][0], [dbtools.MASK])
        self.q(session, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer", unmask=True)
        self.assertEqual(sum(kind == "db_unmask" for kind, *_ in self.asked), 2)

    def test_unmask_card_hides_queries_with_literal_syntax_it_cannot_redact(self):
        examples = (
            ("mysql", "SELECT email FROM customer WHERE id = 0xDEADBEEF"),
            ("postgres", "SELECT email FROM customer WHERE id = 12_345"),
            ("oracle", "SELECT email FROM customer WHERE name = q'[sample text]'"),
            ("mysql", r"SELECT email FROM customer WHERE name = 'sample\\value'"),
            ("postgres", "SELECT email FROM customer WHERE name = 'unterminated"),
        )
        for engine, sql in examples:
            with self.subTest(engine=engine, sql=sql):
                self.assertEqual(dbtools._unmask_card_sql(sql, engine), "")

    def test_new_profile_read_grant_is_bound_to_connection_identity(self):
        session = self.session()
        old = dict(self.m.policy)
        self.addCleanup(setattr, self.m, "policy", old)
        self.m.policy = dict(old, security_scoped=True)
        connection = {"name": "same-label", "project": "one", "cls": "prod", "host": "a"}
        self.assertNotEqual(self.m._db_grant_key(session, connection, "read"),
                            self.m._db_grant_key(session, dict(connection, host="b"), "read"))
        self.assertNotEqual(self.m._db_grant_key(session, connection, "read"),
                            self.m._db_grant_key(session, dict(connection, cls="test"), "read"))

    # ---------------------------------------------------------------- registry
    def test_connections_dev_stack_and_no_secrets(self):
        s = self.session()
        dev = {"instance": "shop_db", "engine": "mysql", "host": "127.0.0.1", "port": 13399, "user": "shop",
               "database": "shop_db", "password": "dev-pw-1"}
        real = dbtools.extensions.collect
        with mock.patch.object(dbtools.extensions, "collect",   # an extension's dev stack
                               side_effect=lambda attr, *a: [dev] if attr == "db_dev" else real(attr, *a)):
            r = self.q(s, "db_connections")
        names = {c["name"]: c for c in r["connections"]}
        self.assertIn(self.key + "/dev/shop_db", names)            # from the extension's dev stack
        dev = names[self.key + "/dev/shop_db"]
        self.assertEqual((dev["class"], dev["user"], dev["database"], dev["host"]), ("dev", "shop", "shop_db", "127.0.0.1:13399"))
        self.assertTrue(names[self.key + "/prod"]["masked"])
        self.assertFalse(names[self.key + "/test"]["masked"])
        self.assertNotIn("team-x/dbo/test", names)                    # another project's: not listed (invariant 6)
        text = json.dumps(r)
        for secret in ("pw-test", "pw-prod", "dev-pw-1", "prod-db"):
            self.assertNotIn(secret, text)

    def test_secret_file_mode(self):
        st = os.stat(dbtools.secret_path(self.key + "/prod"))
        self.assertEqual(st.st_mode & 0o777, 0o600)
        self.assertLessEqual(len(os.path.basename(dbtools.secret_path("A/B.c/" + "x" * 200))), 41)

    # ---------------------------------------------------------------- reads
    def test_dev_read_no_card(self):
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/local", sql="SELECT id, name FROM customer ORDER BY id")
        self.assertEqual(r["rows"], [[1, "Ann"], [2, "Bob"]])
        self.assertEqual(r["note"], dbtools.HEADER)
        self.assertEqual(self.asked, [])

    def test_read_path_refuses_writes(self):
        s = self.session()
        for sql in ("UPDATE customer SET name='x'", "DELETE FROM customer", "PRAGMA query_only=OFF",
                    "WITH c AS (SELECT 1) DELETE FROM customer", "SELECT 1; DELETE FROM customer"):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                self.q(s, "db_query", connection=self.key + "/local", sql=sql)
        self.assertEqual(self.rows("dev", "SELECT COUNT(*) FROM customer")[0][0], 2)

    def test_read_only_connection_server_side(self):
        """Even past the text check (GUI console allows SET), the read connection cannot write."""
        with self.assertRaises(ValueError):
            self.m.db_gui_query(self.key, self.key + "/local", "SELECT 1 FROM customer WHERE (DELETE FROM customer)")
        self.assertEqual(self.rows("dev", "SELECT COUNT(*) FROM customer")[0][0], 2)

    def test_test_read_card_once_per_session(self):
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 1")
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 2")
        self.assertEqual([a[0] for a in self.asked], ["db_read_test"])
        s2 = self.session()
        self.q(s2, "db_query", connection=self.key + "/test", sql="SELECT 1")
        self.assertEqual(len(self.asked), 2)

    def test_prod_read_declined(self):
        s = self.session()
        self.answer = False
        with self.assertRaises(ValueError):
            self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT 1")
        self.assertEqual(self.asked[0][0], "db_read_prod")

    def test_each_prod_read_and_metadata_call_asks_with_legacy_configuration(self):
        common.write_json(dbtools.CONFIG_FILE, {"prod_read": "session"})
        s = self.session()
        conn = self.key + "/prod"
        self.assertIn("customer", [obj["name"] for obj in self.q(s, "db_objects", connection=conn)["objects"]])
        self.answer = False
        for tool, args in (
            ("db_query", {"sql": "SELECT 1"}),
            ("db_query", {"sql": "SELECT 2"}),
            ("db_preview", {"table": "customer"}),
            ("db_explain", {"sql": "SELECT id FROM customer"}),
            ("db_schemas", {}),
            ("db_objects", {}),
            ("db_describe", {"name": "customer"}),
        ):
            with self.subTest(tool=tool), self.assertRaisesRegex(ValueError, "declined reading"):
                self.q(s, tool, connection=conn, **args)
        self.assertEqual([a[0] for a in self.asked], ["db_read_prod"] * 8)

    def test_production_metadata_approval_identifies_each_requested_target(self):
        s = self.session()
        conn = self.key + "/prod"
        self.answer = False
        requests = (
            ("db_schemas", {}, ("schemas", conn)),
            ("db_objects", {"schema": "main", "kind": "view"}, ("Schema: main", "List views")),
            ("db_describe", {"schema": "main", "name": "customer"}, ("main", "customer")),
            ("db_describe", {"schema": "main", "name": "mem_cache"}, ("main", "mem_cache")),
        )
        with mock.patch.object(self.m, "_db_meta_tool") as read:
            for tool, args, expected in requests:
                with self.subTest(tool=tool, args=args), self.assertRaisesRegex(ValueError, "declined reading"):
                    self.q(s, tool, connection=conn, **args)
                kind, summary, always = self.asked[-1]
                self.assertEqual(kind, "db_read_prod")
                self.assertFalse(always)
                for value in expected:
                    self.assertIn(value, summary)
            read.assert_not_called()
        self.assertEqual(len(self.asked), len(requests))

    def test_parser_boundary_asks_every_read(self):
        """SQL Server has no read-only transaction: on test every agent read asks (5.3)."""
        dbtools.BOUNDARY["sqlite"] = "parser"
        self.addCleanup(dbtools.BOUNDARY.__setitem__, "sqlite", "transaction")
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 1")
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 1")
        self.assertEqual([a[0] for a in self.asked], ["db_read_test", "db_read_test"])
        self.q(s, "db_query", connection=self.key + "/local", sql="SELECT 1")   # dev: never
        self.assertEqual(len(self.asked), 2)

    def test_enabling_security_masking_invalidates_raw_agent_cache_but_keeps_gui(self):
        from unittest import mock
        import guard
        s = self.session()
        with mock.patch.object(self.m, "policy", dict(self.m.policy, db_masking=False)):
            raw = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer ORDER BY id")
            gui = self.m.db_gui_query(self.key, self.key + "/prod", "SELECT email FROM customer ORDER BY id")
            self.assertEqual(raw["rows"][0], ["ann@example.com"])
            with mock.patch.object(guard, "load_policy", return_value=dict(self.m.policy, db_masking=True)):
                self.m.reload_policy()
            for tool, extra in (("db_fetch", {}), ("db_cell", {"row": 0, "column": "email"})):
                with self.assertRaisesRegex(ValueError, "expired"):
                    self.q(s, tool, result_id=raw["result_id"], **extra)
            self.assertEqual(self.m._db_view(gui["result_id"], 0, 10, "gui")["rows"][0], ["ann@example.com"])
            masked = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer ORDER BY id")
            self.assertEqual(masked["rows"][0], [dbtools.MASK])

    def test_database_mask_settings_invalidate_existing_agent_pages(self):
        from unittest import mock
        import piperd
        import settings
        s = self.session()
        raw = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT email FROM customer")
        self.assertEqual(raw["rows"][0], ["ann@example.com"])
        with mock.patch.object(piperd, "MANAGER", self.m):
            settings.update("databases", {"mask_test": True}, on_change=piperd._settings_changed)
        with self.assertRaisesRegex(ValueError, "expired"):
            self.q(s, "db_fetch", result_id=raw["result_id"])
        masked = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT email FROM customer")
        self.assertEqual(masked["rows"][0], [dbtools.MASK])

    def test_connection_mask_change_invalidates_existing_agent_pages(self):
        from unittest import mock
        s = self.session()
        data = self.m._db_store()
        conn = next(c for c in data["connections"] if c["name"] == self.key + "/prod")
        conn["mask"] = False
        self.m._db_save(data)
        raw = self.q(s, "db_query", connection=conn["name"], sql="SELECT email FROM customer")
        self.assertEqual(raw["rows"][0], ["ann@example.com"])
        with mock.patch.object(dbtools, "ENGINES", dbtools.ENGINES + ("sqlite",)):
            self.m.db_gui_save(self.key, dict(conn, mask=True))
        with self.assertRaisesRegex(ValueError, "expired"):
            self.q(s, "db_fetch", result_id=raw["result_id"])
        masked = self.q(s, "db_query", connection=conn["name"], sql="SELECT email FROM customer")
        self.assertEqual(masked["rows"][0], [dbtools.MASK])

    def test_enabling_masking_sanitizes_replayed_write_without_repeating_it(self):
        from unittest import mock
        import guard
        s = self.session()
        sql = "UPDATE customer SET email=email || '.x' WHERE id=1"
        # test, not prod: an agent's production write gets no dry run, so no sample to mask
        with mock.patch.object(self.m, "policy", dict(self.m.policy, db_masking=False)):
            first = self.q(s, "db_execute", connection=self.key + "/test", sql=sql)
            self.assertIn("ann@example.com", json.dumps(first))
            with mock.patch.object(guard, "load_policy", return_value=dict(self.m.policy, db_masking=True)):
                self.m.reload_policy()
            replay = self.q(s, "db_execute", connection=self.key + "/test", sql=sql)
            self.assertIn("replay", replay)
            self.assertEqual(first["audit_id"], replay["audit_id"])
            self.assertNotIn("ann@example.com", json.dumps(replay))
            self.assertEqual(self.rows("test", "SELECT email FROM customer WHERE id=1"), [("ann@example.com.x",)])

    def test_masking_on_prod_and_unmask(self):
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT name, email FROM customer ORDER BY id")
        self.assertEqual(r["rows"][0], ["Ann", dbtools.MASK])
        self.assertEqual(r["masked_columns"], ["email"])
        with self.assertRaises(ValueError):
            self.q(s, "db_cell", result_id=r["result_id"], row=0, column="email")
        r = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer", unmask=True)
        self.assertEqual(r["rows"][0], ["ann@example.com"])
        self.assertIn("db_unmask", [a[0] for a in self.asked])
        # the GUI sees raw data
        g = self.m.db_gui_query(self.key, self.key + "/prod", "SELECT email FROM customer ORDER BY id")
        self.assertEqual(g["rows"][0], ["ann@example.com"])

    def test_cut_cells_and_db_cell_and_fetch(self):
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/local", sql="SELECT id, note FROM customer ORDER BY id",
                   max_rows=1)
        self.assertTrue(r["more"])
        r2 = self.q(s, "db_fetch", result_id=r["result_id"], offset=1)
        self.assertTrue(r2["rows"][0][1].endswith(dbtools.CUT))
        self.assertEqual(r2["truncated_cells"], [[1, "note"]])
        full = self.q(s, "db_cell", result_id=r["result_id"], row=1, column="note")
        self.assertEqual(len(full["value"]), 9000)
        # writing a cut value back is refused
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_execute", connection=self.key + "/local",
                   sql="UPDATE customer SET note='%s' WHERE id=2" % r2["rows"][0][1].replace("'", "''"))
        self.assertIn("TRUNCATED", str(e.exception))
        other = self.session()
        with self.assertRaises(ValueError):   # a result belongs to its session
            self.q(other, "db_fetch", result_id=r["result_id"], offset=0)

    def test_large_gui_cells_keep_their_suffix_and_worker_cuts_are_visible(self):
        for length in (262145, 300001, 600003, (1 << 20) + 1):
            with self.subTest(length=length):
                value = "a" * (length - 8) + "the-tail"
                with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as conn:
                    conn.execute("UPDATE customer SET note=? WHERE id=1", (value,))
                    conn.commit()
                result = self.m.db_gui_query(self.key, self.key + "/local", "SELECT note FROM customer WHERE id=1")
                if length <= 1 << 20:
                    self.assertEqual(len(result["rows"][0][0]), length)
                    self.assertTrue(result["rows"][0][0].endswith("the-tail"))
                    self.assertFalse(result.get("truncated_cells"))
                else:
                    self.assertTrue(result["rows"][0][0].endswith(dbtools.CUT))
                    self.assertEqual(result["truncated_cells"], [[0, "note"]])

    def test_mcp_cell_never_claims_a_worker_truncated_value_is_complete(self):
        value = "x" * ((1 << 20) + 1)
        with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as conn:
            conn.execute("UPDATE customer SET note=? WHERE id=1", (value,))
            conn.commit()
        common.write_json(dbtools.CONFIG_FILE, {"max_cell": 1 << 20, "max_bytes": 8 << 20})
        session = self.session()
        result = self.q(session, "db_query", connection=self.key + "/local", sql="SELECT note FROM customer WHERE id=1")
        self.assertEqual(result["truncated_cells"], [[0, "note"]])
        cell = self.q(session, "db_cell", result_id=result["result_id"], row=0, column="note")
        self.assertTrue(cell["cut"])

    def _grid_sql(self, table, columns, pk, types, rows, edits, deleted):
        """Pass worker results through the actual browser JSON and SQL generator."""
        from pathlib import Path
        module = (Path(HERE).parents[1] / "piper/web/dist/dbview.js").as_uri()
        script = """
import {changeStatements} from %s;
import fs from 'node:fs';
const [table, columns, pk, types, rows, edits, deleted] = JSON.parse(fs.readFileSync(0, 'utf8'));
const changes = new Map(edits.map(([row, col, value]) => [row, new Map([[col, value]])]));
console.log(JSON.stringify(changeStatements('sqlite', null, table, columns, pk, rows, changes, new Set(deleted), [], types)));
""" % json.dumps(module)
        return json.loads(subprocess.run(["node", "--input-type=module", "-e", script],
                          input=json.dumps([table, columns, pk, types, rows, edits, deleted]),
                          text=True, capture_output=True, check=True).stdout)

    def test_sqlite_fixture_reports_foreign_keys_in_both_directions(self):
        with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as db:
            db.execute("CREATE TABLE parcel(id INTEGER PRIMARY KEY, ref INTEGER REFERENCES customer(id))")
            db.commit()
        describe = lambda name: self.m.db_gui_meta(self.key, self.key + "/local", "describe", schema="main", name=name)
        fk = describe("parcel")["foreign_keys"]
        self.assertEqual([(r["column"], r["ref_table"], r["ref_column"]) for r in fk], [("ref", "customer", "id")])
        refs = describe("customer")["referenced_by"]
        self.assertEqual([(r["table"], r["column"], r["ref_column"]) for r in refs], [("parcel", "ref", "id")])

    @unittest.skipUnless(shutil.which("node"), "node is needed for the real grid SQL generator")
    def test_grid_bigint_roundtrip_never_touches_a_composite_key_neighbour(self):
        ids = [2**53-1, 2**53, 2**53+1, -2**53, -2**53-1, 2**63-1, -2**63]
        expected = {(tenant, i): 42 for tenant in ("a", "b") for i in ids}
        with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as db:
            db.execute("CREATE TABLE item(tenant TEXT,id BIGINT,amount INTEGER,PRIMARY KEY(tenant,id))")
            db.executemany("INSERT INTO item VALUES(?,?,42)", expected.keys())
            db.commit()
        for delete in (False, True):
            for i in (ids[2], ids[4], ids[5], ids[6], ids[0]):
                with self.subTest(delete=delete, key=i):
                    result = self.m.db_gui_query(self.key, self.key + "/local",
                                                 "SELECT * FROM item WHERE tenant='a' AND id=?", params=[i])
                    rows = self.m.db_gui_fetch(result["result_id"], 0, 1)["rows"]
                    self.assertEqual(rows, result["rows"])
                    sql = self._grid_sql("item", ["tenant", "id", "amount"], ["tenant", "id"],
                                         ["text", "bigint", "integer"], rows,
                                         [] if delete else [[0, 2, 73]], [0] if delete else [])
                    self.assertIn(str(i), list(map(str, sql[0]["params"])))
                    self.assertTrue(self.m.db_gui_execute(self.key, self.key + "/local", sql)["committed"])
                    if delete:
                        del expected["a", i]
                    else:
                        expected["a", i] = 73
                    self.assertEqual({(t, k): v for t, k, v in self.rows("dev", "SELECT * FROM item")}, expected)

    @unittest.skipUnless(shutil.which("node"), "node is needed for the real grid SQL generator")
    def test_grid_delete_conflict_rolls_back_siblings(self):
        for external in ("UPDATE customer SET note='new' WHERE id=2", "DELETE FROM customer WHERE id=2",
                         "DELETE FROM customer WHERE id=2; INSERT INTO customer VALUES(2,'Bob',NULL,'new')"):
            with self.subTest(external=external):
                with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as db:
                    db.executescript("DELETE FROM customer; INSERT INTO customer VALUES"
                                     "(1,'Ann',NULL,'old'),(2,'Bob',NULL,'old');")
                    rows = db.execute("SELECT * FROM customer ORDER BY id").fetchall()
                    db.executescript(external)
                    expected = db.execute("SELECT * FROM customer ORDER BY id").fetchall()
                sql = self._grid_sql("customer", ["id", "name", "email", "note"], ["id"],
                                     ["int", "text", "text", "text"], rows, [], [0, 1])
                with self.assertRaisesRegex(ValueError, "changed.*reload|reload.*changed"):
                    self.m.db_gui_execute(self.key, self.key + "/local", sql)
                self.assertEqual(self.rows("dev", "SELECT * FROM customer ORDER BY id"), expected)

    def test_grid_edit_conflict_rolls_back_every_statement_and_keeps_external_value(self):
        statements = [
            {"sql": "UPDATE customer SET name=? WHERE id=? AND name=?", "params": ["pending-one", 1, "Ann"], "expect_rowcount": 1},
            {"sql": "UPDATE customer SET name=? WHERE id=? AND name=?", "params": ["pending-two", 2, "Bob"], "expect_rowcount": 1},
        ]
        with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as conn:
            conn.execute("UPDATE customer SET name='external' WHERE id=2")
            conn.commit()
        with self.assertRaisesRegex(ValueError, "changed.*reload|reload.*changed"):
            self.m.db_gui_execute(self.key, self.key + "/local", statements)
        self.assertEqual(self.rows("dev", "SELECT name FROM customer ORDER BY id"), [("Ann",), ("external",)])

    def test_grid_edit_only_guards_the_edited_columns(self):
        with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as conn:
            conn.execute("UPDATE customer SET note='external note' WHERE id=1")
            conn.commit()
        result = self.m.db_gui_execute(self.key, self.key + "/local", [{
            "sql": "UPDATE customer SET name=? WHERE id=? AND name=?", "params": ["pending", 1, "Ann"], "expect_rowcount": 1,
        }])
        self.assertTrue(result["committed"])
        self.assertEqual(self.rows("dev", "SELECT name,note FROM customer WHERE id=1"), [("pending", "external note")])

    @unittest.skipUnless(shutil.which("node"), "node is needed for the real grid SQL generator")
    def test_generated_text_guard_rolls_back_batch_under_case_insensitive_collation(self):
        from pathlib import Path
        module = (Path(HERE).parents[1] / "piper/web/dist/dbview.js").as_uri()
        script = "import {changeStatements} from %s; console.log(JSON.stringify(changeStatements('sqlite',null,'customer_ci'," \
                 "['id','name'],['id'],[[1,'Ann'],[2,'Bob']],new Map([[0,new Map([[1,'local one']])],[1,new Map([[1,'local two']])]])," \
                 "new Set(),[],['integer','text'])));" % json.dumps(module)
        result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, check=True)
        statements = json.loads(result.stdout)
        with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as conn:
            conn.executescript("CREATE TABLE customer_ci(id INTEGER PRIMARY KEY,name TEXT COLLATE NOCASE);"
                               "INSERT INTO customer_ci VALUES(1,'Ann'),(2,'BOB');")
        with self.assertRaisesRegex(ValueError, "changed.*reload|reload.*changed"):
            self.m.db_gui_execute(self.key, self.key + "/local", statements)
        self.assertEqual(self.rows("dev", "SELECT name FROM customer_ci ORDER BY id"), [("Ann",), ("BOB",)])

    def test_grid_rowcount_expectation_rejects_invalid_values_and_non_updates(self):
        for expected in (True, 0, 2, 1.0, "1"):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, "exactly one row"):
                self.m._db_statements({"statements": [{"sql": "UPDATE customer SET name='new' WHERE id=1",
                                                       "expect_rowcount": expected}]}, "sqlite")
        with self.assertRaisesRegex(ValueError, "only valid for UPDATE"):
            self.m._db_statements({"statements": [{"sql": "CREATE TABLE ignored(id int)", "expect_rowcount": 1}]}, "sqlite")

    def test_max_bytes(self):
        common.write_json(dbtools.CONFIG_FILE, {"max_bytes": 4096, "max_cell": 64})
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/local",
                   sql="WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<500) SELECT i, 'abcdefghij' FROM n",
                   max_rows=500)
        self.assertLess(len(json.dumps(r["rows"])), 4096 + 200)
        self.assertTrue(r["more"])

    # ---------------------------------------------------------------- writes
    def test_dev_write_preview_card_commit(self):
        s = self.session()
        r = self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET name='Z' WHERE id > 0",
                   reason="rename")
        self.assertEqual(r["rowcount"], [2])
        self.assertEqual(r["preview_rowcount"], [2])
        self.assertTrue(r["committed"])
        self.assertTrue(r["audit_id"])
        kind, summary, always = self.asked[0]
        self.assertEqual(kind, "db_write_dev")
        self.assertIn("⚠ affects 2 rows", summary)
        self.assertIn("UPDATE customer SET name='Z' WHERE id > 0;", summary)
        self.assertIn("Why: rename", summary)
        self.assertEqual(always, "Allow writes for this session")
        self.assertEqual(self.rows("dev", "SELECT DISTINCT name FROM customer"), [("Z",)])
        card = self.cards[0]
        self.assertEqual(card["preview"], "Preview (rolled back): affects 2 rows · InnoDB"[:len("Preview (rolled back): affects 2 rows")]
                         + ("" if not card["preview"].endswith("InnoDB") else " · InnoDB"))
        self.assertEqual(card["sample"]["columns"][:2], ["id", "name"])
        self.assertEqual(card["sample"]["rows"][0][1], {"v": "Ann", "to": "Z"})   # before -> after, rolled back
        self.assertEqual(card["reason"], "rename")

    def _approve_after_external_sql(self, mutation, statement):
        s = self.session()
        ask = self.m.ask

        def change(*args, **kw):
            allowed = ask(*args, **kw)
            c = sqlite3.connect(self.dbs["test"])
            try:
                c.execute(mutation)
                c.commit()
            finally:
                c.close()
            return allowed

        self.m.ask = change
        with self.assertRaisesRegex(ValueError, "approved preview|changed since"):
            self.q(s, "db_execute", connection=self.key + "/test", sql=statement)
        self.assertTrue(self.cards[0]["preview_ok"])

    def test_approval_rechecks_record_identity_when_count_does_not_change(self):
        self._approve_after_external_sql("UPDATE customer SET name=CASE id WHEN 1 THEN 'Bob' ELSE 'Ann' END",
                                         "UPDATE customer SET note='sent' WHERE name='Ann'")
        self.assertEqual(self.rows("test", "SELECT id FROM customer WHERE name='Ann'"), [(2,)])
        self.assertFalse(self.rows("test", "SELECT id FROM customer WHERE note='sent'"))

    def test_approval_rechecks_values_beyond_truncated_sample(self):
        self._approve_after_external_sql("UPDATE customer SET note=note || 'edited' WHERE id=2",
                                         "DELETE FROM customer WHERE id=2")
        self.assertEqual(self.rows("test", "SELECT substr(note,-6) FROM customer WHERE id=2"), [("edited",)])

    def test_approval_rechecks_all_rows_after_sample_limit(self):
        c = sqlite3.connect(self.dbs["test"])
        try:
            c.executemany("INSERT INTO customer(id,name) VALUES(?,'pending')", [(i,) for i in range(3, 32)])
            c.commit()
        finally:
            c.close()
        self._approve_after_external_sql("UPDATE customer SET name='edited' WHERE id=30",
                                         "UPDATE customer SET name='sent' WHERE id>0")
        self.assertEqual(self.rows("test", "SELECT id FROM customer WHERE name='edited'"), [(30,)])
        self.assertFalse(self.rows("test", "SELECT id FROM customer WHERE name='sent'"))

    def test_evidence_sqlite_dry_run_is_rolled_back_before_asking(self):
        s = self.session()
        conn = self.m._db_find(self.m._db_defs(self.key, self.root), self.key + "/test")
        self.m._db_worker(conn, "mcp", s, slot="evidence")
        payloads = []
        def ask(kind, session, summary, payload, **kw):
            payloads.append(payload)
            self.assertEqual(self.rows("test", "SELECT name FROM customer WHERE id=1"), [("Ann",)])
            kw["result"].update(answered=True, always=False)
            return False
        self.m.ask = ask
        with self.assertRaisesRegex(ValueError, "declined"):
            self.q(s, "db_execute", connection=self.key + "/test", sql="UPDATE customer SET name='Changed' WHERE id=1")
        job = payloads[0]["_evidence_job"]
        self.assertTrue(job.done.wait(3))
        facts = job.value
        self.assertIn("1 of 2 rows change", json.dumps(facts))
        self.assertEqual(facts["preview"]["rows"][0][1], {"v": "Ann", "to": "Changed"})
        self.assertEqual(self.rows("test", "SELECT name FROM customer WHERE id=1"), [("Ann",)])

    def test_delayed_sample_never_creates_a_late_grant_for_another_row(self):
        s = self.session()
        del self.m.ask
        sql = "UPDATE customer SET name='Changed' WHERE id=1"
        release = threading.Event()
        original = self.m._db_card_data
        def delayed(*args, **kwargs):
            if args[2]:
                release.wait(5)
            return original(*args, **kwargs)
        def wait_for_preview(item, timeout):
            self.assertEqual(item["payload"]["evidence"]["state"], "checking")
            release.set()
            deadline = time.monotonic() + 4
            while item["payload"]["evidence"]["state"] == "checking" and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertIn("preview", item["payload"]["evidence"])
        with mock.patch.object(self.m, "_db_card_data", delayed), mock.patch.object(dbtools.evidence, "SECONDS", .25), \
                mock.patch.object(self.m, "_wait_decision", wait_for_preview), \
                mock.patch.dict(self.m.policy, ask=["db_write_test"]):
            with self.assertRaisesRegex(ValueError, "nobody answered"):
                self.q(s, "db_execute", connection=self.key + "/test", sql=sql)
        self.assertEqual(self.rows("test", "SELECT name FROM customer WHERE id=1"), [("Ann",)])
        self.assertFalse([p for p in self.m.pending_list() if p["session"] == s.id])

    def test_a_write_card_nobody_answered_can_be_allowed_late_for_the_repeated_call(self):
        """Log audit 2026-11-11: "nobody answered the approval card within 13 minutes" - the card was gone when
        the user came back. Through the real card: it stays, Allow covers the repeated identical call once."""
        s = self.session()
        del self.m.ask                                         # the Manager's own cards, not this suite's fake
        sql = "UPDATE customer SET name='Changed' WHERE id=1"
        name = lambda: self.rows("test", "SELECT name FROM customer WHERE id=1")   # noqa: E731
        late = lambda: [p for p in self.m.pending_list() if p.get("late")]         # noqa: E731
        with mock.patch.object(dbtools, "CARD_S", 0), \
                mock.patch.object(self.m, "policy", dict(self.m.policy, ask=["db_write_test"])):
            with self.assertRaisesRegex(ValueError, "nobody answered.*repeat this exact call"):
                self.q(s, "db_execute", connection=self.key + "/test", sql=sql)
            self.assertEqual(name(), [("Ann",)])
            card, = late()
            self.assertEqual((card["kind"], card["session"]), ("db_write_test", s.id))
            self.assertIn(sql, card["summary"])
            self.m.decide(card["id"], True)
            self.assertEqual(name(), [("Ann",)])               # allowing the card runs nothing by itself
            with self.assertRaisesRegex(ValueError, "nobody answered"):   # another statement: its own card
                self.q(s, "db_execute", connection=self.key + "/test", sql="UPDATE customer SET name='Other' WHERE id=1")
            self.assertEqual(name(), [("Ann",)])
            self.q(s, "db_execute", connection=self.key + "/test", sql=sql)
            self.assertEqual(name(), [("Changed",)])
            self.assertEqual([p["summary"].count(sql) for p in late()], [0])   # only the other statement's card is left
            self.m.decide(late()[0]["id"], False)
        # Production reads expire with the call. A production write retains its existing late behavior.
        read = "SELECT name FROM customer ORDER BY id"
        with mock.patch.object(dbtools, "CARD_S", 0), \
                mock.patch.object(self.m, "policy", dict(self.m.policy, ask=["db_read_prod", "db_write_prod"])):
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "nobody answered.*nothing ran"):
                    self.q(s, "db_query", connection=self.key + "/prod", sql=read)
                self.assertEqual(late(), [])
            statement = "UPDATE customer SET name='P' WHERE id=2"
            with self.assertRaisesRegex(ValueError, "nobody answered.*repeat this exact call"):
                self.q(s, "db_execute", connection=self.key + "/prod", sql=statement)
            card, = late()
            self.assertIn(statement, card["summary"])
            self.m.decide(card["id"], True)
            self.q(s, "db_execute", connection=self.key + "/prod", sql=statement)
            self.assertEqual(late(), [])
            self.assertEqual(self.rows("prod", "SELECT name FROM customer WHERE id=2"), [("P",)])

    def test_disabled_evidence_dry_run_never_executes_a_preview(self):
        with mock.patch.object(self.m, "policy", dict(self.m.policy, db_dry_run=False)):
            # Reject before any worker exists. No execute request may be sent.
            why = self.m._db_card_no_dry_run({"cls": "test", "engine": "sqlite"},
                                             [{"sql": "UPDATE customer SET name='X' WHERE id=1", "kind": "dml"}])
            self.assertIn("off", why[0])

    def test_gui_write_keeps_its_drift_preview_except_on_prod(self):
        # The human's write gets no card, but off production its rolled-back preview still sets the
        # drift expectation (rowcount must match at commit); production never runs a dry run.
        for name, want in (("/test", True), ("/prod", False)):
            conn = self.m._db_find(self.m._db_defs(self.key, self.root), self.key + name)
            stmts = self.m._db_statements({"statements": ["UPDATE customer SET name='Q' WHERE id=1"]}, "sqlite")
            # the agent-card switch (Security > Databases) does not reach the human's own write
            with mock.patch.object(self.m, "policy", dict(self.m.policy, db_dry_run=False)):
                res = self.m._db_write(conn, stmts, None, 10, "gui", "gui", want_preview=True, approve=lambda *a: "gui")
            self.assertEqual(res["preview"] is not None, want, name)
            self.assertEqual(res["results"][0]["rowcount"], 1)

    def test_gui_preview_on_prod_still_dry_runs(self):
        # The agent card never dry-runs production, but the human's own GUI preview (inline edit on a
        # prod connection) rolls back and reports the rowcount as before; the switch does not gate it.
        with mock.patch.object(self.m, "policy", dict(self.m.policy, db_dry_run=False)):
            p = self.m.db_gui_execute(self.key, self.key + "/prod", ["DELETE FROM customer WHERE id=2"], preview_only=True)
        self.assertEqual(p["why_not"], [])
        self.assertEqual(p["preview"]["results"][0]["rowcount"], 1)
        self.assertEqual(self.rows("prod", "SELECT COUNT(*) FROM customer")[0][0], 2)

    def test_preview_after_rows_follow_before_primary_key_order_and_rollback(self):
        s = self.session()
        conn = self.m._db_find(self.m._db_defs(self.key, self.root), self.key + "/test")
        w = self.m._db_worker(conn, "mcp", s, slot="evidence")
        sample = {"select": "SELECT id, name FROM customer ORDER BY id DESC", "table": "customer",
                  "pk_names": ["id"], "pk": ["id"], "update": True}
        result = w.call("execute", 5, owner=s.id, statements=[{"sql": "UPDATE customer SET name='Changed' WHERE id>0"}],
                        preview=True, sample=sample, timeout_s=2)
        before, after = result["sample"]["before"], result["sample"]["after"]
        self.assertEqual(before["table_total"], 2)
        self.assertEqual([r[0] for r in before["rows"]], [2, 1])
        self.assertEqual([r[0] for r in after["rows"]], [2, 1])
        self.assertEqual(self.rows("test", "SELECT name FROM customer ORDER BY id"), [("Ann",), ("Bob",)])

    def test_sample_marks_partial_cells_in_original_key_order(self):
        s = self.session()
        conn = self.m._db_find(self.m._db_defs(self.key, self.root), self.key + "/test")
        w = self.m._db_worker(conn, "mcp", s, slot="evidence")
        sample = {"select": "SELECT id, CASE WHEN id=2 THEN printf('%0400d', id) ELSE name END AS name "
                            "FROM customer ORDER BY id DESC", "table": "customer",
                  "pk_names": ["id"], "pk": ["id"], "update": True}
        result = w.call("execute", 5, owner=s.id, statements=[{"sql": "UPDATE customer SET name=printf('%0400d', id) WHERE id=1"}],
                        preview=True, sample=sample, timeout_s=2)
        self.assertEqual(result["sample"]["before"].get("truncated_cells"), [[0, "name"]])
        # customer.id=2 also has a long note in the shared fixture.
        self.assertEqual(result["sample"]["after"].get("truncated_cells"), [[0, "note"], [1, "name"]])

    def test_production_write_never_previews_or_sends_sample_values(self):
        s = self.session()
        r = self.q(s, "db_execute", connection=self.key + "/prod",
                   sql="UPDATE customer SET email='new@example.com' WHERE id = 1", reason="fix")
        card = self.cards[-1]
        self.assertFalse(card["preview_ok"])
        self.assertNotIn("sample", card)
        self.assertNotIn("preview_rows", r)
        self.assertNotIn("preview_rowcount", r)
        self.assertNotIn("example.com", json.dumps(r))

    LOOP = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n"   # never ends

    def test_the_gui_has_its_own_query_timeout(self):
        """L7 (2026-10-07): the Database view's timeout is gui_timeout_s, not the agents' max_timeout_s."""
        self.assertEqual(dbtools.DEFAULTS["gui_timeout_s"], 300)
        common.write_json(dbtools.CONFIG_FILE, {"gui_timeout_s": 1, "max_timeout_s": 120})
        t0 = time.time()
        with self.assertRaisesRegex(dbtools.DbError, "cancelled"):
            self.m.db_gui_query(self.key, self.key + "/local", self.LOOP)
        self.assertLess(time.time() - t0, 20)

    def test_the_human_cancels_a_sessions_running_query(self):
        """L7 (2026-10-07): db_gui_running lists a session's statement; db_gui_cancel(owner=<session>) stops it."""
        s = self.session()
        conn = self.key + "/local"
        out = {}

        def run():
            try:
                out["r"] = self.q(s, "db_query", connection=conn, sql=self.LOOP, timeout_s=60)
            except Exception as e:  # noqa: BLE001
                out["e"] = e
        th = threading.Thread(target=run)
        th.start()
        self.addCleanup(th.join, 5)
        deadline = time.time() + 15
        rows = []
        while time.time() < deadline and not rows:
            rows = [r for r in self.m.db_gui_running(self.key, conn)["running"] if r["owner"] == s.id]
            time.sleep(0.05)
        self.assertEqual((rows[0]["op"], rows[0]["cancellable"], rows[0]["title"]), ("query", True, s.title))
        self.assertEqual(self.m.db_gui_cancel(self.key, conn)["cancelled"], 0)    # the GUI's own only
        self.assertEqual(self.m.db_gui_cancel(self.key, conn, owner=s.id)["cancelled"], 1)
        th.join(15)
        self.assertIn("cancelled", str(out.get("e")))
        self.assertEqual(self.m.db_gui_running(self.key, conn)["running"], [])
        with self.assertRaises(KeyError):
            self.m.db_gui_cancel(self.key, conn, owner="nosuchsession")

    def test_console_cancel_does_not_cancel_another_sessions_gui_transaction(self):
        conn = self.key + "/local"
        sessions = [self.session(), self.session()]
        out = {}
        def run(i):
            try:
                self.m.db_gui_tx(self.key, conn, "exec", [self.LOOP], session=sessions[i].id, tx="tx%d" % i, request_tag="console%d" % i)
            except Exception as e:  # noqa: BLE001 - asserted after joining the worker
                out[i] = e
        threads = [threading.Thread(target=run, args=(i,)) for i in (0, 1)]
        for th in threads:
            th.start()
            self.addCleanup(th.join, 10)
        deadline = time.time() + 15
        while time.time() < deadline and len(self.m.db_gui_running(self.key, conn)["running"]) < 2:
            time.sleep(.05)
        self.assertEqual(len(self.m.db_gui_running(self.key, conn)["running"]), 2)
        result = self.m.db_gui_cancel(self.key, conn, session=sessions[0].id, request_tag="console0")
        try:
            self.assertEqual(result["cancelled"], 1, "Cancel must target only the invoking console")
            threads[0].join(10)
            self.assertRegex(str(out.get(0)), "cancelled|interrupted")
            self.assertTrue(threads[1].is_alive(), "another session's query was cancelled")
        finally:
            self.m.db_gui_cancel(self.key, conn)
            for th in threads:
                th.join(10)
            for i in (0, 1):
                self.m.db_gui_tx(self.key, conn, "rollback", session=sessions[i].id, tx="tx%d" % i)

    def test_readonly_console_cancel_is_scoped_without_changing_gui_result_ownership(self):
        conn = self.key + "/local"
        out = {}
        def run():
            try:
                out["result"] = self.m.db_gui_query(self.key, conn, self.LOOP, request_tag="readonly-b")
            except Exception as e:  # noqa: BLE001 - asserted below
                out["error"] = e
        th = threading.Thread(target=run)
        th.start()
        self.addCleanup(th.join, 10)
        deadline = time.time() + 15
        while time.time() < deadline and not self.m.db_gui_running(self.key, conn)["running"]:
            time.sleep(.05)
        try:
            self.assertEqual(self.m.db_gui_cancel(self.key, conn, request_tag="readonly-a")["cancelled"], 0)
            self.assertTrue(th.is_alive())
            self.assertEqual(self.m.db_gui_cancel(self.key, conn, request_tag="readonly-b")["cancelled"], 1)
            th.join(10)
            self.assertIn("cancelled", str(out.get("error")))
        finally:
            self.m.db_gui_cancel(self.key, conn)
            th.join(10)
        result = self.m.db_gui_query(self.key, conn, "SELECT name FROM customer", request_tag="readonly-b")
        self.assertEqual(len(self.m.db_gui_fetch(result["result_id"], 0, 1)["rows"]), 1)

    def test_matching_console_tag_in_another_session_cannot_cancel_my_read(self):
        conn = self.key + "/local"
        first, second = self.session(), self.session()
        out = {}

        def read():
            try:
                self.m.db_gui_query(self.key, conn, self.LOOP, session=first.id, request_tag="tab")
            except Exception as e:
                out["error"] = e

        th = threading.Thread(target=read)
        th.start()
        try:
            deadline = time.time() + 15
            while time.time() < deadline and not self.m.db_gui_running(self.key, conn)["running"]:
                time.sleep(.05)
            self.assertTrue(self.m.db_gui_running(self.key, conn)["running"], out)
            wrong = self.m.db_gui_cancel(self.key, conn, session=second.id, request_tag="tab")
            self.assertEqual(wrong["cancelled"], 0)
            self.assertTrue(th.is_alive())
            right = self.m.db_gui_cancel(self.key, conn, session=first.id, request_tag="tab")
            self.assertEqual(right["cancelled"], 1)
            th.join(10)
            self.assertIn("cancelled", str(out.get("error")))
        finally:
            self.m.db_gui_cancel(self.key, conn)
            th.join(10)

    def test_cancel_during_endpoint_preparation_never_dispatches_sql(self):
        """A09-14: Cancel reaches a request before a worker exists, including RW CSV."""
        for mode in ("query", "tx"):
            with self.subTest(mode=mode):
                entered, release = threading.Event(), threading.Event()
                original = self.m._db_endpoint
                out = {}
                def endpoint(*args, **kwargs):
                    entered.set()
                    self.assertTrue(release.wait(10))
                    return original(*args, **kwargs)
                def run():
                    try:
                        if mode == "query":
                            out["result"] = self.m.db_gui_query(self.key, self.key + "/local", "SELECT 68101", request_tag="connecting")
                        else:
                            out["result"] = self.m.db_gui_tx(self.key, self.key + "/local", "exec", ["INSERT INTO customer(id,name) VALUES(55000,'cancel')"], tx="csv-prep", request_tag="connecting")
                    except Exception as error:
                        out["error"] = error
                with mock.patch.object(self.m, "_db_endpoint", side_effect=endpoint):
                    thread = threading.Thread(target=run); thread.start()
                    try:
                        self.assertTrue(entered.wait(10))
                        # Cancel itself must not wait for endpoint preparation's DB lock.
                        cancelled = {}
                        cancel = threading.Thread(target=lambda: cancelled.update(self.m.db_gui_cancel(self.key, self.key + "/local", request_tag="connecting")))
                        cancel.start(); cancel.join(1)
                        self.assertFalse(cancel.is_alive(), "Cancel blocked behind connection preparation")
                        self.assertEqual(cancelled.get("cancelled"), 1)
                    finally:
                        release.set(); thread.join(10)
                        if "cancel" in locals(): cancel.join(10)
                self.assertIn("cancelled", str(out.get("error")), out)
                self.assertNotIn("result", out)
                self.assertEqual(self.rows("dev", "SELECT count(*) FROM customer WHERE id=55000"), [(0,)])
                self.m.db_gui_tx(self.key, self.key + "/local", "rollback", tx="csv-prep")
                # A later deliberate request with the same console tag is independent.
                self.assertEqual(self.m.db_gui_query(self.key, self.key + "/local", "SELECT 68102", request_tag="connecting")["rows"], [[68102]])

    def test_declined_write_changes_nothing(self):
        s = self.session()
        self.answer = False
        with self.assertRaises(ValueError):
            self.q(s, "db_execute", connection=self.key + "/local", sql="DELETE FROM customer WHERE id=1")
        self.assertEqual(self.rows("dev", "SELECT COUNT(*) FROM customer")[0][0], 2)

    def test_allow_writes_for_session_dev_only(self):
        s = self.session()
        self.answer, self.always = False, True
        self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET name='1' WHERE id=1")
        self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET name='2' WHERE id=1")
        self.assertEqual(len(self.asked), 1)
        self.answer, self.always = True, False
        self.q(s, "db_execute", connection=self.key + "/test", sql="UPDATE customer SET name='1' WHERE id=1")
        self.q(s, "db_execute", connection=self.key + "/test", sql="UPDATE customer SET name='2' WHERE id=1")
        test_cards = [a for a in self.asked if a[0] == "db_write_test"]
        self.assertEqual(len(test_cards), 2)
        self.assertEqual(test_cards[0][2], "")   # no "for this session" button on test

    def test_idempotent_replay(self):
        s = self.session()
        a = self.q(s, "db_execute", connection=self.key + "/local", sql="INSERT INTO customer (name) VALUES ('C')")
        b = self.q(s, "db_execute", connection=self.key + "/local", sql="INSERT INTO customer (name) VALUES ('C')")
        self.assertIn("replay", b)
        self.assertEqual(b["audit_id"], a["audit_id"])
        self.assertEqual(self.rows("dev", "SELECT COUNT(*) FROM customer WHERE name='C'")[0][0], 1)
        self.assertEqual(len(self.asked), 1)

    def test_statements_one_transaction(self):
        s = self.session()
        with self.assertRaises(ValueError):
            self.q(s, "db_execute", connection=self.key + "/local",
                   statements=["UPDATE customer SET name='Q' WHERE id=1", "UPDATE nosuch SET a=1 WHERE id=1"])
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1")[0][0], "Ann")
        r = self.q(s, "db_execute", connection=self.key + "/local",
                   statements=[{"sql": "UPDATE customer SET name=? WHERE id=?", "params": ["Q", 1]},
                               "UPDATE customer SET name='R' WHERE id=2"])
        self.assertEqual(r["rowcount"], [1, 1])
        # the failed run had its card too (an unknown table: no preview, the error comes from the run)
        self.assertEqual(len([a for a in self.asked if a[0] == "db_write_dev"]), 2)

    def test_script(self):
        s = self.session()
        r = self.q(s, "db_script", connection=self.key + "/local", path="sql/fix.sql")
        self.assertEqual(r["rowcount"], [1, 1])
        self.assertEqual(self.rows("dev", "SELECT name FROM customer ORDER BY id"), [("A",), ("B",)])
        with self.assertRaises(ValueError):
            self.q(s, "db_script", connection=self.key + "/local", path="../dbo/x.sql")

    def test_engine_gate_no_preview_on_memory(self):
        s = self.session()
        self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE mem_cache SET v='2' WHERE k='a'")
        summary = self.asked[0][1]
        self.assertIn("⚠ no preview: table mem_cache is MEMORY", summary)
        self.assertNotIn("affects", summary)

    def test_ddl_no_preview(self):
        s = self.session()
        self.answer = False
        with self.assertRaises(ValueError):
            self.q(s, "db_execute", connection=self.key + "/local", sql="CREATE TABLE t2 (a INT)")
        self.assertIn("No dry run for schema changes.", self.asked[0][1])
        self.assertEqual(self.rows("dev", "SELECT COUNT(*) FROM sqlite_master WHERE name='t2'")[0][0], 0)

    def test_prod_requires_where(self):
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_execute", connection=self.key + "/prod", sql="DELETE FROM customer")
        self.assertIn("without WHERE", str(e.exception))
        self.assertEqual([a for a in self.asked if a[0].startswith("db_write")], [])

    def test_prod_write_card_red(self):
        import sessions
        s = self.session()
        self.q(s, "db_execute", connection=self.key + "/prod", sql="UPDATE customer SET name='P' WHERE id=1")
        kind, summary, always = [a for a in self.asked if a[0] == "db_write_prod"][0]
        self.assertIn("⚠ PRODUCTION", summary)
        self.assertEqual(always, "")
        self.assertIn("db_write_prod", sessions.ALWAYS_ASK)

    def test_cut_value_without_marker_refused(self):
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/local", sql="SELECT note FROM customer WHERE id = 2")
        shown = r["rows"][0][0].replace(dbtools.CUT, "")
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET note='%s' WHERE id=2" % shown)
        self.assertIn("TRUNCATED", str(e.exception))
        full = self.q(s, "db_cell", result_id=r["result_id"], row=0, column="note")["value"]
        self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET note='%s' WHERE id=2" % full)

    def test_other_project_write_needs_unlock(self):
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_execute", connection="team-x/dbo/test", sql="UPDATE customer SET name='x' WHERE id=1")
        self.assertIn("locked", str(e.exception))
        self.assertEqual([a for a in self.asked if a[0] == "db_other"], [])   # refused before the "use it" card
        s.unlock = {"db_write_other": True}
        self.q(s, "db_execute", connection="team-x/dbo/test", sql="UPDATE customer SET name='x' WHERE id=1")
        self.assertEqual(self.rows("other", "SELECT name FROM customer WHERE id=1")[0][0], "x")

    def test_history_has_only_agent_calls(self):
        s = self.session()
        self.m.db_gui_query(self.key, self.key + "/local", "SELECT 'secret-literal'", session=s.id)
        self.q(s, "db_query", connection=self.key + "/local", sql="SELECT 1")
        h = json.dumps(self.q(s, "db_history"))
        self.assertNotIn("secret-literal", h)
        self.assertIn("SELECT 1", h)

    def test_card_shows_params(self):
        s = self.session()
        self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET name=? WHERE id=?", params=["Pp", 1])
        self.assertIn('-- params: ["Pp", 1]', self.cards[0]["sql"])

    def test_empty_mask_words_means_builtin(self):
        common.write_json(dbtools.CONFIG_FILE, {"mask_words": []})
        self.assertIn("email", self.m.db_config()["mask_words"])

    def test_auto_approved_write_is_audited_as_auto(self):
        self.m.policy["auto_approve"] = ["db_write_dev"]
        self.addCleanup(self.m.policy.__setitem__, "auto_approve", [])
        s = self.session()
        self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET name='A' WHERE id=1")
        with open(dbtools.AUDIT_FILE) as f:
            self.assertIn('"approved": "auto"', f.read())

    def test_budget_after_late_approval(self):
        s = self.session()
        self.m._db_req.t0 = time.time() - 890
        with self.assertRaises(ValueError) as e:
            self.m.tool(s, "db_execute", {"connection": self.key + "/local", "sql": "DELETE FROM customer WHERE id=1"})
        self.assertIn("approved too late", str(e.exception))
        self.assertEqual(self.rows("dev", "SELECT COUNT(*) FROM customer")[0][0], 2)

    # ---------------------------------------------------------------- scope and identity
    def test_other_project_card(self):
        s = self.session()
        r = self.q(s, "db_query", connection="team-x/dbo/test", sql="SELECT COUNT(*) FROM customer")
        self.assertEqual(r["rows"], [[2]])
        self.assertEqual(self.asked[0][0], "db_other")
        self.assertEqual(self.asked[0][2], "Allow always")

    def test_pin_mismatch_refused(self):
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 1")
        self.assertEqual(self.m._db_store()["pins"][self.key + "/test"]["server_id"], "srv-1")
        for w in list(self.m._db_workers.values()):
            w.kill()
        self.m._db_workers.clear()
        mkdb(self.dbs["test"], server="srv-OTHER")
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 1")
        self.assertIn("DIFFERENT server", str(e.exception))
        self.m.db_unpin(self.key + "/test")
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 1")

    def test_missing_password(self):
        dbtools.write_secret(self.key + "/test", None)
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/test", sql="SELECT 1")
        self.assertIn("no password", str(e.exception))
        self.assertEqual(self.asked, [])   # no card first

    # ---------------------------------------------------------------- audit and history
    def test_audit_has_sql_not_rows(self):
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/local", sql="SELECT email FROM customer")
        self.q(s, "db_execute", connection=self.key + "/local", sql="UPDATE customer SET name='Y' WHERE id=1")
        with open(dbtools.AUDIT_FILE) as f:
            text = f.read()
        self.assertIn("SELECT email FROM customer", text)
        self.assertNotIn("ann@example.com", text)
        self.assertEqual(os.stat(dbtools.AUDIT_FILE).st_mode & 0o777, 0o600)
        h = self.q(s, "db_history")["queries"]
        self.assertTrue(any("UPDATE customer" in (q["sql"] or "") for q in h))

    def test_the_history_time_is_the_statements_own_not_the_card_wait(self):
        """B-N4-2: a query approved on a card showed "52862 ms" in the GUI history (the card wait) while the
        agent got the execution time. Both carry the statement's own time; a declined / metadata call too."""
        orig = self.m.ask

        def slow(*a, **k):
            time.sleep(1.5)   # the user reads the card
            return orig(*a, **k)
        self.m.ask = slow
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer")
        w = self.q(s, "db_execute", connection=self.key + "/prod", sql="UPDATE customer SET name='Z' WHERE id=1",
                   preview=False)
        self.q(s, "db_describe", connection=self.key + "/test", table="customer")
        self.answer = False
        with self.assertRaises(ValueError):
            self.q(self.session(), "db_query", connection=self.key + "/prod", sql="SELECT 2")
        self.assertEqual(len(self.asked), 4)
        h = {(q["tool"], q["sql"]): q for q in self.m.db_gui_history(self.key)["queries"]}
        self.assertIn(("db_query", "SELECT 2"), h)
        q = h[("db_query", "SELECT id FROM customer")]
        self.assertEqual((q["approved"], q["elapsed_ms"]), ("card", r["elapsed_ms"]))
        self.assertLess(r["elapsed_ms"], 1000)
        q = h[("db_execute", "UPDATE customer SET name='Z' WHERE id=1")]
        self.assertEqual((q["approved"], q["elapsed_ms"]), ("card", w["elapsed_ms"]))
        self.assertLess(w["elapsed_ms"], 1000)
        for (tool, sql), q in h.items():
            with self.subTest(tool=tool, sql=sql):
                self.assertLess(q["elapsed_ms"], 1000)

    def test_the_history_time_stays_the_statements_own_under_concurrent_cards(self):
        """N6 review of B-N4-2: calls of one session run in their own mailbox threads - one call's card wait must
        not land in another call's time (dbtools._db_req is thread-local; a call answered meanwhile, a call with
        no card, a declined one)."""
        orig = self.m.ask
        waits = {"SELECT id FROM customer": 2.0, "SELECT name FROM customer": 0.6}

        def slow(kind, s, summary, *a, **k):
            time.sleep(next((v for q, v in waits.items() if q in summary), 0.6))
            return orig(kind, s, summary, *a, **k)
        self.m.ask = slow
        s, other = self.session(), self.session()
        out, errs = {}, []

        def run(name, sess, tool, **args):
            try:
                out[name] = self.q(sess, tool, **args)
            except ValueError as e:
                errs.append((name, str(e)))
        calls = [("a", s, "db_query", dict(connection=self.key + "/prod", sql="SELECT id FROM customer")),
                 ("b", s, "db_query", dict(connection=self.key + "/local", sql="SELECT id, name FROM customer")),
                 ("c", s, "db_query", dict(connection=self.key + "/test", sql="SELECT name FROM customer")),
                 ("d", other, "db_describe", dict(connection=self.key + "/test", table="customer"))]
        threads = []
        for name, sess, tool, args in calls:
            threads.append(threading.Thread(target=run, args=(name, sess, tool), kwargs=args))
            threads[-1].start()
            time.sleep(0.15)
        for t in threads:
            t.join(30)
        self.assertEqual(errs, [])
        h = self.m.db_gui_history(self.key)["queries"]
        self.assertGreaterEqual(len(h), 4)
        for q in h:
            with self.subTest(tool=q["tool"], sql=q.get("sql")):
                self.assertLess(q["elapsed_ms"], 500, q)
        for name in ("a", "b", "c"):
            self.assertLess(out[name]["elapsed_ms"], 500, (name, out[name]))

    # ---------------------------------------------------------------- GUI backend
    def test_gui_console_and_execute(self):
        r = self.m.db_gui_query(self.key, self.key + "/local", "SELECT name FROM customer ORDER BY id")
        self.assertEqual(r["rows"], [["Ann"], ["Bob"]])
        with self.assertRaises(ValueError):
            self.m.db_gui_query(self.key, self.key + "/local", "DELETE FROM customer")
        r = self.m.db_gui_execute(self.key, self.key + "/local", [{"sql": "UPDATE customer SET name=? WHERE id=?",
                                                                    "params": ["G", 1]}])
        self.assertEqual(r["rowcount"], [1])
        with self.assertRaises(ValueError):
            self.m.db_gui_execute(self.key, self.key + "/prod", ["UPDATE customer SET name='x' WHERE id=1"])
        r = self.m.db_gui_execute(self.key, self.key + "/prod", ["UPDATE customer SET name='x' WHERE id=1"],
                                  confirm="prod")
        self.assertEqual(r["rowcount"], [1])
        p = self.m.db_gui_execute(self.key, self.key + "/local", ["DELETE FROM customer WHERE id=2"], preview_only=True)
        self.assertEqual(p["preview"]["results"][0]["rowcount"], 1)
        self.assertEqual(self.rows("dev", "SELECT COUNT(*) FROM customer")[0][0], 2)
        self.assertEqual(self.asked, [])

    def test_gui_explain_pages_cover_the_complete_plan(self):
        sql = "SELECT " + ", ".join("id AS n%d" % i for i in range(600)) + " FROM customer"
        with sqlite3.connect(self.dbs["dev"]) as db:
            plan = db.execute("EXPLAIN " + sql).fetchall()
        self.assertGreater(len(plan), 501)
        for offset in range(0, len(plan), 500):
            page = self.m.db_gui_query(self.key, self.key + "/local", sql, explain=True, offset=offset, max_rows=500)
            self.assertEqual(page["offset"], offset)
            self.assertEqual([r[0] for r in page["rows"]], [r[0] for r in plan[offset:offset+500]])
            self.assertEqual(page["more"], offset + 500 < len(plan))

    def test_gui_pages_fetch_only_the_page(self):
        # the GUI fetches its page (+1 to know `more`), never thousands of rows up front; the next page
        # runs the statement again with `offset` (as IDEA's result paging)
        sql = "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<5000) SELECT i FROM n"
        r = self.m.db_gui_query(self.key, self.key + "/local", sql, max_rows=100)
        self.assertEqual([x[0] for x in r["rows"]], list(range(1, 101)))
        self.assertTrue(r["more"])
        self.assertEqual(len(self.m._db_results[r["result_id"]]["rows"]), 100)
        r2 = self.m.db_gui_query(self.key, self.key + "/local", sql, max_rows=100, offset=100)
        self.assertEqual([x[0] for x in r2["rows"]], list(range(101, 201)))
        self.assertEqual((r2["offset"], r2["more"]), (100, True))
        self.assertEqual(len(self.m._db_results[r2["result_id"]]["rows"]), 200)
        last = self.m.db_gui_query(self.key, self.key + "/local", sql, max_rows=100, offset=4950)
        self.assertEqual(([x[0] for x in last["rows"]][-1], last["more"]), (5000, False))
        with self.assertRaises(ValueError):   # a page past dbworker's 100 000-row cap is refused, never silently moved
            self.m.db_gui_query(self.key, self.key + "/local", sql, max_rows=100, offset=99950)
        r = self.m.db_gui_query(self.key, self.key + "/local", sql)   # the default page: 500 (IDEA), not 1000
        self.assertEqual((len(r["rows"]), len(self.m._db_results[r["result_id"]]["rows"])), (500, 500))
        tx = self.m.db_gui_tx(self.key, self.key + "/local", "exec", [sql], tx="pg", max_rows=100)
        self.assertEqual((len(tx["results"][0]["rows"]), tx["results"][0]["truncated"], tx["results"][0]["kind"]), (100, True, "select"))
        self.m.db_gui_tx(self.key, self.key + "/local", "rollback", tx="pg")

    def test_grid_operation_replay_and_unknown_retry_never_duplicate(self):
        conn = self.key + "/local"
        statements = [{"sql": "INSERT INTO customer(name) VALUES(?)", "params": ["ack-row"]}]
        first = self.m.db_gui_execute(self.key, conn, statements, operation_id="grid-ack")
        replay = self.m.db_gui_execute(self.key, conn, statements, operation_id="grid-ack", retry=True)
        self.assertEqual(first, replay)
        self.assertEqual(self.rows("dev", "SELECT count(*) FROM customer WHERE name='ack-row'"), [(1,)])
        with self.assertRaisesRegex(dbtools.DbError, "different"):
            self.m.db_gui_execute(self.key, conn, ["DELETE FROM customer"], operation_id="grid-ack", retry=True)
        self.m._db_gui_recent.clear()   # lost daemon history: never guess or repeat the write
        with self.assertRaisesRegex(dbtools.DbError, "unknown"):
            self.m.db_gui_execute(self.key, conn, statements, operation_id="grid-ack", retry=True)
        self.m.db_gui_execute(self.key, conn, statements, operation_id="grid-intentional-new")
        self.assertEqual(self.rows("dev", "SELECT count(*) FROM customer WHERE name='ack-row'"), [(2,)])

    def test_completed_receipts_precede_changed_production_confirmation(self):
        conn = self.key + "/local"
        statements = ["INSERT INTO customer(name) VALUES('class-change')"]
        saved = self.m.db_gui_execute(self.key, conn, statements, operation_id="before-class-change")
        self.m.db_gui_tx(self.key, conn, "exec", statements, tx="class-change")
        committed = self.m.db_gui_tx(self.key, conn, "commit", tx="class-change", operation_id="tx-before-class-change")
        store = self.m._db_store()
        next(c for c in store["connections"] if c["name"] == conn)["cls"] = "prod"
        self.m._db_save(store)
        self.assertEqual(saved, self.m.db_gui_execute(self.key, conn, statements, operation_id="before-class-change", retry=True))
        self.assertEqual(committed, self.m.db_gui_tx(self.key, conn, "commit", tx="class-change", operation_id="tx-before-class-change", retry=True))
        self.assertEqual(self.rows("dev", "SELECT count(*) FROM customer WHERE name='class-change'"), [(2,)])
        self.assertEqual(self.m.db_gui_execute(self.key, conn, statements, operation_id="new-without-confirm")["outcome"], "rejected")

    def test_grid_known_rejections_remain_correctable(self):
        conn = self.key + "/local"
        stale = [{"sql": "UPDATE customer SET name=? WHERE id=? AND name=?", "params": ["changed", 1, "stale"], "expect_rowcount": 1}]
        rejected = self.m.db_gui_execute(self.key, conn, stale, operation_id="conflict")
        self.assertEqual(rejected["outcome"], "rejected")
        self.assertEqual(rejected, self.m.db_gui_execute(self.key, conn, stale, operation_id="conflict", retry=True))
        corrected = [{"sql": stale[0]["sql"], "params": ["changed", 1, "Ann"], "expect_rowcount": 1}]
        self.assertTrue(self.m.db_gui_execute(self.key, conn, corrected, operation_id="corrected")["committed"])
        syntax = self.m.db_gui_execute(self.key, conn, ["INSERT INTO missing_table VALUES(1)"], operation_id="syntax")
        self.assertEqual(syntax["outcome"], "rejected")
        prod = self.key + "/prod"
        self.assertEqual(self.m.db_gui_execute(self.key, prod, ["DELETE FROM customer WHERE id=2"], operation_id="prod")["outcome"], "rejected")
        self.assertTrue(self.m.db_gui_execute(self.key, prod, ["DELETE FROM customer WHERE id=2"], confirm="prod", operation_id="prod-confirmed")["committed"])

    def test_grid_concurrent_replay_expiry_and_unknown_worker_failure(self):
        conn = self.key + "/local"
        statements = ["INSERT INTO customer(name) VALUES('concurrent-ack')"]
        entered, release = threading.Event(), threading.Event()
        original = self.m._db_write
        def delayed(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return original(*args, **kwargs)
        answers, errors = [], []
        def execute(retry):
            try:
                answers.append(self.m.db_gui_execute(self.key, conn, statements, operation_id="concurrent", retry=retry))
            except Exception as error:
                errors.append(error)
        with mock.patch.object(self.m, "_db_write", side_effect=delayed) as write:
            first = threading.Thread(target=execute, args=(False,)); first.start()
            self.assertTrue(entered.wait(5))
            second = threading.Thread(target=execute, args=(True,)); second.start()
            release.set(); first.join(5); second.join(5)
            self.assertFalse(first.is_alive() or second.is_alive())
            self.assertFalse(errors)
            self.assertEqual(write.call_count, 1)
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(self.rows("dev", "SELECT count(*) FROM customer WHERE name='concurrent-ack'"), [(1,)])
        with mock.patch.object(dbtools.time, "time", return_value=time.time() + 901):
            with self.assertRaisesRegex(dbtools.DbError, "unknown"):
                self.m.db_gui_execute(self.key, conn, statements, operation_id="concurrent", retry=True)
        with mock.patch.object(self.m, "_db_write", side_effect=dbtools.DbError("worker stopped")) as write:
            with self.assertRaisesRegex(dbtools.DbError, "worker stopped"):
                self.m.db_gui_execute(self.key, conn, statements, operation_id="unknown-worker")
            with self.assertRaisesRegex(dbtools.DbError, "unknown"):
                self.m.db_gui_execute(self.key, conn, statements, operation_id="unknown-worker", retry=True)
            self.assertEqual(write.call_count, 1)

    def test_commit_replay_cannot_end_new_transaction_in_same_console(self):
        conn = self.key + "/local"
        statements = ["INSERT INTO customer(name) VALUES('tx-ack')"]
        self.m.db_gui_tx(self.key, conn, "exec", statements, tx="same-console")
        first = self.m.db_gui_tx(self.key, conn, "commit", tx="same-console", operation_id="commit-first")
        replay = self.m.db_gui_tx(self.key, conn, "commit", tx="same-console", operation_id="commit-first", retry=True)
        self.assertEqual(first, replay)
        self.assertTrue(replay["committed"])
        self.m.db_gui_tx(self.key, conn, "exec", statements, tx="same-console")
        self.assertEqual(first, self.m.db_gui_tx(self.key, conn, "commit", tx="same-console", operation_id="commit-first", retry=True))
        self.assertTrue(self.m.db_gui_tx(self.key, conn, "state", tx="same-console")["tx_open"])
        self.assertEqual(self.rows("dev", "SELECT count(*) FROM customer WHERE name='tx-ack'"), [(1,)])
        self.m.db_gui_tx(self.key, conn, "commit", tx="same-console", operation_id="commit-second")
        self.assertEqual(self.rows("dev", "SELECT count(*) FROM customer WHERE name='tx-ack'"), [(2,)])
        self.m._db_gui_recent.clear()
        with self.assertRaisesRegex(dbtools.DbError, "unknown"):
            self.m.db_gui_tx(self.key, conn, "commit", tx="same-console", operation_id="commit-second", retry=True)

    def test_closed_console_state_and_cleanup_never_open_connections(self):
        from unittest import mock
        with mock.patch.object(self.m, "_db_endpoint", side_effect=AssertionError("must not connect")):
            for op in ("state", "rollback", "commit"):
                result = self.m.db_gui_tx(self.key, self.key + "/local", op, tx="closed")
                self.assertFalse(result["tx_open"])
        self.assertFalse(self.m._db_workers)

    def test_refused_console_sql_does_not_open_a_connection_or_tunnel(self):
        from unittest import mock
        with mock.patch.object(self.m, "_db_endpoint", side_effect=AssertionError("unexpected connection")):
            with self.assertRaisesRegex(dbtools.DbError, "explicit confirmation"):
                self.m.db_gui_tx(self.key, self.key + "/prod", "exec", ["UPDATE customer SET name='x' WHERE id=1"], tx="refused")
            with self.assertRaises(dbtools.DbError):
                self.m.db_gui_tx(self.key, self.key + "/local", "exec", [], tx="empty")
        self.assertFalse(self.m._db_workers)

    def test_console_state_marks_a_transaction_the_server_ended_and_keeps_the_session(self):
        conn = self.key + "/local"
        self.m.db_gui_tx(self.key, conn, "exec", ["UPDATE customer SET name=name WHERE id=1"], tx="aborted")
        worker = next(w for key, w in self.m._db_workers.items() if key[-1] == "gui-tx:aborted")
        # PostgreSQL errors roll back inside the worker, without a GUI Rollback request.
        worker.call("tx_rollback", 10)
        self.assertFalse(self.m.db_gui_tx(self.key, conn, "state", tx="aborted")["tx_open"])
        # 2026-12-16: the console's connection outlives its transaction (SET SESSION lock_wait_timeout
        # before an ALTER stayed in force only until the Commit) - it no longer counts as an open one
        self.assertTrue(worker.alive())
        self.assertFalse(worker.gui_tx_open)
        fresh = self.m.db_gui_tx(self.key, conn, "exec", ["UPDATE customer SET name=name WHERE id=1"], tx="aborted")
        self.assertTrue(fresh["tx_open"])
        self.assertIs(next(w for key, w in self.m._db_workers.items() if key[-1] == "gui-tx:aborted"), worker)
        self.m.db_gui_tx(self.key, conn, "rollback", tx="aborted")

    def test_console_limit_counts_connections_even_with_the_same_tab_name(self):
        from unittest import mock
        self.m.db_gui_tx(self.key, self.key + "/local", "exec", ["UPDATE customer SET name=name WHERE id=1"], tx="same")
        with mock.patch.object(dbtools, "GUI_TX_MAX", 1):
            with self.assertRaisesRegex(dbtools.DbError, "transactions are open"):
                self.m.db_gui_tx(self.key, self.key + "/test", "exec", ["SELECT 1"], tx="same")
            self.assertTrue(self.m.db_gui_tx(self.key, self.key + "/local", "state", tx="same")["tx_open"])
            self.m.db_gui_tx(self.key, self.key + "/local", "rollback", tx="same")
            kept = next(w for key, w in self.m._db_workers.items() if key[-1] == "gui-tx:same")
            # an ended console keeps its connection only while there is room: a new transaction evicts it
            self.m.db_gui_tx(self.key, self.key + "/test", "exec", ["UPDATE customer SET name=name WHERE id=1"], tx="same")
            self.assertFalse(kept.alive())
            self.m.db_gui_tx(self.key, self.key + "/test", "rollback", tx="same")
        self.assertFalse([w for w in self.m._db_workers.values() if w.gui_tx_open])

    def test_console_plain_reads_end_the_transaction_they_began(self):
        # 2026-12-16: a check SELECT after an ALTER left a banner asking for Commit / Rollback of nothing
        conn = self.key + "/local"
        read = self.m.db_gui_tx(self.key, conn, "exec", ["SELECT name FROM customer WHERE id=1"], tx="reads")
        self.assertFalse(read["tx_open"])
        self.assertEqual(read["ended"], "read_only")
        self.assertEqual(read["results"][0]["rows"], [["Ann"]])
        self.assertFalse(self.m.db_gui_tx(self.key, conn, "state", tx="reads")["tx_open"])
        # a read inside an open transaction keeps it, and so does a locking read beginning one
        self.m.db_gui_tx(self.key, conn, "exec", ["UPDATE customer SET name='R' WHERE id=1"], tx="reads")
        inside = self.m.db_gui_tx(self.key, conn, "exec", ["SELECT name FROM customer WHERE id=1"], tx="reads")
        self.assertTrue(inside["tx_open"])
        self.assertNotIn("ended", inside)
        self.m.db_gui_tx(self.key, conn, "rollback", tx="reads")
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1"), [("Ann",)])
        plain = lambda sql, kind="select", eng="mysql": self.m._db_plain({"sql": sql, "kind": kind}, eng)   # noqa: E731
        self.assertFalse(plain("SELECT * FROM customer FOR UPDATE"))
        self.assertTrue(plain("SELECT * FROM customer"))
        # a SET of a session setting / variable leaves nothing to commit; the transaction's own settings do not
        self.assertTrue(plain("SET SESSION lock_wait_timeout = 7", "other"))
        self.assertTrue(plain("SET @since = '2026-01-01'", "other"))
        self.assertTrue(plain("SET statement_timeout = '5s'", "other", "postgres"))
        for sql in ("SET autocommit = 1", "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE", "SET LOCAL statement_timeout = 1",
                    "SET @x = (SELECT f())", "SET @x = f()"):
            self.assertFalse(plain(sql, "other"), sql)
        self.assertFalse(plain("SET x = 1", "other", "oracle"))
        self.assertFalse(plain("UPDATE customer SET name = name", "dml"))
        # the night's check SELECTs call built-in functions (connection_id(), group_concat()): still plain reads
        built_in = self.m.db_gui_tx(self.key, conn, "exec", ["SELECT upper(name), count(*) FROM customer WHERE id=1"], tx="reads")
        self.assertEqual(built_in.get("ended"), "read_only", built_in)
        # a stored function may write: that transaction stays for Commit / Rollback
        from unittest import mock
        with mock.patch.object(self.m, "_db_routine_calls", return_value=["it calls stored function f"]):
            stored = self.m.db_gui_tx(self.key, conn, "exec", ["SELECT upper(name) FROM customer WHERE id=1"], tx="reads")
        self.assertTrue(stored["tx_open"])
        self.m.db_gui_tx(self.key, conn, "rollback", tx="reads")

    def test_console_history_and_tree_follow_a_transaction_the_server_ended(self):
        """Review 2026-12-16: the history showed a committed batch as "not committed", and a failed batch
        whose DDL ran left the table tree stale."""
        conn = self.key + "/local"
        self.m.db_gui_tx(self.key, conn, "exec", ["UPDATE customer SET name='H' WHERE id=1"], tx="hist")
        done = self.m.db_gui_tx(self.key, conn, "exec", ["COMMIT"], tx="hist")   # a typed COMMIT (no server state: certain)
        self.assertEqual((done["tx_open"], done.get("ended")), (False, "committed"), done)
        last = self.m.db_gui_history(self.key)["queries"][0]
        self.assertEqual((last["tool"], last["tx_ended"]), ("gui_tx_exec", "committed"))
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1"), [("H",)])
        self.m.db_gui_tx(self.key, conn, "exec", ["UPDATE customer SET name='Ann' WHERE id=1"], tx="hist")
        self.m.db_gui_tx(self.key, conn, "commit", tx="hist")
        from unittest import mock
        with mock.patch.object(self.m, "_db_meta_invalidate") as inval:
            with self.assertRaises(dbtools.DbError):
                self.m.db_gui_tx(self.key, conn, "exec", ["CREATE TABLE customer (id INT)"], tx="hist")
        inval.assert_called()
        self.m.db_gui_tx(self.key, conn, "rollback", tx="hist")

    def test_private_connections_remain_in_gui_but_are_inaccessible_to_agents(self):
        name = self.key + "/test"
        s = self.session()
        result = self.q(s, "db_query", connection=name, sql="SELECT * FROM customer")
        row = next(c for c in self.m.db_gui_connections(self.key)["connections"] if c["name"] == name)
        self.m.db_gui_save(self.key, dict(row["def"], engine="mysql", agent_enabled=False))
        # A legacy client omitting the new flag must not accidentally publish a private connection.
        old_client = dict(row["def"], engine="mysql")
        old_client.pop("agent_enabled", None)
        old_client.pop("revision", None)   # the legacy client predates editor versions too
        self.m.db_gui_save(self.key, old_client)
        self.assertIs(next(c for c in self.m._db_store()["connections"] if c["name"] == name)["agent_enabled"], False)
        # sqlite is our test driver, not a GUI-selectable engine.
        store = self.m._db_store()
        next(c for c in store["connections"] if c["name"] == name)["engine"] = "sqlite"
        self.m._db_save(store)
        self.assertNotIn(name, [c["name"] for c in self.q(s, "db_connections")["connections"]])
        self.assertFalse(self.q(s, "db_history")["queries"])
        with self.assertRaisesRegex(dbtools.DbError, "unknown connection"):
            self.q(s, "db_query", connection=name, sql="SELECT 1")
        other = self.session(key="team-x/dbo", root=self.other_root)
        with self.assertRaisesRegex(dbtools.DbError, "unknown connection"):
            self.q(other, "db_query", connection=name, sql="SELECT 1")
        with self.assertRaises(dbtools.DbError):
            self.q(s, "db_fetch", result_id=result["result_id"])
        row = next(c for c in self.m.db_gui_connections(self.key)["connections"] if c["name"] == name)
        self.assertIs(row["def"]["agent_enabled"], False)
        overview = [c for p in self.m.db_gui_all()["projects"] for c in p["connections"] if c["name"] == name]
        self.assertIs(overview[0]["def"]["agent_enabled"], False)
        self.assertEqual(self.m.db_gui_query(self.key, name, "SELECT name FROM customer WHERE id=1")["rows"], [["Ann"]])

    def test_private_change_during_card_wait_revokes_the_waiting_query(self):
        name = self.key + "/test"
        s = self.session()
        def approve(*args, **kwargs):
            store = self.m._db_store()
            next(c for c in store["connections"] if c["name"] == name)["agent_enabled"] = False
            self.m._db_save(store)
            return True
        self.m.ask = approve
        with self.assertRaisesRegex(dbtools.DbError, "unknown connection"):
            self.q(s, "db_query", connection=name, sql="SELECT * FROM customer")
        self.assertFalse(self.m._db_workers)

    def test_private_change_before_metadata_delivery_discards_inflight_reply(self):
        from unittest.mock import patch
        name = self.key + "/local"
        s = self.session()
        c = next(c for c in self.m._db_defs(self.key, self.root) if c["name"] == name)
        worker = self.m._db_worker(c, "mcp", s)
        original = worker.call
        def revoke_after_meta(*args, **kwargs):
            result = original(*args, **kwargs)
            store = self.m._db_store()
            next(row for row in store["connections"] if row["name"] == name)["agent_enabled"] = False
            self.m._db_save(store)
            return result
        with patch.object(worker, "call", side_effect=revoke_after_meta):
            with self.assertRaisesRegex(dbtools.DbError, "unknown connection"):
                self.q(s, "db_describe", connection=name, name="customer")

    def test_private_change_before_write_delivery_hides_sample_without_losing_idempotency(self):
        from unittest.mock import patch
        name = self.key + "/local"
        s = self.session()
        original = self.m._db_write
        def revoke_after_write(*args, **kwargs):
            result = original(*args, **kwargs)
            store = self.m._db_store()
            next(row for row in store["connections"] if row["name"] == name)["agent_enabled"] = False
            self.m._db_save(store)
            return result
        args = dict(connection=name, sql="UPDATE customer SET note=note || '-changed' WHERE id=1")
        with patch.object(self.m, "_db_write", side_effect=revoke_after_write):
            with self.assertRaisesRegex(dbtools.DbError, "unknown connection"):
                self.q(s, "db_execute", **args)
        self.assertEqual(self.rows("dev", "SELECT note FROM customer WHERE id=1"), [("short-changed",)])
        self.assertTrue(self.m._db_recent, "committed writes must retain their idempotency record")
        self.assertTrue(all("preview_rows" not in reply and "warnings" not in reply
                            for _, reply in self.m._db_recent.values()))
        store = self.m._db_store()
        next(row for row in store["connections"] if row["name"] == name)["agent_enabled"] = True
        self.m._db_save(store)
        replay = self.q(s, "db_execute", **args)
        self.assertNotIn("preview_rows", replay)
        self.assertEqual(self.rows("dev", "SELECT note FROM customer WHERE id=1"), [("short-changed",)])

    def test_gui_console_transaction(self):
        r = self.m.db_gui_tx(self.key, self.key + "/local", "exec", ["UPDATE customer SET name='T' WHERE id=1",
                                                                       "SELECT name FROM customer WHERE id=1"])
        self.assertTrue(r["tx_open"])
        self.assertEqual(r["results"][1]["rows"], [["T"]])               # sees its own uncommitted change
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1")[0][0], "Ann")
        # a session's write meanwhile runs on its own worker, not inside the human's transaction
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/local", sql="SELECT 1")
        self.m.db_gui_tx(self.key, self.key + "/local", "rollback")
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1")[0][0], "Ann")
        self.m.db_gui_tx(self.key, self.key + "/local", "exec", ["UPDATE customer SET name='C' WHERE id=1"])
        self.assertTrue(self.m.db_gui_tx(self.key, self.key + "/local", "commit")["committed"])
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1")[0][0], "C")
        with self.assertRaises(ValueError):
            self.m.db_gui_tx(self.key, self.key + "/prod", "exec", ["UPDATE customer SET name='x' WHERE id=1"])
        with self.assertRaises(ValueError):
            self.m.db_gui_tx(self.key, self.key + "/prod", "exec", ["DELETE FROM customer"], confirm="prod")
        refused = self.m.db_gui_history(self.key)["queries"][0]   # the history shows the refused SQL, not "gui_tx_exec"
        self.assertEqual((refused["sql"], bool(refused["error"])), ("DELETE FROM customer", True))
        with self.assertRaises(ValueError):   # a bidi control in the SQL shows as [U+202E] in the history, never reordered
            self.m.db_gui_tx(self.key, self.key + "/prod", "exec", ["DELETE FROM customer -- \u202eevil"], confirm="")
        self.assertEqual(self.m.db_gui_history(self.key)["queries"][0]["sql"], "DELETE FROM customer -- [U+202E]evil")
        self.m.db_gui_tx(self.key, self.key + "/prod", "exec", ["UPDATE customer SET name='x' WHERE id=1"], confirm="prod")
        with self.assertRaises(ValueError):
            self.m.db_gui_tx(self.key, self.key + "/prod", "commit")
        self.m.db_gui_tx(self.key, self.key + "/prod", "rollback")
        self.assertEqual(self.rows("prod", "SELECT name FROM customer WHERE id=1")[0][0], "Ann")

    def test_gui_consoles_do_not_share_a_transaction(self):
        # review 2026-10-06: a CSV import's / another console's Commit committed this console's open change
        self.m.db_gui_tx(self.key, self.key + "/local", "exec", ["UPDATE customer SET name='A1' WHERE id=1"], tx="pageA-c1")
        self.m.db_gui_tx(self.key, self.key + "/local", "rollback", tx="pageA-c2")        # the other console
        self.assertTrue(self.m.db_gui_tx(self.key, self.key + "/local", "state", tx="pageA-c1")["tx_open"])
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1")[0][0], "Ann")
        self.m.db_gui_tx(self.key, self.key + "/local", "commit", tx="pageA-c1")
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1")[0][0], "A1")
        with self.assertRaises(ValueError):
            self.m.db_gui_tx(self.key, self.key + "/local", "state", tx="../x")
        # a finished named transaction no longer counts against the bound (N5); its session stays
        self.assertFalse([w for k, w in self.m._db_workers.items() if str(k[-1]) == "gui-tx:pageA-c1" and w.gui_tx_open])
        # saving only an alias leaves an open transaction alone (N2)
        self.m.db_gui_tx(self.key, self.key + "/test", "exec", ["UPDATE customer SET name='T1' WHERE id=1"], tx="pageA-c3")
        d = [c for c in self.m._db_store()["connections"] if c["name"] == self.key + "/test"][0]
        old_engines = dbtools.ENGINES
        dbtools.ENGINES = old_engines + ("sqlite",)   # the editor's engines + the test double
        try:
            self.m.db_gui_save(self.key, dict(d, label="renamed alias"))
        finally:
            dbtools.ENGINES = old_engines
        self.assertTrue(self.m.db_gui_tx(self.key, self.key + "/test", "state", tx="pageA-c3")["tx_open"])
        self.m.db_gui_tx(self.key, self.key + "/test", "rollback", tx="pageA-c3")

    def test_card_never_cuts_a_parameter(self):
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_execute", connection=self.key + "/test",
                   statements=[{"sql": "UPDATE customer SET note = %s WHERE id = 1", "params": ["x" * 5000]}])
        self.assertIn("longer than the card shows", str(e.exception))
        self.assertEqual(self.asked, [])
        # the human's grid Submit has no card: a long text cell saves (second review, N1)
        self.m.db_gui_execute(self.key, self.key + "/local", [{"sql": "UPDATE customer SET note = ? WHERE id = 1", "params": ["y" * 5000]}])   # sqlite's placeholder
        self.assertEqual(len(self.rows("dev", "SELECT note FROM customer WHERE id=1")[0][0]), 5000)

    def test_mask_numbers_made_of_personal_data(self):
        c = {"name": "x", "cls": "prod", "engine": "mysql"}
        cols = [{"name": "id", "type": "long", "org": "id"}, {"name": "c1", "type": "long", "org": ""},
                {"name": "n", "type": "longlong", "org": ""}]
        sql = "SELECT id, ORD(SUBSTRING(email, 1, 1)) AS c1, COUNT(*) AS n FROM customer"
        self.assertEqual(self.m._db_mask_cols(c, sql, cols, "mysql", [[1, 97, 2]]), [1])   # COUNT stays readable
        cnt = "SELECT COUNT(*) AS n FROM customer WHERE email LIKE '%x%'"
        self.assertEqual(self.m._db_mask_cols(c, cnt, [{"name": "n", "type": "longlong", "org": ""}], "mysql", [[3]]), [])
        one = [{"name": "x", "type": "long", "org": ""}]
        for q in ("SELECT x FROM (SELECT ORD(SUBSTRING(email, 1, 1)) AS x FROM customer) d",   # N3: nested selects
                  "WITH d AS (SELECT ORD(SUBSTRING(email, 1, 1)) AS x FROM customer) SELECT x FROM d",
                  "SELECT 0 AS x UNION ALL SELECT ORD(SUBSTRING(email, 1, 1)) FROM customer"):
            self.assertEqual(self.m._db_mask_cols(c, q, one, "mysql", [[97]]), [0], q)

    def test_an_expression_reported_under_its_alias_is_still_an_expression(self):
        # MySQL 8 names an expression's alias as org_name once the rows pass a temporary table (ORDER BY)
        c = {"name": "x", "cls": "prod", "engine": "mysql"}
        cols = [{"name": "id", "type": "long", "org": "id", "org_table": "customer"},
                {"name": "label", "type": "var_string", "org": "label"}]
        sql = "SELECT id, CONCAT(name, ' - ', email) AS label FROM customer ORDER BY id"
        self.assertEqual(self.m._db_mask_cols(c, sql, cols, "mysql", [[1, "Jan - jan@x.example"]]), [1])

    def test_rename_keeps_password_and_pin(self):
        old, new = self.key + "/test", self.key + "/test2"
        d = self.m._db_store()
        d["pins"][old] = {"server_id": "srv-1", "hostname": "h", "at": 1}
        self.m._db_save(d)
        self.m.db_gui_save(self.key, {"name": new, "old_name": old, "cls": "test", "engine": "mysql", "host": "test-db",
                                      "port": 1, "database": "x", "user": "u"})
        self.assertEqual(dbtools.read_secret(new), "pw-test")
        self.assertFalse(dbtools.read_secret(old))
        d = self.m._db_store()
        self.assertIn(new, d["pins"])
        self.assertNotIn(old, d["pins"])

    def test_gui_connections_and_editor(self):
        r = self.m.db_gui_connections(self.key)
        self.assertIn(self.key + "/prod", [c["name"] for c in r["connections"]])
        self.assertNotIn("pw-prod", json.dumps(r))
        self.assertEqual(r["ssh_user"], "")                    # upstream: the editor pre-fills nothing
        common.write_json(dbtools.CONFIG_FILE, {"ssh_user": "projects"})
        self.assertEqual(self.m.db_gui_connections(self.key)["ssh_user"], "projects")
        # 9.174: test/prod on localhost (the user's own port-forward) is saved - the editor warns, the pin guards
        self.m.db_gui_save(self.key, {"name": self.key + "/test2", "cls": "test", "host": "127.0.0.1", "port": 33006})
        saved = next(c for c in self.m.db_gui_connections(self.key)["connections"] if c["name"] == self.key + "/test2")
        self.assertEqual((saved["reach"], saved["class"]), ("direct", "test"))
        self.m.db_gui_delete(self.key, self.key + "/test2")
        self.m.db_gui_save(self.key, {"name": self.key + "/test4", "cls": "test", "host": "db127.example", "port": 3306})
        self.m.db_gui_delete(self.key, self.key + "/test4")
        with self.assertRaises(ValueError):   # tunnel env must match the class
            self.m.db_gui_save(self.key, {"name": self.key + "/t3", "cls": "prod", "tunnel": {"env": "test", "target": "mysql"}})
        self.m.db_gui_save(self.key, {"name": self.key + "/test3", "cls": "test", "database": "shop",
                                      "user": "shop", "tunnel": {"env": "test", "target": "mysql"}}, password="s3cret")
        self.assertEqual(dbtools.read_secret(self.key + "/test3"), "s3cret")
        names = [c["name"] for c in self.m.db_gui_connections(self.key)["connections"]]
        self.assertIn(self.key + "/test3", names)
        self.m.db_gui_delete(self.key, self.key + "/test3")
        self.assertEqual(dbtools.read_secret(self.key + "/test3"), "")

    def test_a_name_that_maps_to_loopback_is_loopback(self):
        """Review 2026-10-07: localhost6 / ip6-localhost / an /etc/hosts alias / a DNS name answering 127.0.0.1
        passed the test/prod localhost refusal."""
        import tempfile
        from unittest import mock
        with tempfile.NamedTemporaryFile("w", suffix="hosts", delete=False) as f:
            f.write("127.0.0.1 localhost\n::1 localhost6 ip6-localhost # v6\n127.0.1.1 mybox mybox.lan\n10.0.0.5 db.lan\n")
        self.addCleanup(os.unlink, f.name)
        names = dbtools._hosts_loopback_names(f.name)
        self.assertTrue({"localhost6", "ip6-localhost", "mybox", "mybox.lan"} <= names, names)
        self.assertNotIn("db.lan", names)
        with mock.patch.object(dbtools, "_hosts_loopback_names", lambda: names), \
                mock.patch.object(dbtools, "_resolves_to_loopback", lambda h: False):
            for host in ("localhost6", "ip6-localhost", "MyBox.lan."):
                self.assertTrue(dbtools.loopback_host(host), host)
            self.assertFalse(dbtools.loopback_host("db.lan"))
        answers = {"127.0.0.1.nip.io": [(2, 1, 6, "", ("127.0.0.1", 0))],
                   "v6.example": [(30, 1, 6, "", ("::ffff:127.0.0.1", 0, 0, 0))],
                   "db.example": [(2, 1, 6, "", ("10.1.2.3", 0))]}
        with mock.patch.object(dbtools.socket, "getaddrinfo", lambda h, p: answers[h]):
            self.assertTrue(dbtools._resolves_to_loopback("127.0.0.1.nip.io"))
            self.assertTrue(dbtools._resolves_to_loopback("v6.example"))
            self.assertFalse(dbtools._resolves_to_loopback("db.example"))

        def slow(h, p):
            time.sleep(1)
            return answers["127.0.0.1.nip.io"]
        with mock.patch.object(dbtools.socket, "getaddrinfo", slow):   # a DNS that does not answer in time
            t0 = time.time()
            self.assertFalse(dbtools._resolves_to_loopback("slow.example", timeout=0.2))
            self.assertLess(time.time() - t0, 0.8)

    def test_gui_all_lists_every_project_with_defs(self):
        r = self.m.db_gui_all()
        keys = [g["project"] for g in r["projects"]]
        self.assertIn(self.key, keys)
        self.assertIn("team-x/dbo", keys)   # another project's connections too: the view is not filtered
        prod = [c for g in r["projects"] for c in g["connections"] if c["name"] == self.key + "/prod"][0]
        self.assertEqual(prod["def"]["cls"], "prod")   # Edit has its starting point
        self.assertEqual(prod["project"], self.key)
        self.assertNotIn("pw-prod", json.dumps(r))

    def test_gui_all_runs_git_once_per_owner_not_per_project_and_owner(self):
        # the Database view took 7-30 s on 50 projects: every project re-verified every owner's repository
        # (repo_top = a git run + the .git guard) and its own, and stack_path asked git again
        import tempfile
        from unittest import mock
        base = tempfile.mkdtemp(dir=_env.ROOT)
        owners = []
        for i in range(4):
            root = os.path.join(base, "o%d" % i)
            os.makedirs(root)
            subprocess.run(["git", "init", "-q", root], check=True, capture_output=True)
            _env.register("grp_slow/o%d" % i, root)
            owners.append("grp_slow/o%d" % i)
        for i in range(6):   # projects without connections of their own
            root = os.path.join(base, "plain%d" % i)
            os.makedirs(root)
            subprocess.run(["git", "init", "-q", root], check=True, capture_output=True)
            _env.register("grp_slow/plain%d" % i, root)
        d = common.read_json(dbtools.CONN_FILE, {})
        d["connections"] += [{"name": o + "/test", "project": o, "cls": "test", "engine": "sqlite", "host": "t",
                              "port": 1, "database": "x", "user": "u"} for o in owners]
        common.write_json(dbtools.CONN_FILE, d)
        first = self.m.db_gui_all()   # records every checkout (as the GUI's first look does)
        runs = []
        real = self.m._git_ids
        with mock.patch.object(self.m, "_git_ids", side_effect=lambda p: runs.append(p) or real(p)):
            again = self.m.db_gui_all()
        self.assertEqual(again["projects"], first["projects"])
        groups = {g["project"]: [c["name"] for c in g["connections"]] for g in again["projects"]}
        for o in owners:
            self.assertEqual(groups[o], [o + "/test"])   # each owner sees its own, never another repository's
        self.assertNotIn("grp_slow/plain0", groups)
        # one repo_top per owner with a stored test/prod connection (self.key + the four), nothing per project
        self.assertLessEqual(len(runs), 1 + len(owners), runs)

    def test_worktree_shares_remote_connections_and_the_main_checkouts_dev_stack(self):
        import tempfile
        from unittest import mock
        wt = os.path.join(tempfile.mkdtemp(dir=_env.ROOT), "issue")
        self.assertEqual(self.m.repo_top(self.root), self.root)
        subprocess.run(["git", "-C", self.root, "worktree", "add", "--detach", wt, "HEAD"],
                       check=True, capture_output=True)
        self.addCleanup(subprocess.run, ["git", "-C", self.root, "worktree", "remove", "--force", wt],
                        capture_output=True)
        key = self.key + "-worktrees/issue"
        _env.register(key, wt)
        self.assertEqual(self.m.repo_top(wt), wt)
        real = dbtools.extensions.collect

        def db_dev(attr, *a):   # an extension's dev stack: one per checkout
            if attr == "db_links":
                return [{"label": "Database UI", "url": "https://db.example.com/" + os.path.basename(a[0])}]
            if attr != "db_dev":
                return real(attr, *a)
            port = {self.root: 13399, os.path.realpath(wt): 13400}.get(os.path.realpath(a[0]))
            return [{"instance": "shop_db", "engine": "mysql", "host": "127.0.0.1", "port": port, "user": "shop",
                     "database": "shop_db", "password": "dev-pw-1"}] if port else []
        dev_stack = mock.patch.object(dbtools.extensions, "collect", side_effect=db_dev)
        dev_stack.start()
        self.addCleanup(dev_stack.stop)
        defs = self.m._db_defs(key, wt)
        names = {c["name"] for c in defs}
        self.assertTrue({self.key + "/test", self.key + "/prod"} <= names)
        self.assertNotIn(self.key + "/local", names)  # manually stored dev is checkout-specific too
        self.assertNotIn("team-x/dbo/test", names)
        # a worktree session works on the main checkout's stack and data by default
        dev = next(c for c in defs if c["reach"] == "stack")
        self.assertEqual((dev["name"], dev["port"], dev["root"]), (key + "/dev/shop_db", 13399, self.root))
        self.assertEqual(self.m._db_public(dev, "gui")["stack"], "main")
        self.assertEqual(self.m.stack_path(wt), self.root)
        expected_link = "https://db.example.com/" + os.path.basename(self.root)
        self.assertEqual(self.m.db_gui_connections(key)["links"][0]["url"], expected_link)
        self.assertEqual(next(g for g in self.m.db_gui_all()["projects"] if g["project"] == key)["links"][0]["url"],
                         expected_link)

        class FakeProvider:   # the provider knows the main checkout's stack only
            def worktree(_, path, within=""):
                return {"root": path} if path == self.root and (not within or within == self.root) else None
        with mock.patch.object(self.m, "_stack", return_value=FakeProvider()):
            self.assertEqual(self.m._stack_wt({"path": wt})["root"], self.root, "the Stack panel shows the main stack")
            with mock.patch.object(self.m, "policy", dict(self.m.policy, worktree_stack="own")), \
                    self.assertRaisesRegex(stackview.StackError, "no dev stack for"):
                self.m._stack_wt({"path": wt})
        with mock.patch.object(self.m, "policy", dict(self.m.policy, worktree_stack="own")):
            own = next(c for c in self.m._db_defs(key, wt) if c["reach"] == "stack")
            self.assertEqual((own["port"], own["root"]), (13400, os.path.realpath(wt)))
            self.assertNotIn("stack", self.m._db_public(own, "gui"))
            self.assertEqual(self.m.db_gui_connections(key)["links"][0]["url"],
                             "https://db.example.com/" + os.path.basename(wt))
        main_dev = next(c for c in self.m._db_defs(self.key, self.root) if c["reach"] == "stack")
        self.assertNotIn("stack", self.m._db_public(main_dev, "gui"), "the main checkout's own stack is not marked")
        gui = self.m.db_gui_connections(key)
        self.assertIn(self.key + "/test", {c["name"] for c in gui["connections"]})
        s = self.session(key, wt)
        read = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT id FROM customer")
        self.assertEqual(len(read["rows"]), 2)
        self.assertNotIn("db_other", [k for k, *_ in self.asked])
        self.q(s, "db_execute", connection=self.key + "/test", sql="UPDATE customer SET note='shared' WHERE id=1")
        self.assertIn("db_write_test", [k for k, *_ in self.asked])
        # A tunnel uses its owner's registered stack, even when the worktree has no tunnel config.
        store = self.m._db_store()
        store["connections"][1].pop("host")
        store["connections"][1]["tunnel"] = {"env": "test", "target": "mysql"}
        self.m._db_save(store)
        inherited = next(c for c in self.m._db_defs(key, wt) if c["name"] == self.key + "/test")
        self.assertEqual(inherited["root"], self.root)
        dotgit = common.safe_read(wt, ".git", 4096)
        self.addCleanup(common.safe_write, wt, ".git", dotgit)
        common.safe_write(wt, ".git", ("gitdir: " + self.other_root + "/.git\n").encode())
        self.assertNotIn(self.key + "/test", {c["name"] for c in self.m._db_defs(key, wt)})
        # a retargeted .git proves nothing: the worktree keeps its own files, never another repository's stack
        self.assertEqual(self.m.stack_path(wt), os.path.realpath(wt))

    def test_database_view_lists_and_reaches_a_worktrees_own_stack(self):
        """An agent's substack (piper_worktree_stack own): its session names `<key>@<name>/dev/...`; the
        Database view (and the session's Open ↗ into it) must list and reach that stack, not the main one."""
        wts = os.path.join(self.root, ".claude", "worktrees")
        for name in ("sub", "onmain"):
            wt = os.path.join(wts, name)
            subprocess.run(["git", "-C", self.root, "worktree", "add", "--detach", wt, "HEAD"],
                           check=True, capture_output=True)
            self.addCleanup(subprocess.run, ["git", "-C", self.root, "worktree", "remove", "--force", wt],
                            capture_output=True)
            self.addCleanup(self.m.forget_worktree_stack, wt)
        sub = os.path.realpath(os.path.join(wts, "sub"))
        mkdb(self.dbs["other"], "main-stack")
        mkdb(self.dbs["dev"], "sub-stack")
        real = dbtools.extensions.collect

        def db_dev(attr, *a):   # an extension's dev stack per checkout; the main one is another database
            if attr != "db_dev":
                return real(attr, *a)
            db = {os.path.realpath(self.root): self.dbs["other"], sub: self.dbs["dev"]}.get(os.path.realpath(a[0]))
            return [{"instance": "shop_db", "engine": "sqlite", "host": "127.0.0.1", "port": 1, "user": "u",
                     "database": db, "password": ""}] if db else []
        with mock.patch.object(dbtools.extensions, "collect", side_effect=db_dev):
            self.m.set_worktree_stack_mode(sub, "own")
            self.m.set_worktree_stack_mode(os.path.join(wts, "onmain"), "main")
            groups = {g["project"]: g for g in self.m.db_gui_all()["projects"]}
            key = self.key + "@sub"
            self.assertIn(key, groups)
            self.assertNotIn(self.key + "@onmain", groups, "a worktree on the main stack adds no second copy")
            self.assertEqual([c["name"] for c in groups[key]["connections"]], [key + "/dev/shop_db"],
                             "the repository's shared test/prod stay under their owner only")
            self.assertEqual(groups[key]["root"], sub)
            self.assertIn(self.key + "/dev/shop_db", [c["name"] for c in groups[self.key]["connections"]])
            # the session's own name resolves the same way in its pane and in the view
            s = self.session(key, sub)
            self.assertEqual([c["name"] for c in self.m.db_gui_connections("", s.id)["connections"]
                              if c["class"] == "dev" and c["reach"] == "stack"], [key + "/dev/shop_db"])
            r = self.m.db_gui_query(key, key + "/dev/shop_db", "SELECT id FROM _server")
            self.assertEqual(r["rows"], [["sub-stack"]])
            r = self.m.db_gui_query(self.key, self.key + "/dev/shop_db", "SELECT id FROM _server")
            self.assertEqual(r["rows"], [["main-stack"]])

    def test_gui_lists_a_projects_connections_dev_test_prod_then_by_name(self):
        """F-DB-PROD G-5: the stored order (prod, dev, test, prod…) made the list jump around"""
        for n, cls in (("zz-prod", "prod"), ("b-test", "test"), ("a-prod", "prod")):
            self.m.db_gui_save(self.key, {"name": "%s/%s" % (self.key, n), "cls": cls, "host": "db.example", "port": 3306,
                                          "database": "x", "user": "u"})
        rank = {"dev": 0, "test": 1, "prod": 2}
        for conns in (self.m.db_gui_connections(self.key)["connections"],
                      [g for g in self.m.db_gui_all()["projects"] if g["project"] == self.key][0]["connections"]):
            got = [(rank[c["class"]], (c.get("label") or c["name"]).lower()) for c in conns]
            self.assertEqual(got, sorted(got))
            self.assertLess([c["name"] for c in conns].index(self.key + "/a-prod"), [c["name"] for c in conns].index(self.key + "/zz-prod"))

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1", "set PIPER_BROWSER_TESTS=1 for headless DB browser regressions")
    def test_browser_configuration_first_use_idea_and_mobile(self):
        """A08-01/05/06/C02: actual manager, XML permissions and headless DB view."""
        import shutil
        if not shutil.which("agent-browser"):
            self.skipTest("agent-browser is unavailable")
        run = subprocess.run([sys.executable, os.path.join(HERE, "dbview_configuration_browser.py")],
                             capture_output=True, text=True, timeout=240)
        records = [line[7:] for line in run.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(records, run.stderr + run.stdout[-1000:])
        result = json.loads(records[-1])
        print("DB_CONFIG_BROWSER_RESULT " + json.dumps(result), flush=True)
        self.assertEqual(run.returncode, 0, result.get("error") or run.stderr)
        self.assertIsNone(result["error"])
        self.assertGreaterEqual(len(result["checks"]), 35)

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1", "set PIPER_BROWSER_TESTS=1 for headless DB browser regressions")
    def test_browser_csv_and_preparation_cancel(self):
        """A09-13/14: actual view, manager and SQLite worker, headless only."""
        import shutil
        if not shutil.which("agent-browser"):
            self.skipTest("agent-browser is unavailable")
        run = subprocess.run([sys.executable, os.path.join(HERE, "dbview_cancel_browser.py")],
                             capture_output=True, text=True, timeout=240)
        records = [line[7:] for line in run.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(records, run.stderr + run.stdout[-1000:])
        result = json.loads(records[-1])
        print("DB_CANCEL_BROWSER_RESULT " + json.dumps(result), flush=True)
        self.assertEqual(run.returncode, 0, result.get("error") or run.stderr)
        self.assertIsNone(result["error"])
        self.assertGreaterEqual(len(result["checks"]), 20)

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1", "set PIPER_BROWSER_TESTS=1 for headless DB browser regressions")
    def test_browser_lost_write_acknowledgements(self):
        """A09-09/10: drop successful HTTP200 after durable write, then retry."""
        import shutil
        if not shutil.which("agent-browser"):
            self.skipTest("agent-browser is unavailable")
        run = subprocess.run([sys.executable, os.path.join(HERE, "dbview_ack_browser.py")],
                             capture_output=True, text=True, timeout=240)
        records = [line[7:] for line in run.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(records, run.stderr + run.stdout[-1000:])
        result = json.loads(records[-1])
        print("DB_ACK_BROWSER_RESULT " + json.dumps(result), flush=True)
        self.assertEqual(run.returncode, 0, result.get("error") or run.stderr)
        self.assertIsNone(result["error"])
        self.assertGreaterEqual(len(result["checks"]), 18)

    @unittest.skipUnless(os.environ.get("PIPER_BROWSER_TESTS") == "1", "set PIPER_BROWSER_TESTS=1 for headless DB browser regressions")
    def test_browser_sql_metadata_scope_regressions(self):
        """A09-03/04/05/06/07/08 and A08-C01/D01: actual view, worker and SQLite stand-in."""
        import shutil
        if not shutil.which("agent-browser"):
            self.skipTest("agent-browser is unavailable")
        run = subprocess.run([sys.executable, os.path.join(HERE, "dbview_sql_browser.py")],
                             capture_output=True, text=True, timeout=240)
        records = [line[7:] for line in run.stdout.splitlines() if line.startswith("RESULT ")]
        self.assertTrue(records, run.stderr + run.stdout[-1000:])
        result = json.loads(records[-1])
        self.assertEqual(run.returncode, 0, result.get("error") or run.stderr)
        self.assertIsNone(result["error"])
        self.assertGreaterEqual(len(result["checks"]), 18)
        # Export artifacts before the outer OS sandbox removes WORK after success.
        print("DB_SQL_BROWSER_RESULT " + json.dumps(result), flush=True)

    def test_metadata_refresh_after_console_commit_and_execute(self):
        conn = self.key + "/local"
        for how in ("console", "execute"):
            before = self.m.db_gui_meta(self.key, conn, "describe", name="customer")
            self.m.db_gui_meta(self.key, conn, "objects")
            self.m.db_gui_meta(self.key, conn, "columns")
            column = "extra_" + how
            statements = ["ALTER TABLE customer ADD COLUMN %s TEXT" % column,
                          "CREATE TABLE new_%s (id INTEGER PRIMARY KEY)" % how]
            if how == "console":
                self.m.db_gui_tx(self.key, conn, "exec", statements, tx="metadata")
                self.m.db_gui_tx(self.key, conn, "commit", tx="metadata")
            else:
                self.m.db_gui_execute(self.key, conn, statements)
            after = self.m.db_gui_meta(self.key, conn, "describe", name="customer")
            self.assertNotIn(column, before["ddl"])
            self.assertIn(column, after["ddl"])
            self.assertIn(column, [c["name"] for c in after["columns"]])
            self.assertIn("new_" + how, [o["name"] for o in self.m.db_gui_meta(self.key, conn, "objects")["objects"]])
            self.assertIn(["customer", column], [c[:2] for c in self.m.db_gui_meta(self.key, conn, "columns")["columns"]])

    def test_external_metadata_refresh_bypasses_every_cache_kind(self):
        conn = self.key + "/local"
        self.m.db_gui_meta(self.key, conn, "objects")
        self.m.db_gui_meta(self.key, conn, "describe", name="customer")
        self.m.db_gui_meta(self.key, conn, "columns")
        with contextlib.closing(sqlite3.connect(self.dbs["dev"])) as c:
            c.executescript("ALTER TABLE customer ADD COLUMN outside TEXT; CREATE TABLE external_table (id INTEGER)")
        # One explicit tree refresh also invalidates cached DDL and completion columns.
        self.m.db_gui_meta(self.key, conn, "schemas", refresh=True)
        self.assertIn("external_table", [o["name"] for o in self.m.db_gui_meta(self.key, conn, "objects")["objects"]])
        self.assertIn("outside", self.m.db_gui_meta(self.key, conn, "describe", name="customer")["ddl"])
        self.assertIn(["customer", "outside"], [c[:2] for c in self.m.db_gui_meta(self.key, conn, "columns")["columns"]])

    def test_console_schema_change_refused_until_transaction_ends(self):
        conn = self.key + "/local"
        self.m.db_gui_tx(self.key, conn, "exec", ["UPDATE customer SET name=name WHERE id=1"], schema="main", tx="schema")
        with self.assertRaisesRegex(ValueError, "different schema"):
            self.m.db_gui_tx(self.key, conn, "exec", ["UPDATE customer SET name='wrong' WHERE id=1"], schema="other", tx="schema")
        state = self.m.db_gui_tx(self.key, conn, "state", tx="schema")
        self.assertTrue(state["tx_open"])
        self.assertEqual(state["schema"], "main")
        self.m.db_gui_tx(self.key, conn, "commit", tx="schema")
        self.assertEqual(self.rows("dev", "SELECT name FROM customer WHERE id=1"), [("Ann",)])
        fresh = self.m.db_gui_tx(self.key, conn, "exec", ["SELECT 1"], schema="other", tx="schema")
        self.assertEqual(fresh["schema"], "other")
        self.m.db_gui_tx(self.key, conn, "rollback", tx="schema")

    def test_gui_meta(self):
        r = self.m.db_gui_meta(self.key, self.key + "/local", "objects")
        self.assertIn("customer", [o["name"] for o in r["objects"]])
        d = self.m.db_gui_meta(self.key, self.key + "/local", "describe", name="customer")
        self.assertEqual(d["primary_key"], ["id"])
        ix = self.m.db_gui_meta(self.key, self.key + "/local", "columns")   # "Find table or column"
        self.assertIn(["customer", "id"], [r[:2] for r in ix["columns"]])
        self.assertFalse(ix["truncated"])


FAKE_SSH = """#!/usr/bin/env python3
import os, socket, sys, time
a = sys.argv[1:]
with open(os.environ["FAKE_SSH_ARGS"], "w") as f:
    f.write("\\n".join(a))
if os.environ.get("FAKE_SSH_FAIL"):
    sys.stderr.write("projects@bastion.example: Permission denied (publickey).\\n")
    sys.exit(255)
port = int(a[a.index("-L") + 1].split(":")[1])
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", port))
s.listen(5)
while True:
    c, _ = s.accept()
    c.close()
"""


class DbAnonymizationTest(DbBase):
    """An extension's anonymization rules rewrite agent results; a query selecting rows by personal data
    asks the human every time (dbanon.py)."""

    def setUp(self):
        super().setUp()
        self.payloads = []
        inner = self.m.ask

        def ask(kind, s, summary, payload, **kw):
            self.payloads.append((kind, payload))
            return inner(kind, s, summary, payload, **kw)
        self.m.ask = ask
        self.m._db_anon_cache.clear()
        self.hook_calls = []
        self.rules = None
        self.registered = False   # a hook that answers None (a database without rules)
        real_each = dbtools.extensions.each

        def each(attr):
            if attr == "db_anonymization":
                return [self.hook] if self.rules is not None or self.registered else []
            return real_each(attr)
        patcher = mock.patch.object(dbtools.extensions, "each", side_effect=each)
        patcher.start()
        self.addCleanup(patcher.stop)

    def hook(self, conn, read):
        self.hook_calls.append((conn, read("SELECT COUNT(*) FROM customer")))
        if isinstance(self.rules, Exception):
            raise self.rules
        return self.rules

    def personal_cards(self):
        return [p for k, p in self.payloads if k == "db_unmask" and p.get("personal_filter")]

    def test_personal_filter_asks_for_each_query_and_takes_no_grant(self):
        s = self.session()
        sql = "SELECT id FROM customer WHERE email LIKE 'a%'"
        r = self.q(s, "db_query", connection=self.key + "/prod", sql=sql)
        self.assertEqual(r["rows"], [[1]])
        self.q(s, "db_query", connection=self.key + "/prod", sql=sql)
        cards = self.personal_cards()
        self.assertEqual(len(cards), 2)                       # every time, no session grant
        self.assertTrue(all(c["_force_approval"] is True for c in cards))
        self.assertIn("email in a condition", cards[0]["personal_filter"][0])
        summary = [a[1] for a in self.asked if a[0] == "db_unmask"][0]
        self.assertIn("PERSONAL DATA to select rows", summary)
        self.assertIn("LIKE", summary)

    def test_a_policy_that_never_asks_to_unmask_still_asks_for_a_query_by_personal_data(self):
        self.m.policy["ask"] = []   # the security tree with every card switched off
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer WHERE email LIKE 'a%'")
        card = self.personal_cards()[0]
        self.assertFalse(self.m.auto_ok("db_unmask", card))
        self.assertTrue(self.m.auto_ok("db_unmask", {"connection": "x"}))   # what the policy says without the force

    def test_a_write_that_selects_rows_by_personal_data_forces_its_card(self):
        s = self.session()
        self.q(s, "db_execute", connection=self.key + "/prod",
               statements=[{"sql": "UPDATE customer SET note = 'x' WHERE email LIKE 'a%'"}])
        kind, p = [a for a in self.payloads if a[0] == "db_write_prod"][-1]
        self.assertTrue(p["_force_approval"])
        self.assertIn("email in a condition", p["personal_rows"][0])
        self.assertIn("PERSONAL DATA", [a[1] for a in self.asked if a[0] == "db_write_prod"][-1])
        self.q(s, "db_execute", connection=self.key + "/prod",
               statements=[{"sql": "UPDATE customer SET note = 'y' WHERE id = 1"},
                           {"sql": "INSERT INTO customer (id, email) VALUES (9, 'z@x.example')"}])
        kind, p = [a for a in self.payloads if a[0] == "db_write_prod"][-1]
        self.assertNotIn("_force_approval", p)
        self.assertNotIn("personal_rows", p)

    def test_declined_personal_filter_runs_nothing(self):
        s = self.session()
        ask = self.m.ask

        def decline_personal_filter(kind, *args, **kwargs):
            return ask(kind, *args, **kwargs) and kind != "db_unmask"

        with mock.patch.object(self.m, "ask", side_effect=decline_personal_filter), \
                self.assertRaisesRegex(ValueError, "nothing ran"):
            self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer ORDER BY email")
        self.assertEqual([kind for kind, *_ in self.asked], ["db_read_prod", "db_unmask"])
        self.assertEqual(len(self.personal_cards()), 1)
        with open(dbtools.AUDIT_FILE, encoding="utf-8") as f:
            audit = [json.loads(x) for x in f]
        self.assertNotIn("rows", audit[-1])

    def test_queries_revealing_no_value_and_dev_do_not_ask(self):
        s = self.session()
        for sql in ("SELECT id, email FROM customer WHERE email IS NOT NULL ORDER BY id",
                    "SELECT a.id FROM customer a JOIN customer b ON b.email = a.email",
                    "SELECT name FROM customer WHERE id = 2"):
            self.q(s, "db_query", connection=self.key + "/prod", sql=sql)
        self.q(s, "db_query", connection=self.key + "/local", sql="SELECT id FROM customer WHERE email LIKE 'a%'")
        self.assertEqual(self.personal_cards(), [])

    def test_production_unmask_does_not_skip_the_next_personal_filter_card(self):
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer", unmask=True)
        r = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT email FROM customer WHERE email LIKE 'a%'")
        self.assertEqual(r["rows"], [[dbtools.MASK]])
        self.assertEqual(len(self.personal_cards()), 1)

    def test_rule_columns_without_a_known_source_are_masked_and_guarded(self):
        self.rules = {"tables": {"customer": {"columns": {"name": {"op": "token", "prefix": "A_"}}}}}
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id, name FROM customer ORDER BY id")
        self.assertEqual(r["rows"][0], [1, dbtools.MASK])     # sqlite reports no source table: masked, not guessed
        self.assertEqual(self.personal_cards(), [])
        self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer WHERE name = 'Ann'")
        self.assertIn("name in a condition", self.personal_cards()[0]["personal_filter"][0])
        self.assertEqual(len(self.hook_calls), 1)              # the rules are kept between reads
        conn, rows = self.hook_calls[0]
        self.assertEqual((conn["name"], conn["cls"], rows), (self.key + "/prod", "prod", [[2]]))
        # a table the rules do not name: its `name` is no personal data
        self.m._db_anon_cache.clear()
        self.rules = {"tables": {"orders": {"columns": {"name": {"op": "mask"}}}}}
        r = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id, name FROM customer WHERE name = 'Ann'")
        self.assertEqual(r["rows"], [[1, "Ann"]])
        self.assertEqual(len(self.personal_cards()), 1)

    def test_failing_rules_fail_closed_and_are_kept_only_briefly(self):
        self.rules = RuntimeError("no table")
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id, name FROM customer ORDER BY id")
        self.assertEqual(r["rows"][0], [1, dbtools.MASK])     # every text column
        self.assertIn("could not be read", self.personal_cards()[0]["personal_filter"][0])
        self.assertEqual(len(self.hook_calls), 1)              # one read per statement (2026-11-22 review: was 2)
        self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer")
        self.assertEqual(len(self.hook_calls), 1)              # the failure is kept ANON_FAIL_S ...
        self.assertEqual(len(self.personal_cards()), 2)        # ... and every read asks
        self.age_rules(dbtools.ANON_FAIL_S + 1)
        self.rules = {"tables": {"customer": "nonsense"}}       # malformed: the same
        self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer")
        self.assertEqual(len(self.hook_calls), 2)              # then tried again
        self.assertEqual(len(self.personal_cards()), 3)

    def age_rules(self, seconds):
        for key, hit in list(self.m._db_anon_cache.items()):
            self.m._db_anon_cache[key] = (hit[0] - seconds,) + hit[1:]

    def test_an_agents_schema_cannot_pick_the_rules_away(self):
        """2026-11-21 review: `schema` chose the database whose rules applied - one without rules (or the
        information_schema) left a test connection unmasked and a prod one without its rule columns."""
        self.rules = {"tables": {"customer": {"columns": {"name": {"op": "mask"}}}}}
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/test", schema="information_schema",
                   sql="SELECT name FROM customer WHERE name = 'Ann'")
        self.assertEqual(r["rows"], [[dbtools.MASK]])
        self.assertEqual(len(self.personal_cards()), 1)
        dbs = sorted(conn["database"] for conn, _ in self.hook_calls)
        self.assertEqual(dbs, sorted([self.dbs["test"], "information_schema"]))   # the connection's own and the schema's

    def test_a_write_that_copies_personal_data_forces_its_card_and_drops_the_cached_rules(self):
        self.rules = {"tables": {"customer": {"columns": {"name": {"op": "mask"}}}}}
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer")
        calls = len(self.hook_calls)
        self.q(s, "db_execute", connection=self.key + "/prod",
               statements=[{"sql": "UPDATE customer SET note = (name LIKE 'A%') WHERE id > 0"}])
        kind, p = [a for a in self.payloads if a[0] == "db_write_prod"][-1]
        self.assertTrue(p["_force_approval"])
        self.assertIn("copied or computed", p["personal_rows"][-1])
        self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT id FROM customer")
        self.assertEqual(len(self.hook_calls), calls + 1)   # the write may have made a view: rules read again

    def test_a_computed_column_over_a_guarded_table_and_a_masked_expressions_null(self):
        """2026-11-21 review: ORD(SUBSTR(msg, 1, 1)) over a table whose rows a dump deletes came back as numbers;
        CASE WHEN email LIKE 'a%' THEN 1 END answered through its NULL."""
        rules = {"tables": {"t_log": {"drop_rows": [{"all": True}]},
                            "customer": {"columns": {"email": {"op": "mask"}}}}}
        computed = {"name": "o", "type": "long", "org": "", "org_table": "", "org_inst": "", "org_db": ""}
        rid, ctx = self.plan("SELECT ORD(SUBSTR(msg, 1, 1)) AS o FROM t_log", [computed], [[106]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[dbtools.MASK]])
        self.assertEqual(ctx["guarded"], ["t_log"])
        cols = [self.col("id", "id", "customer", typ="long"), dict(computed, name="c"),
                self.col("email", "email", "customer")]
        rid, _ = self.plan("SELECT id, CASE WHEN email LIKE 'a%' THEN 1 END AS c, email FROM customer", cols,
                           [[1, 1, "ann@example.com"], [2, None, None]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"],
                         [[1, dbtools.MASK, dbtools.MASK], [2, dbtools.MASK, None]])   # a source column's NULL stays

    def test_a_star_of_a_union_and_the_statement_texts_of_system_tables_are_masked(self):
        """2026-11-22 review: a * of a UNION branch renames personal columns (`SELECT ORD(SUBSTR(b, 1, 1)) FROM
        (SELECT 0 a, '' b … UNION ALL SELECT * FROM customer) d`) - MySQL reports no source table after the
        materialization; PROCESSLIST.INFO holds other sessions' literals."""
        rules = {"tables": {"customer": {"columns": {"email": {"op": "mask"}}}}}
        sql = ("SELECT a, ORD(SUBSTR(b, 1, 1)) AS o FROM (SELECT 0 AS a, '' AS b FROM dual WHERE 0 "
               "UNION ALL SELECT * FROM customer) d")
        cols = [{"name": "a", "type": "long", "org": "a", "org_table": "", "org_inst": "d", "org_db": ""},
                {"name": "o", "type": "long", "org": "", "org_table": "", "org_inst": "", "org_db": ""}]
        rid, ctx = self.plan(sql, cols, [[1, 106]], rules)
        self.assertTrue(ctx["blind"])
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[dbtools.MASK, dbtools.MASK]])
        sql = "SELECT ID, INFO FROM information_schema.PROCESSLIST"
        cols = [self.col("ID", "ID", "PROCESSLIST", db="information_schema", typ="long"),
                self.col("INFO", "INFO", "PROCESSLIST", db="information_schema")]
        rid, ctx = self.plan(sql, cols, [[7, "UPDATE customer SET email = 'jan@x.example'"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[7, dbtools.MASK]])
        self.assertTrue(self.m._db_anon_ctx({"name": self.key + "/prod", "cls": "prod", "engine": "mysql"},
                                            sql + " WHERE INFO LIKE '%jan%'", None)["reasons"])

    def test_unknown_tables_fail_closed_and_lock_texts_are_masked(self):
        """2026-11-22 third review: a read whose tables cannot be read strictly (an index hint, LATERAL) gets no
        rules of its tables - it asks and every text column is masked; the statement texts of THREADS / DATA_LOCKS are masked
        whatever their type."""
        rules = {"tables": {"customer": {"columns": {"email": {"op": "mask"}}}}}
        c = {"name": self.key + "/prod", "cls": "prod", "engine": "mysql", "database": "shop"}
        sql = "SELECT id, email FROM customer USE INDEX (ix_mail) WHERE id = 1"
        cols = [self.col("id", "id", "customer", typ="long"), self.col("email", "email", "customer")]
        rid, ctx = self.plan(sql, cols, [[1, "jan@x.example"]], rules)
        self.assertIn("cannot be read", ctx["error"])
        self.assertTrue(ctx["reasons"])
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[1, dbtools.MASK]])   # every text column
        self.assertEqual(self.m._db_anon_ctx(c, "SELECT id FROM customer WHERE id = 1", None)["error"], "")
        sql = "SELECT THREAD_ID, PROCESSLIST_INFO FROM performance_schema.threads"
        cols = [self.col("THREAD_ID", "THREAD_ID", "threads", db="performance_schema", typ="long"),
                self.col("PROCESSLIST_INFO", "PROCESSLIST_INFO", "threads", db="performance_schema", typ="blob")]
        rid, ctx = self.plan(sql, cols, [[7, "UPDATE customer SET email = 'jan@x.example'"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[7, dbtools.MASK]])

    def test_fourth_review_errors_statistics_and_comma_joins(self):
        """2026-11-22 fourth review: PostgreSQL's DETAIL carries a failing row unquoted; pg_statistic holds column
        values; a comma table after a JOIN's ON was left out of the tables, so another database's rules were not read."""
        self.assertEqual(dbtools.mask_literals('ERROR:  null value in column "id" violates not-null constraint\n'
                                               'DETAIL:  Failing row contains (null, jan, jan@x.example).'),
                         'ERROR:  null value in column "••••" violates not-null constraint')
        self.assertNotIn("jan", dbtools.mask_literals("Key (login)=(jan) already exists."))
        rules = {"tables": {"customer": {"columns": {"email": {"op": "mask"}}}}}
        sql = "SELECT starelid, stavalues1 FROM pg_statistic"
        cols = [self.col("starelid", "starelid", "pg_statistic", db="", typ="long"),
                self.col("stavalues1", "stavalues1", "pg_statistic", db="")]
        rid, _ = self.plan(sql, cols, [[7, "{jan,eva}"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[7, dbtools.MASK]])
        c = {"name": self.key + "/prod", "cls": "prod", "engine": "mysql", "database": "shop"}
        self.assertIn("other", self.m._db_anon_dbs(c, None, "SELECT u.email FROM t_a a JOIN t_b b ON a.id = b.id, "
                                                            "other.customer u WHERE u.email LIKE 'j%'"))

    def test_a_nested_read_over_a_rule_table_asks(self):
        """2026-11-22 strict gate (after six reviews kept finding nesting bypasses, e.g. `'' || zone e FROM (SELECT
        email AS zone …) a ORDER BY e`): a subquery, CTE, derived table or set operation over a table with rules asks;
        over other tables and flat reads the scan decides as before."""
        rules = {"tables": {"customer": {"columns": {"email": {"op": "mask"}}}}}
        cols = [self.col("id", "id", "customer", typ="long")]
        for sql in ("SELECT id, '' || zone e FROM (SELECT id, email AS zone FROM customer) a ORDER BY e",
                    "SELECT id FROM t_order o WHERE EXISTS (SELECT 1 FROM customer c WHERE c.id = o.cid)",
                    "WITH c AS (SELECT id FROM customer) SELECT id FROM c",
                    "SELECT id FROM customer UNION SELECT id FROM t_order"):
            with self.subTest(sql=sql):
                _, ctx = self.plan(sql, cols, [[1]], rules)
                self.assertIn("nested query", ctx["reasons"][0])
        for sql in ("SELECT id, email FROM customer WHERE id = 3",
                    "SELECT o.id FROM t_order o WHERE o.total > (SELECT AVG(total) FROM t_order)"):
            with self.subTest(sql=sql):
                _, ctx = self.plan(sql, cols, [[1]], rules)
                self.assertEqual(ctx["reasons"], [])

    def test_an_unread_table_list_fails_closed_without_rules_of_the_default_database(self):
        """2026-11-23 seventh review: `FROM (shop.t_user)` on a connection whose default database has no rules read
        no rules at all (the other database was never named) and ran unmasked; it fails closed now."""
        c = {"name": self.key + "/test", "cls": "test", "engine": "mysql", "database": "other"}
        self.registered = True   # the extension answers, the default database has no rules
        with mock.patch.object(self.m, "_db_anon_rules_of", return_value=(None, "")):
            for sql in ("SELECT id, surname FROM (shop.t_user) WHERE id = 5",
                        "SELECT id FROM shop.t_user PARTITION (p0) WHERE surname LIKE 'a%'"):
                with self.subTest(sql=sql):
                    self.assertIn("cannot be read", self.m._db_anon_rules(c, None, None, sql)[1])
            self.assertEqual(self.m._db_anon_rules(c, None, None, "SELECT id FROM t_x WHERE id = 5"), (None, ""))

    def test_system_text_of_table_lock_waits_is_masked(self):
        self.assertIn("waiting_query", dbtools.SYSTEM_TEXT["schema_table_lock_waits"])
        self.assertIn("waiting_query", dbtools.SYSTEM_TEXT["x$schema_table_lock_waits"])

    def test_the_write_sample_of_a_table_whose_rows_a_dump_deletes_is_masked(self):
        """2026-11-22 review: the agent's rows before -> after of a write masked only rule columns and mask words."""
        c = {"name": self.key + "/prod", "cls": "prod", "engine": "mysql", "database": "shop"}
        st = [{"sql": "UPDATE customer SET note = 'x' WHERE id = 1"}]
        with mock.patch.object(self.m, "_db_worker", return_value=mock.Mock(call=lambda *a, **k: {"rows": [[2]]})):
            self.rules = {"tables": {"customer": {"drop_rows": [{"all": True}]}}}
            self.assertTrue(self.m._db_sample_masks_all(c, st, None))
            self.m._db_anon_cache.clear()
            self.rules = {"tables": {"customer": {"columns": {"name": {"op": "mask"}}}}}
            self.assertFalse(self.m._db_sample_masks_all(c, st, None))   # its rule columns are masked by name
            self.m._db_anon_cache.clear()
            self.rules = RuntimeError("timeout")
            self.assertTrue(self.m._db_sample_masks_all(c, st, None))

    def test_a_user_variable_asks(self):
        s = self.session()
        try:   # the test database (SQLite) reads @x as a parameter: the card is what counts
            self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT @x AS v")
        except dbtools.DbError:
            pass
        self.assertIn("user variable", self.personal_cards()[0]["personal_filter"][0])

    def test_a_rule_table_of_another_database_is_masked(self):
        """A view or table with rules read from another database (`shop2.V_USER`): the rules are merged by
        table, so any rule table of another database is masked, mask_all or drop_rows alike."""
        rules = {"tables": {"v_people": {"mask_all": True}, "t_log": {"drop_rows": [{"all": True}]}}}
        cols = [self.col("x", "x", "v_people", db="archive"), self.col("msg", "msg", "t_log", db="archive"),
                self.col("title", "title", "t_product", db="archive")]
        rid, _ = self.plan("SELECT v.x, l.msg, p.title FROM archive.v_people v, archive.t_log l, archive.t_product p",
                           cols, [["Jan", "jan@x.example", "Chair"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[dbtools.MASK, dbtools.MASK, "Chair"]])

    def test_the_rules_of_the_connections_own_database_are_read_without_a_schema(self):
        """PostgreSQL / Oracle / SQL Server take the schema as a search path: the connection's own database must
        not become one."""
        self.rules = {"tables": {"customer": {"columns": {"name": {"op": "mask"}}}}}
        seen = []
        c = {"name": self.key + "/prod", "cls": "prod", "engine": "postgres", "database": "shop"}

        def call(*a, **k):
            seen.append(k.get("schema"))
            return {"rows": [[2]]}
        with mock.patch.object(self.m, "_db_worker", return_value=mock.Mock(call=call)):
            self.m._db_anon_rules(c, "reporting", None, "SELECT 1")
        self.assertEqual(seen, [None, "reporting"])

    def set_mask(self, name, mask):
        d = self.m._db_store()
        for cc in d["connections"]:
            if cc["name"] == name:
                cc["mask"] = mask
        self.m._db_save(d)

    def test_a_test_database_with_rules_is_masked_without_mask_test(self):
        self.rules = {"tables": {"customer": {"columns": {"name": {"op": "mask"}}}}}
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT name FROM customer WHERE name = 'Ann'")
        self.assertEqual(r["rows"], [[dbtools.MASK]])          # mask_test off (the default): the rules still apply
        self.assertEqual(len(self.personal_cards()), 1)        # and a query by personal data asks
        self.assertEqual(len(self.hook_calls), 1)
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT email FROM customer WHERE id = 1")
        self.assertEqual(len(self.hook_calls), 1)              # kept ANON_TTL_S
        conns = self.q(s, "db_connections")["connections"]
        self.assertTrue([c for c in conns if c["name"] == self.key + "/test"][0]["masked"])
        self.q(s, "db_execute", connection=self.key + "/test",
               statements=[{"sql": "UPDATE customer SET note = 'x' WHERE name = 'Ann'"}])
        kind, p = [a for a in self.payloads if a[0] == "db_write_test"][-1]
        self.assertTrue(p["_force_approval"])

    def test_the_listing_says_rules_decide_until_the_first_read(self):
        # 2026-11-25: a verification session read "masked": false for a test database whose rules then masked
        # eight columns - the listing does not read the database, so it says the rules decide
        self.rules = {"tables": {"customer": {"columns": {"name": {"op": "mask"}}}}}
        s = self.session()
        test = lambda: [c for c in self.q(s, "db_connections")["connections"] if c["name"] == self.key + "/test"][0]
        before = test()
        self.assertFalse(before["masked"])
        self.assertIn("anonymization rules", before["mask_rules"])
        self.assertEqual(self.hook_calls, [], "a listing never reads the rules")
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT name FROM customer WHERE id = 1")
        after = test()
        self.assertTrue(after["masked"])
        self.assertNotIn("mask_rules", after)
        prod = [c for c in self.q(s, "db_connections")["connections"] if c["name"] == self.key + "/prod"][0]
        self.assertNotIn("mask_rules", prod)

    def test_a_test_database_without_rules_stays_unmasked(self):
        self.registered = True
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT name, email FROM customer WHERE name = 'Ann'")
        self.assertEqual(r["rows"], [["Ann", "ann@example.com"]])
        self.assertEqual(self.personal_cards(), [])
        self.q(s, "db_query", connection=self.key + "/test", sql="SELECT name FROM customer WHERE id = 1")
        self.assertEqual(len(self.hook_calls), 1)              # None is kept too: one rules read per ANON_TTL_S
        conns = self.q(s, "db_connections")["connections"]
        self.assertFalse([c for c in conns if c["name"] == self.key + "/test"][0]["masked"])
        self.assertNotIn("mask_rules", [c for c in conns if c["name"] == self.key + "/test"][0], "known: no rules")

    def test_the_connections_own_mask_or_the_policy_turns_the_rules_off_on_test(self):
        self.rules = {"tables": {"customer": {"columns": {"name": {"op": "mask"}}}}}
        self.set_mask(self.key + "/test", False)
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT name FROM customer WHERE name = 'Ann'")
        self.assertEqual((r["rows"], self.hook_calls, self.personal_cards()), ([["Ann"]], [], []))
        self.set_mask(self.key + "/test", None)
        with mock.patch.object(self.m, "policy", dict(self.m.policy, db_masking=False)):
            r = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT name FROM customer WHERE name = 'Ann'")
        self.assertEqual((r["rows"], self.hook_calls), ([["Ann"]], []))

    def test_unreadable_rules_on_test_fail_closed(self):
        self.rules = RuntimeError("timeout")
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT id, name FROM customer WHERE id = 1")
        self.assertEqual(r["rows"], [[1, dbtools.MASK]])
        self.assertIn("could not be read", self.personal_cards()[0]["personal_filter"][0])

    def test_an_agent_may_ask_to_unmask_a_test_database_with_rules(self):
        self.rules = {"tables": {"customer": {"columns": {"email": {"op": "mask"}}}}}
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT email FROM customer WHERE id = 1",
                   unmask=True)
        self.assertEqual(r["rows"], [["ann@example.com"]])
        self.assertTrue([p for k, p in self.payloads if k == "db_unmask" and not p.get("personal_filter")])

    def test_mask_test_still_masks_a_test_database_without_rules(self):
        self.registered = True
        common.write_json(dbtools.CONFIG_FILE, {"mask_test": True})
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/test", sql="SELECT email FROM customer WHERE id = 1")
        self.assertEqual(r["rows"], [[dbtools.MASK]])          # the mask words, as before

    def plan(self, sql, cols, rows, rules, schema="shop"):
        """The agent's page of a synthetic MySQL result (columns with driver-reported sources)."""
        self.rules = rules
        self.m._db_anon_cache.clear()
        c = {"name": self.key + "/prod", "cls": "prod", "engine": "mysql", "database": "shop"}
        with mock.patch.object(self.m, "_db_worker", return_value=mock.Mock(call=lambda *a, **k: {"rows": [[2]]})):
            ctx = self.m._db_anon_ctx(c, sql, None)
        masked = self.m._db_mask_cols(c, sql, cols, "mysql", rows, ctx)
        masked, anon, rowmask = self.m._db_anon_plan(cols, rows, ctx, masked)
        rid = self.m._db_cache("sess", c, {"columns": cols, "rows": rows}, masked, anon, rowmask)
        return rid, ctx

    @staticmethod
    def col(name, org, table, inst=None, db="shop", typ="var_string"):
        return {"name": name, "type": typ, "org": org, "org_table": table, "org_inst": inst or table, "org_db": db}

    def test_rules_rewrite_values_by_source_table_and_column(self):
        rules = {"tables": {"T_User": {"columns": {
            "firstName": {"op": "token", "prefix": "A_"}, "login": {"op": "email", "domain": "anon.example", "when": {"like": "%@%"}},
            "phone": {"op": "const", "value": "555000000"}, "socialId": {"op": "column", "column": "id"},
            "email": {"op": "email", "domain": "anon.example", "when": {"like": "%@%"}}}},
            "t_order_note": {"columns": {}, "drop_rows": [{"column": "name", "equals": "draft"}]},
            "v_people": {"mask_all": True}}}
        cols = [self.col("id", "id", "T_USER", "u", typ="long"), self.col("f", "firstName", "T_USER", "u"),
                self.col("login", "login", "T_USER", "u"), self.col("phone", "phone", "T_USER", "u"),
                self.col("socialId", "socialId", "T_USER", "u"), self.col("email", "email", "T_USER", "u"),
                self.col("title", "title", "t_product", "p")]
        rows = [[1, "Jan", "jan@shop.example", "+420601", "fb-9", "admin", "Mug"],
                [2, None, "eva", None, None, "eva@shop.example", "Cup"]]
        rid, _ = self.plan("SELECT u.id, u.firstName AS f, u.login, u.phone, u.socialId, u.email, p.title "
                           "FROM T_USER u JOIN t_product p ON p.id = u.id", cols, rows, rules)
        v = self.m._db_view(rid, 0, 10, "mcp")
        r0, r1 = v["rows"]
        self.assertEqual(r0[0], 1)
        self.assertRegex(r0[1], r"^A_[0-9a-f]{8}$")
        self.assertRegex(r0[2], r"^[0-9a-f]{16}@anon\.example$")
        self.assertEqual(r0[3:5], ["555000000", "1"])
        self.assertEqual(r0[5], "admin")            # no e-mail: its rule keeps it like the dump, no mask word over it
        self.assertEqual(r0[6], "Mug")
        self.assertEqual(r1[1:5], [None, "eva", None, None])   # NULL stays NULL; login without @ is no e-mail
        self.assertRegex(r1[5], r"@anon\.example$")
        self.assertEqual(v["anonymized_columns"], ["f", "login", "phone", "socialId", "email"])
        self.assertNotIn("jan", json.dumps(v))
        # db_cell gives the anonymized value too, the GUI the raw one
        s = mock.Mock(id="sess")
        self.m._db_results[rid]["owner"] = "sess"
        cell = self.m._db_tool(s, "db_cell", {"result_id": rid, "row": 0, "column": "login"}, {})
        self.assertEqual(cell["value"], r0[2])
        self.assertEqual(self.m._db_view(rid, 0, 10, "gui")["rows"][0][2], "jan@shop.example")

    def test_the_rules_decide_a_mask_word_column_of_a_table_they_cover(self):
        """2026-11-30: a colleague still got •••• from the old name masking on tables the GDPR rules cover -
        phone / street columns the dump keeps readable stayed masked, with no way to see them anonymized."""
        rules = {"tables": {"T_USER": {"columns": {
            "firstName": {"op": "token", "prefix": "A_"},
            "password": {"op": "const", "value": "x", "when": {"like": "plain:%"}}}}}}
        c = self.col
        cols = [c("id", "id", "T_USER", "u", typ="long"), c("firstName", "firstName", "T_USER", "u"),
                c("phone", "phone", "T_USER", "u"), c("street", "street", "T_USER", "u"),
                c("password", "password", "T_USER", "u"), c("salt", "salt", "T_USER", "u"),
                c("phone", "phone", "T_OTHER", "o"), c("label", "label", "", "", typ="var_string")]
        rows = [[1, "Jan", "+420601", "Main 1", "h4sh", "s4lt", "+420777", "Jan +420601"]]
        rid, _ = self.plan("SELECT u.id, u.firstName, u.phone, u.street, u.password, u.salt, o.phone, "
                           "CONCAT(u.firstName, ' ', u.phone) AS label FROM T_USER u JOIN T_OTHER o ON o.id = u.id",
                           cols, rows, rules)
        v = self.m._db_view(rid, 0, 10, "mcp")
        r0 = v["rows"][0]
        self.assertRegex(r0[1], r"^A_[0-9a-f]{8}$")
        self.assertEqual(r0[2:4], ["+420601", "Main 1"])   # the rules leave them: the dump keeps them readable
        self.assertEqual(r0[4:6], [dbtools.MASK] * 2)        # credentials stay masked, also when a rule keeps the value
        self.assertEqual(r0[6], dbtools.MASK)                # a table without rules: the mask words, as before
        self.assertEqual(r0[7], dbtools.MASK)                # computed over personal data
        self.assertEqual(v["masked_columns"], ["salt", "phone", "label"])
        self.assertEqual(v["anonymized_columns"], ["firstName", "password"])
        # a set operation: the reported source is one branch's - the mask words stay
        rid, _ = self.plan("SELECT u.phone FROM T_USER u UNION SELECT o.phone FROM T_OTHER o",
                           [c("phone", "phone", "T_USER", "u")], [["+420777"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[dbtools.MASK]])

        def shown(sql, col, value="RAW", words=None):
            if words is not None:
                common.write_json(dbtools.CONFIG_FILE, {"mask_words": words})
            rid, _ = self.plan(sql, [col], [[value]], rules)
            return self.m._db_view(rid, 0, 10, "mcp")["rows"][0][0]
        # independent review: a renamed column's reported source may be the alias - never unmasked by the rules
        self.assertEqual(shown("SELECT d.phone FROM (SELECT password AS phone FROM T_USER LIMIT 5) d",
                               c("phone", "phone", "T_USER", "d")), dbtools.MASK)
        self.assertEqual(shown("WITH x AS (SELECT password AS phone FROM T_USER) SELECT phone FROM x",
                               c("phone", "phone", "T_USER", "x")), dbtools.MASK)
        self.assertEqual(shown("SELECT u.password AS phone FROM T_USER u GROUP BY u.password ORDER BY 1",
                               c("phone", "phone", "T_USER", "u")), dbtools.MASK)
        self.assertEqual(shown("SELECT u.phone AS p FROM T_USER u", c("p", "phone", "T_USER", "u")), dbtools.MASK)
        # second review: a string alias or a parenthesized query proves no bare column; TABLE rows nest
        for sql in ("(SELECT u.password AS phone FROM T_USER u GROUP BY u.password ORDER BY 1)",
                    "SELECT u.password AS 'phone' FROM T_USER u", 'SELECT u.password "phone" FROM T_USER u',
                    "SELECT u.password phone FROM T_USER u", "SELECT phone FROM (TABLE T_USER) d",
                    "SELECT *, u.password AS 'phone' FROM T_USER u"):
            self.assertEqual(shown(sql, c("phone", "phone", "T_USER", "u")), dbtools.MASK, sql)
        self.assertEqual(shown("SELECT * FROM T_USER", c("phone", "phone", "T_USER")), "RAW")
        self.assertEqual(shown("SELECT u.id, u.phone FROM T_USER u", c("phone", "phone", "T_USER", "u")), "RAW")
        # another or an unreported database (PostgreSQL schemas, a connection without a default database)
        self.assertEqual(shown("SELECT phone FROM T_USER", c("phone", "phone", "T_USER", db="")), dbtools.MASK)
        self.assertEqual(shown("SELECT l.phone FROM T_USER l JOIN other.T_X x ON x.id = l.id",
                               c("phone", "phone", "T_USER", "l")), dbtools.MASK)
        # a word added only in Settings › Databases keeps masking; a built-in personal one yields to the rules
        self.assertEqual(shown("SELECT apiKey FROM T_USER", c("apiKey", "apiKey", "T_USER"),
                               words=["apikey"] + list(dbtools.mask_words())), dbtools.MASK)
        self.assertEqual(shown("SELECT phone FROM T_USER", c("phone", "phone", "T_USER")), "RAW")
        # an extension's credential word too
        with mock.patch.object(dbtools.extensions, "items",
                               side_effect=lambda a: ["apikey"] if a in ("MASK_WORDS", "SECRET_WORDS") else []):
            common.write_json(dbtools.CONFIG_FILE, {})
            self.assertEqual(shown("SELECT apiKey FROM T_USER", c("apiKey", "apiKey", "T_USER")), dbtools.MASK)

    def test_rows_a_dump_deletes_views_other_databases_and_self_joins(self):
        rules = {"tables": {"t_user": {"columns": {"socialid": {"op": "column", "column": "id"}}},
                            "t_order_note": {"columns": {}, "drop_rows": [{"column": "name", "equals": "draft"}]},
                            "v_people": {"mask_all": True}}}
        cols = [self.col("name", "name", "t_order_note", "d"), self.col("value", "value", "t_order_note", "d"),
                self.col("x", "x", "v_people"), self.col("socialId", "socialId", "t_user", "other_db_u", db="archive")]
        rows = [["draft", "{secret}", "p", "sn-1"], ["note", "kept", "q", "fb-2"]]
        rid, _ = self.plan("SELECT d.name, d.value, v.x, a.socialId FROM t_order_note d, v_people v, archive.t_user a",
                           cols, rows, rules)
        v = self.m._db_view(rid, 0, 10, "mcp")
        self.assertEqual(v["rows"][0][:2], [dbtools.MASK, dbtools.MASK])   # the deleted row
        self.assertEqual(v["rows"][1][:2], ["note", "kept"])
        self.assertEqual([r[2] for r in v["rows"]], [dbtools.MASK, dbtools.MASK])   # a fully anonymized view
        self.assertEqual([r[3] for r in v["rows"]], [dbtools.MASK, dbtools.MASK])   # another database: rules unknown
        # the condition's column not in the result: every row of the table is masked
        rid, _ = self.plan("SELECT d.value FROM t_order_note d", [self.col("value", "value", "t_order_note", "d")],
                           [["kept"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[dbtools.MASK]])
        # a self-join: the two `id` siblings are told apart by the instance, an ambiguous one masks
        cols = [self.col("id", "id", "t_user", "a", typ="long"), self.col("id", "id", "t_user", "b", typ="long"),
                self.col("socialId", "socialId", "t_user", "a"), self.col("socialId", "socialId", "t_user", "b")]
        rid, _ = self.plan("SELECT a.id, b.id, a.socialId, b.socialId FROM t_user a JOIN t_user b ON b.id = a.id + 1",
                           cols, [[1, 2, "sn-1", "fb-2"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"], [[1, 2, "1", "2"]])
        cols = [self.col("id", "id", "t_user"), self.col("id", "id", "t_user"), self.col("socialId", "socialId", "t_user")]
        rid, _ = self.plan("SELECT * FROM t_user, t_user", cols, [[1, 2, "sn-1"]], rules)
        self.assertEqual(self.m._db_view(rid, 0, 10, "mcp")["rows"][0][2], dbtools.MASK)

    def test_an_inner_alias_reported_as_the_source_stays_masked(self):
        """MySQL reports `x` as the source column of `SELECT d.x FROM (SELECT email AS x ...) d` - with or
        without an extension's rules the alias must not let the value through."""
        for rules in (None, {"tables": {"customer": {"columns": {"login": {"op": "token"}}}}}):
            cols = [self.col("x", "x", "customer", "d"), self.col("id", "id", "customer", "d"),
                    self.col("n", "n", "customer", "d", typ="long")]
            rid, ctx = self.plan("SELECT d.x, d.id, d.n FROM (SELECT email AS x, login AS id, LENGTH(login) AS n "
                                 "FROM customer) d", cols, [["a@x.example", "jan", 3]],
                                 rules if rules else {"tables": {}})
            row = self.m._db_view(rid, 0, 10, "mcp")["rows"][0]
            self.assertEqual(row[0], dbtools.MASK, rules)
            if rules:
                self.assertEqual(row[1:], [dbtools.MASK, dbtools.MASK])


class DbSshTest(DbBase):
    """IDEA's SSH/SSL tab: Piper runs `ssh -N -L` itself (a fake ssh listens on the forwarded port)."""

    def setUp(self):
        so = socket.socket()   # the fake ssh listens on the forwarded port
        try:
            so.bind(("127.0.0.1", 0))
        except OSError as e:
            self.skipTest("cannot bind a socket here: %s" % e)
        finally:
            so.close()
        super().setUp()
        self.bin = os.path.join(_env.ROOT, "fake-ssh")
        with open(self.bin, "w") as f:
            f.write(FAKE_SSH)
        os.chmod(self.bin, 0o755)
        self.args = os.path.join(_env.ROOT, "fake-ssh.args")
        os.environ.update(PIPER_SSH_BIN=self.bin, FAKE_SSH_ARGS=self.args)
        os.environ.pop("FAKE_SSH_FAIL", None)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("PIPER_SSH_BIN", "FAKE_SSH_ARGS", "FAKE_SSH_FAIL")])
        self.name = self.key + "/test/ssh"
        self.m.db_gui_save(self.key, {"name": self.name, "cls": "test", "engine": "mysql", "database": self.dbs["test"],
                                      "user": "u", "ssh": {"host": "bastion.example", "user": "projects", "port": 2222},
                                      "host": "localhost", "port": 3306}, "pw-ssh")
        d = common.read_json(dbtools.CONN_FILE, {})   # the editor offers real engines; the test double is sqlite
        for c in d["connections"]:
            if c["name"] == self.name:
                c["engine"] = "sqlite"
        common.write_json(dbtools.CONN_FILE, d)
        self.addCleanup(lambda: self.m.db_gui_tunnel(self.key, self.name, "close"))

    def conn(self):
        return [c for g in self.m.db_gui_all()["projects"] for c in g["connections"] if c["name"] == self.name][0]

    def test_spec_refuses_injection_and_foreign_keys(self):
        for bad in ({"host": "-oProxyCommand=x"}, {"host": "a b"}, {"host": "h", "user": "-x"}, {"host": "h", "port": 0},
                    {"host": "h", "key": "/etc/passwd"}, {"host": "h", "key": "~/.ssh/../.bashrc"}):
            with self.assertRaises(dbtools.DbError, msg=bad):
                dbtools.ssh_spec(bad)
        self.assertEqual(dbtools.ssh_spec({"host": "bastion.example.com", "port": "22", "user": "projects", "key": "$USER_HOME$/.ssh/id_ed25519"}),
                         {"host": "bastion.example.com", "user": "projects", "key": "~/.ssh/id_ed25519"})

    def test_command(self):
        c = {"name": "x", "engine": "mysql", "host": "127.0.0.1", "port": 3306,
             "ssh": {"host": "bastion.example.com", "user": "projects", "key": "~/.ssh/id_ed25519"}}
        cmd = dbtools.ssh_command(c, 43400)
        self.assertIn("BatchMode=yes", cmd)
        self.assertIn("ExitOnForwardFailure=yes", cmd)
        self.assertEqual(cmd[-4:], ["-L", "127.0.0.1:43400:127.0.0.1:3306", "--", "bastion.example.com"])
        self.assertEqual(cmd[cmd.index("-i") + 1], os.path.expanduser("~/.ssh/id_ed25519"))

    def test_open_use_close(self):
        c = self.conn()
        self.assertEqual((c["reach"], c["tunnel"]["env"], c["tunnel"]["target"], c["tunnel"]["state"]),
                         ("ssh", "ssh", "projects@bastion.example:2222", "closed"))
        self.assertEqual(c["host"], "localhost:3306")   # as the SSH server sees it: allowed for test behind ssh
        self.assertEqual(c["def"]["ssh"], {"host": "bastion.example", "user": "projects", "port": 2222})   # Edit reopens it as ssh
        r = self.m.db_gui_meta(self.key, self.name, "objects")
        self.assertIn("customer", [o["name"] for o in r["objects"]])
        self.assertEqual(self.conn()["tunnel"]["state"], "open")
        with open(self.args) as f:
            argv = f.read().split("\n")
        self.assertIn("-p", argv)
        self.assertEqual(argv[-1], "bastion.example")
        port = int(argv[argv.index("-L") + 1].split(":")[1])
        self.assertFalse(dbtools.port_free(port))
        self.m.db_gui_tunnel(self.key, self.name, "close")
        self.assertEqual(self.conn()["tunnel"]["state"], "closed")
        for _ in range(20):
            if dbtools.port_free(port):
                break
            time.sleep(0.1)
        self.assertTrue(dbtools.port_free(port))   # Piper's ssh is gone

    def test_console_cancel_while_ssh_connecting_stops_before_worker_dispatch(self):
        """A09-14: run the real SSH opening loop with only its ssh binary substituted."""
        release = os.path.join(_env.ROOT, "ssh-cancel-release")
        if os.path.exists(release): os.unlink(release)
        with open(self.bin, "w") as script:
            script.write(FAKE_SSH.replace('port = int(', 'while not os.path.exists(%r): time.sleep(.02)\nport = int(' % release))
        out = {}
        def run():
            try:
                out["result"] = self.m.db_gui_query(self.key, self.name, "SELECT 68101", request_tag="ssh-preparing")
            except Exception as error:
                out["error"] = error
        thread = threading.Thread(target=run); thread.start()
        try:
            deadline = time.time() + 10
            while time.time() < deadline and not self.m._db_tunnels:
                time.sleep(.02)
            self.assertTrue(any(t.get("state") == "connecting" for t in self.m._db_tunnels.values()))
            self.assertEqual(self.m.db_gui_cancel(self.key, self.name, request_tag="ssh-preparing")["cancelled"], 1)
            thread.join(2)
            self.assertFalse(thread.is_alive(), "Cancel must leave the SSH preparation wait promptly")
            self.assertIn("cancelled", str(out.get("error")), out)
            self.assertFalse(any(k[0] == self.name for k in self.m._db_workers), "cancelled preparation allocated a SQL worker")
            self.assertFalse(self.m._db_gui_requests)
        finally:
            with open(release, "w"): pass
            thread.join(10)
        self.assertEqual(self.m.db_gui_query(self.key, self.name, "SELECT 68102", request_tag="ssh-preparing")["rows"], [[68102]])

    def test_edit_closes_the_tunnel(self):
        self.m.db_gui_meta(self.key, self.name, "objects")
        self.assertEqual(self.conn()["tunnel"]["state"], "open")
        d = self.conn()["def"]
        self.m.db_gui_save(self.key, dict(d, engine="mysql", host="127.0.0.1"))   # the fixed DB host must take effect
        self.assertEqual(self.conn()["tunnel"]["state"], "closed")

    def test_concurrent_opens_start_one_ssh(self):
        import threading
        c = [x for x in self.m._db_defs(self.key, self.root) if x["name"] == self.name][0]
        ports, errs = [], []

        def go():
            try:
                ports.append(self.m._db_ssh_open(c, None))
            except Exception as e:   # noqa: BLE001
                errs.append(e)
        th = [threading.Thread(target=go) for _ in range(3)]
        for t in th:
            t.start()
        for t in th:
            t.join(30)
        self.assertEqual(errs, [])
        self.assertEqual(len(set(ports)), 1)
        self.assertEqual(len([p for p in self.m._db_ssh.values() if p.poll() is None]), 1)

    def test_a_port_held_by_an_outgoing_connection_is_skipped(self):
        # CI (the database job): the tunnel's derived port lies in Linux's ephemeral range; when a client
        # connection already uses it as its source port nothing listens there (port_free says free), but ssh's
        # bind fails with EADDRINUSE - and the same derived port was picked on every retry.
        c = [x for x in self.m._db_defs(self.key, self.root) if x["name"] == self.name][0]
        start = dbtools.TUNNEL_PORT_BASE + zlib.crc32(self.m._db_tkey(c).encode()) % dbtools.TUNNEL_PORT_SPAN
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        client = socket.socket()
        client.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # a TIME_WAIT of an earlier run must not skip it
        try:
            client.bind(("127.0.0.1", start))
        except OSError as e:
            client.close(); server.close()
            self.skipTest("cannot hold port %d here: %s" % (start, e))
        client.connect(server.getsockname())
        peer, _ = server.accept()
        try:
            self.assertTrue(dbtools.port_free(start))     # nothing listens: the old check calls it free
            self.assertFalse(dbtools.port_usable(start))  # but it cannot be bound
            port = self.m._db_ssh_open(c, None)
            self.assertNotEqual(port, start)
            self.assertFalse(dbtools.port_free(port))     # Piper's ssh listens on the port it took instead
        finally:   # the server side closes first: its TIME_WAIT stays on the server's port, not on the tunnel's
            peer.close(); time.sleep(0.05); client.close(); server.close()

    def test_failure_says_why(self):
        os.environ["FAKE_SSH_FAIL"] = "1"
        with self.assertRaises(dbtools.DbError) as e:
            self.m.db_gui_meta(self.key, self.name, "objects")
        self.assertIn("Permission denied", str(e.exception))
        self.assertIn("ssh-agent", str(e.exception))
        self.assertEqual(self.conn()["tunnel"]["state"], "closed")


class FakeStack:
    """A stack provider's tunnel API as dbtools uses it (stackview.py): worktree, tunnel, job, cancel, dash."""

    def __init__(self, root):
        self.root, self.posts, self.cancels, self.states, self.local = root, [], [], ["connecting", "open"], None

    def worktree(self, path):
        return {"root": self.root, "name": "wt"}

    def tunnel(self, root, env, target, port):
        self.posts.append((env, target, port))
        return {"id": "job%d" % len(self.posts), "state": "running"}

    def job(self, jid):
        st = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        local = self.local or self.posts[-1][2]
        return {"id": jid, "state": "running" if st != "failed" else "failed", "error": getattr(self, "error", ""),
                "tunnel": {"state": st, "local": local, "url": "http://127.0.0.1:8888/x" if st == "signin" else ""}}

    def cancel(self, jid):
        self.cancels.append(jid)
        return {}

    def dash(self, root):
        return {"tunnels": [{"env": "test", "target": "mysql", "kind": "k8s", "available": True},
                            {"env": "test", "target": "acme-bridge", "kind": "app", "available": True}]}


class DbTunnelTest(DbBase):
    """Test/prod only through a tunnel Piper opened, on a port Piper chose (2c); closed when unused (7)."""

    def setUp(self):
        DbBase.setUp(self)
        self.td = FakeStack(self.root)
        self.m._stack = lambda: self.td
        self.addCleanup(vars(self.m).pop, "_stack", None)
        self.m._db_tunnels.clear()
        self.old_wait = dbtools.TUNNEL_WAIT_S
        dbtools.TUNNEL_WAIT_S = 3
        d = self.m._db_store()
        d["connections"].append({"name": self.key + "/tun", "project": self.key, "cls": "test", "engine": "sqlite",
                                 "database": self.dbs["test"], "user": "u", "tunnel": {"env": "test", "target": "mysql"}})
        self.m._db_save(d)
        dbtools.write_secret(self.key + "/tun", "pw")

    def tearDown(self):
        dbtools.TUNNEL_WAIT_S = self.old_wait

    def test_open_on_piper_port_and_reuse(self):
        s = self.session()
        r = self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT COUNT(*) FROM customer")
        self.assertEqual(r["rows"], [[2]])
        env, target, port = self.td.posts[0]
        self.assertEqual((env, target), ("test", "mysql"))
        self.assertTrue(dbtools.TUNNEL_PORT_BASE <= port < dbtools.TUNNEL_PORT_BASE + dbtools.TUNNEL_PORT_SPAN + 40)
        self.assertNotIn(port, (3306, 33006, 33007))
        self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.assertEqual(len(self.td.posts), 1)                          # reused
        saved = common.read_json(dbtools.TUNNELS_FILE, {})
        self.assertEqual(list(saved.values())[0]["port"], port)        # survives a piperd restart
        pub = [c for c in self.q(s, "db_connections")["connections"] if c["name"] == self.key + "/tun"][0]
        self.assertEqual(pub["tunnel"]["state"], "open")
        self.assertNotIn("host", pub)

    def test_a_failed_tunnel_without_a_reason_says_what_is_known_and_where_to_look(self):
        # Log audit 2026-11-11: "the tunnel test/mysql failed" came back 14 times with no cause at all.
        self.td.states = ["failed"]
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        text = str(e.exception)
        self.assertIn("the tunnel test/mysql failed", text)
        self.assertIn("job state failed", text)
        self.assertIn("Stack", text)
        self.td.states, self.td.error = ["failed"], "dial tcp: lookup db.example.com: no such host"
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.assertIn("no such host", str(e.exception))
        self.assertNotIn("job state", str(e.exception))

    def test_driver_error_hints(self):
        # Log audit 2026-11-11: agents repeated the same failing call because the error named no way out.
        hint = dbtools.error_hint
        self.assertIn("schema=", hint("1046: No database selected", schema=""))
        self.assertIn("db_schemas", hint("1046: No database selected", schema=None))
        self.assertEqual(hint("1046: No database selected", schema="shop"), "")
        self.assertEqual(hint("1054: Unknown column 'x' in 'field list'", schema=""), "")
        refused = dbtools.connect_hint
        for text in ("2003: Can't connect to MySQL server on '127.0.0.1' ([Errno 61] Connection refused)",
                     'connection to server at "localhost" (::1), port 5432 failed: Connection refused'):
            self.assertIn("nothing accepts connections on 127.0.0.1:3306",
                          refused({"reach": "direct", "cls": "dev"}, {"host": "127.0.0.1", "port": 3306}, text), text)
        self.assertIn("localhost:5432", refused({"reach": "stack", "cls": "dev"}, {"host": "localhost", "port": 5432},
                                                "Connection refused"))
        self.assertEqual(refused({"reach": "direct", "cls": "dev"}, {"host": "db.example.com", "port": 3306},
                                 "Connection refused"), "")
        self.assertEqual(refused({"reach": "tunnel", "cls": "test"}, {"host": "127.0.0.1", "port": 3306},
                                 "Connection refused"), "")
        self.assertEqual(refused({"reach": "direct", "cls": "dev"}, {"host": "127.0.0.1", "port": 3306},
                                 "1045: Access denied for user"), "")

    def test_missing_table_or_column_hint_names_the_real_ones(self):
        # Session review 2026-11-19 (F): 36x "Unknown column", 7x "Table doesn't exist" - agents wrote MySQL tables
        # in lower case and guessed columns. The fake is case-sensitive like MySQL's TABLE_NAME = %s on Linux.
        calls = []
        schema_objects = {"shop": ["PRODUCT", "PRODUCT_LANG", "CUSTOMER"]}
        columns = {("shop", "PRODUCT"): ["ID", "CODE", "PRICE"], ("shop", "CUSTOMER"): ["ID", "EMAIL", "NAME"]}

        def meta(what, sch, name):
            calls.append((what, sch, name))
            if what == "objects":
                return [[n, "base table"] for n in schema_objects.get(sch, [])]
            return [[n, "varchar"] for n in columns.get((sch, name), [])]
        hint = dbtools.missing_hint
        h = hint("1146: Table 'shop.product' doesn't exist", "SELECT * FROM product", "mysql", None, meta)
        self.assertIn("did you mean PRODUCT?", h)
        self.assertEqual(calls, [("objects", "shop", None)])
        h = hint("1146: Table 'shop.prodct' doesn't exist", "SELECT * FROM prodct", "mysql", "shop", meta)
        self.assertIn("similar: PRODUCT", h)
        calls.clear()
        h = hint("1054: Unknown column 'p.prise' in 'field list'", "SELECT p.prise FROM product p JOIN CUSTOMER c "
                 "ON c.ID = p.ID", "mysql", "shop", meta)
        self.assertIn("PRODUCT - did you mean PRICE? columns: ID, CODE, PRICE", h)
        self.assertIn("CUSTOMER columns: ID, EMAIL, NAME", h)
        self.assertIn(("columns", "shop", "PRODUCT"), calls)          # the resolved name, never the guessed one
        self.assertNotIn(("columns", "shop", "product"), calls)
        self.assertEqual({c[0] for c in calls}, {"objects", "columns"})   # metadata only
        many = {("shop", "PRODUCT"): ["C%d" % i for i in range(80)]}
        columns.update(many)
        h = hint("1054: Unknown column 'x' in 'where clause'", "SELECT 1 FROM PRODUCT WHERE x = 1", "mysql", "shop", meta)
        self.assertIn("C59 +20 more (db_describe)", h)
        self.assertNotIn("C60", h)
        self.assertEqual(hint("1064: You have an error in your SQL syntax", "SELEC 1", "mysql", "shop", meta), "")
        self.assertEqual(hint("1054: Unknown column 'x' in 'field list'", "SELECT x", "mysql", "shop", meta), "")
        self.assertIn("did you mean PRODUCT?", hint('relation "product" does not exist', "SELECT 1 FROM product",
                                                    "postgres", "shop", meta))

    def test_missing_hint_reaches_the_agent_within_the_approved_read(self):
        c = sqlite3.connect(self.dbs["dev"])
        c.execute("CREATE TABLE PRODUCT_X (ID INTEGER, PRICE TEXT)")
        c.commit()
        c.close()
        s = self.session()
        with self.assertRaises(ValueError) as e:   # the driver's own error, end to end: dev needs no card
            self.q(s, "db_query", connection=self.key + "/local", sql="SELECT emial FROM customer")
        self.assertIn("no such column: emial - customer - did you mean email? columns: id, name, email, note",
                      str(e.exception))
        self.assertEqual(self.asked, [])
        err = dbtools.DbError("1146: Table 'main.product_x' doesn't exist")
        with mock.patch.object(self.m, "_db_gui_call", side_effect=err):
            with self.assertRaises(ValueError) as e:
                self.q(s, "db_query", connection=self.key + "/local", sql="SELECT * FROM product_x")
        self.assertIn("did you mean PRODUCT_X?", str(e.exception))
        # prod: one read card, the hint rides on it; the quoted name stays masked, the real names are metadata
        err = dbtools.DbError("1054: Unknown column 'c.emial' in 'field list'")
        with mock.patch.object(self.m, "_db_gui_call", side_effect=err):
            with self.assertRaises(ValueError) as e:
                self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT c.emial FROM customer c")
        self.assertEqual([a[0] for a in self.asked], ["db_read_prod"])
        self.assertIn("Unknown column '••••'", str(e.exception))
        self.assertIn("did you mean email?", str(e.exception))
        self.assertNotIn("ann@example.com", str(e.exception))
        self.assertNotIn("pw-prod", str(e.exception))
        # a failing lookup leaves the original error alone
        with mock.patch.object(self.m, "_db_gui_call", side_effect=err), \
                mock.patch.object(dbtools, "missing_hint", side_effect=RuntimeError("boom")):
            with self.assertRaises(ValueError) as e:
                self.q(s, "db_query", connection=self.key + "/prod", sql="SELECT c.emial FROM customer c")
        self.assertEqual(str(e.exception), "1054: Unknown column '••••' in '••••'")
        # a declined read never reaches the metadata
        s2 = self.session()
        self.answer = False
        with mock.patch.object(self.m, "_db_gui_call", side_effect=err) as run, \
                mock.patch.object(dbtools, "missing_hint") as h:
            with self.assertRaises(ValueError):
                self.q(s2, "db_query", connection=self.key + "/test", sql="SELECT c.emial FROM customer c")
        run.assert_not_called()
        h.assert_not_called()
        # the GUI console: the user's own error, no hint
        with self.assertRaises(Exception) as e:
            self.m.db_gui_query(self.key, self.key + "/local", "SELECT emial FROM customer")
        self.assertNotIn("did you mean", str(e.exception))

    def test_driver_error_hints_reach_the_session(self):
        s = self.session()
        with mock.patch.object(self.m, "_db_gui_call", side_effect=dbtools.DbError("1046: No database selected")):
            with self.assertRaises(ValueError) as e:
                self.q(s, "db_query", connection=self.key + "/local", sql="SELECT 1")
            self.assertIn("1046: No database selected - this connection has no default database", str(e.exception))
            with self.assertRaises(ValueError) as e:
                self.q(s, "db_query", connection=self.key + "/local", sql="SELECT 1", schema="main")
            self.assertEqual(str(e.exception), "1046: No database selected")
        for w in list(self.m._db_workers.values()):   # a cached worker would skip the connect
            w.kill()
        self.m._db_workers.clear()
        refused = dbtools.DbError("2003: Can't connect to MySQL server on 'localhost' ([Errno 61] Connection refused)")
        with mock.patch.object(dbtools.WorkerProc, "call", side_effect=refused):
            with self.assertRaises(ValueError) as e:
                self.q(s, "db_query", connection=self.key + "/local", sql="SELECT 1")
        self.assertIn("cannot connect to %s/local: 2003:" % self.key, str(e.exception))
        self.assertIn("nothing accepts connections on localhost:1", str(e.exception))

    def test_signin_reported(self):
        self.td.states = ["signin"]
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.assertIn("sign-in", str(e.exception))
        st = list(self.m._db_tunnels.values())[0]
        self.assertEqual((st["state"], st["url"]), ("signin", "http://127.0.0.1:8888/x"))

    def test_app_kubeconfig_can_reach_a_saas_database(self):
        # `kind` is a kubeconfig suffix, not the wire protocol of a target.
        self.m.db_gui_save(self.key, {"name": self.key + "/test/saas", "cls": "test", "engine": "mysql", "database": "b",
                                      "tunnel": {"env": "test", "target": "acme-bridge"}}, "pw")
        saved = next(c for c in self.m._db_store()["connections"] if c["name"] == self.key + "/test/saas")
        self.assertEqual(saved["tunnel"], {"env": "test", "target": "acme-bridge"})
        try:
            opened = self.m.db_gui_tunnel(self.key, saved["name"], "open")
            self.assertEqual(opened["state"], "open")
            self.assertEqual(self.td.posts[-1][:2], ("test", "acme-bridge"))
        finally:
            self.m.db_gui_tunnel(self.key, saved["name"], "close")
        self.m.db_gui_save(self.key, {"name": self.key + "/test/bridge", "cls": "test", "engine": "mysql", "database": "b",
                                      "tunnel": {"env": "test", "target": "mysql"}}, "pw")

    def test_signin_port_taken_named(self):
        self.td.states = ["failed"]
        self.td.job = lambda jid: {"id": jid, "state": "failed", "tunnel": {"state": "failed", "local": self.td.posts[-1][2]},
                                   "error": "error: get-token: authorization error: could not start a local server: no available "
                                            "port: could not listen: listen tcp 127.0.0.1:8888: bind: address already in use"}
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.assertIn("127.0.0.1:8888 is taken", str(e.exception))
        self.assertIn("token is cached", str(e.exception))

    def test_foreign_port_refused(self):
        self.td.local = 33006   # the provider says it listens elsewhere: never trusted
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.assertIn("not on Piper's port", str(e.exception))

    def test_failed_tunnel(self):
        self.td.states = ["failed"]
        s = self.session()
        with self.assertRaises(ValueError) as e:
            self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.assertIn("failed", str(e.exception))

    def test_closed_when_session_ends(self):
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.m._db_reap()
        self.assertEqual(self.td.cancels, [])                          # still in use
        s.state = "exited"
        self.m._db_reap()
        self.assertEqual(self.td.cancels, ["job1"])
        self.assertEqual(self.m._db_tunnels, {})

    def test_closed_when_idle(self):
        s = self.session()
        self.q(s, "db_query", connection=self.key + "/tun", sql="SELECT 1")
        self.m._db_reap(now=time.time() + 31 * 60)
        self.assertEqual(self.td.cancels, ["job1"])


class WorkerProtocolTest(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(subprocess, "Popen") as popen:
            popen.return_value.stdout.__iter__.return_value = iter(())
            self.worker = dbtools.WorkerProc("python", "protocol")
            self.worker._reader.join(3)

    def test_timeout_targets_only_the_original_statement(self):
        worker = self.worker
        writes = []
        worker.owners["unrelated"] = "other"

        def send(line):
            req = json.loads(line)
            writes.append(req)
            if req["op"] == "cancel":
                waiter = worker.waiters[writes[0]["id"]]
                waiter[1] = {"ok": False, "error": "cancelled"}
                waiter[0].set()

        worker.p.stdin.write.side_effect = send
        with self.assertRaisesRegex(dbtools.DbError, "cancelled"):
            worker.call("query", 0, owner="mine", sql="SELECT 1")
        self.assertEqual(writes[1].get("ids"), [writes[0]["id"]])

    def test_cancel_between_registration_and_send_does_not_kill_the_worker(self):
        record = {"event": mock.Mock(), "sent": False}
        record["event"].is_set.side_effect = [False, True]
        with self.assertRaises(dbtools.DbError) as raised:
            self.worker.call("query", 0, owner="gui", _cancel_record=record)
        self.worker.p.kill.assert_not_called()
        self.assertEqual(raised.exception.code, "cancelled")
        self.assertFalse(record["sent"])
        self.worker.p.stdin.write.assert_not_called()
        self.assertFalse(self.worker.waiters)

    def test_timed_out_reader_does_not_stop_a_concurrent_write(self):
        worker = self.worker
        sent = threading.Event()
        save, result = [], {}

        def send(line):
            req = json.loads(line)
            if req["op"] == "execute":
                save.append(worker.waiters[req["id"]])
                sent.set()
            elif req["op"] == "query":
                # Both the normal timeout and the grace period elapse without a reply.
                worker.waiters[req["id"]][0].wait = mock.Mock(return_value=False)

        def write():
            result.update(worker.call("execute", 10, owner="other"))

        worker.p.stdin.write.side_effect = send
        thread = threading.Thread(target=write)
        thread.start()
        try:
            self.assertTrue(sent.wait(3))
            with self.assertRaisesRegex(dbtools.DbError, "did not answer"):
                worker.call("query", 0, owner="reader")
            worker.p.kill.assert_not_called()
            with self.assertRaisesRegex(dbtools.DbError, "timed out"):
                worker.call("query", 0, owner="later")
        finally:
            if save:
                save[0][1] = {"ok": True, "result": {"committed": True}}
                save[0][0].set()
            thread.join(5)
        self.assertEqual(result, {"committed": True})
        worker.p.kill.assert_called_once_with()

    def test_interrupt_failure_is_not_the_statement_result(self):
        worker = self.worker
        result = worker.waiters["write"] = [threading.Event(), None]

        def replies():
            yield json.dumps({"id": "write", "event": "kill-failed", "error": "busy"})
            self.assertFalse(result[0].is_set())
            yield json.dumps({"id": "write", "ok": False, "code": "outcome_unknown"})

        worker.p.stdout = replies()
        worker._read()
        self.assertTrue(result[0].is_set())
        self.assertEqual(result[1]["code"], "outcome_unknown")

    def test_cancel_counts_only_acknowledged_requests(self):
        worker = self.worker
        worker.owners.update(one="mine", two="mine", other="other")

        def send(line):
            req = json.loads(line)
            self.assertEqual(req["ids"], ["one", "two"])
            waiter = worker.waiters.get(req["id"])
            if waiter:
                waiter[1] = {"ok": True, "result": {"cancelled": 1}}
                waiter[0].set()

        worker.p.stdin.write.side_effect = send
        self.assertEqual(worker.cancel("mine"), 1)
        self.assertFalse(worker.waiters)
        worker.p.stdin.write.side_effect = BrokenPipeError()
        with self.assertRaisesRegex(dbtools.DbError, "acknowledged"):
            worker.cancel("mine")
        self.assertFalse(worker.waiters)


class PureTest(unittest.TestCase):
    def test_idea_import_finds_nested_projects_and_keeps_their_ssh_profiles_separate(self):
        source = '<project><data-source name="TEST" uuid="same"><jdbc-url>jdbc:mysql://localhost/shop</jdbc-url></data-source></project>'
        local = ('<project><data-source name="TEST" uuid="same"><user-name>reader</user-name>'
                 '<ssh-properties><enabled>true</enabled><ssh-config-id>same</ssh-config-id>'
                 '</ssh-properties></data-source></project>')
        root = _env.make_project("dbidea-nested", {
            f"{directory}/.idea/{filename}": data
            for directory, host in ((".", "root.example.com"), ("apps/backend", "nested.example.com"),
                                    ("java_web", "module.example.com"), ("node_modules/example", "skip.example.com"),
                                    ("vendor/example", "skip.example.com"), ("other/repo", "skip.example.com"))
            for filename, data in (
                ("dataSources.xml", source), ("dataSources.local.xml", local),
                ("sshConfigs.xml", f'<project><sshConfig id="same" host="{host}" username="ssh_user" /></project>'),
            )
        })
        os.mkdir(os.path.join(root, "other/repo/.git"))
        outside = _env.make_project("dbidea-outside", {".idea/dataSources.xml": source})
        os.symlink(outside, os.path.join(root, "external"))
        errors = []
        with mock.patch.object(dbtools, "ide_ssh_configs", return_value=[]):
            ordinary = dbtools.DbTools._db_idea_harvest(root)
            imported = dbtools.DbTools._db_idea_harvest(root, errors=errors, subdirs=True)
        self.assertEqual([d["ssh"]["host"] for d in ordinary], ["root.example.com"])
        self.assertEqual([(d["user"], d["ssh"]["host"]) for d in imported],
                         [("reader", "root.example.com"), ("reader", "module.example.com"),
                          ("reader", "nested.example.com")])
        self.assertEqual(errors, [])

    def test_idea_import_reports_partial_scan_and_nested_xml_errors(self):
        root = _env.make_project("dbidea-partial", {
            "apps/backend/.idea/dataSources.xml": "<broken",
            "other/library/.idea/dataSources.local.xml": "<project/>",
        })
        errors = []
        with mock.patch.object(dbtools, "IDEA_SCAN_DIRS", 4):
            self.assertEqual(dbtools.DbTools._db_idea_harvest(root, errors=errors, subdirs=True), [])
        self.assertIn("Cannot read apps/backend/.idea/dataSources.xml: invalid XML.", errors)
        self.assertTrue(any("partial" in msg for msg in errors), errors)
        self.assertNotIn(root, json.dumps(errors))

    def test_idea_import_does_not_read_xml_links_outside_checkout(self):
        root = _env.make_project("dbidea-file-link", {"apps/backend/.idea/.gitkeep": ""})
        outside = _env.make_project("dbidea-link-source", {
            "dataSources.xml": '<project><data-source name="external"><jdbc-url>jdbc:mysql://db.example.com/shop</jdbc-url></data-source></project>',
        })
        os.symlink(os.path.join(outside, "dataSources.xml"), os.path.join(root, "apps/backend/.idea/dataSources.xml"))
        errors = []
        self.assertEqual(dbtools.DbTools._db_idea_harvest(root, errors=errors, subdirs=True), [])
        self.assertEqual(errors, ["Cannot read apps/backend/.idea/dataSources.xml: file is unavailable."])

    def test_idea_read_errors_are_distinct_from_missing_sources(self):
        root = _env.make_project("dbidea-errors", {".idea/dataSources.xml": '<project><data-source name="local"><jdbc-url>jdbc:h2:mem:shop</jdbc-url><user-name>sa</user-name></data-source></project>'})
        errors = []
        original = common.safe_read
        def denied(base, path, *args, **kwargs):
            if base == os.path.realpath(root) and path == ".idea/dataSources.xml":
                raise PermissionError("fixture secret must not escape")
            return original(base, path, *args, **kwargs)
        with mock.patch.object(common, "safe_read", side_effect=denied):
            self.assertEqual(dbtools.DbTools._db_idea_harvest(root, errors=errors), [])
        self.assertEqual(errors, ["Cannot read .idea/dataSources.xml: permission denied."])
        self.assertNotIn(root, json.dumps(errors))
        self.assertNotIn("fixture secret", json.dumps(errors))
        errors.clear()
        self.assertEqual(dbtools.DbTools._db_idea_harvest(os.path.join(root, "missing"), errors=errors), [])
        self.assertEqual(errors, [])
        sources = dbtools.DbTools._db_idea_harvest(root, errors=errors)
        self.assertEqual(len(sources), 1)
        self.assertEqual(errors, [])

    def test_unsupported_idea_engine_is_named_without_copying_jdbc_secrets(self):
        root = _env.make_project("dbidea-unsupported", {".idea/dataSources.xml": '<project><data-source name="embedded"><jdbc-url>jdbc:h2:mem:shop;PASSWORD=do-not-copy</jdbc-url></data-source></project>'})
        sources = dbtools.DbTools._db_idea_harvest(root)
        self.assertEqual(len(sources), 1)
        self.assertEqual(sources[0]["engine"], "h2")
        self.assertNotIn("do-not-copy", json.dumps(sources))
        self.assertNotIn("PASSWORD", json.dumps(sources))

    def test_same_name_idea_sources_preserve_engine_and_endpoint_identity(self):
        root = _env.make_project("dbidea-duplicates", {".idea/dataSources.xml": """<project>
<data-source name="TEST" uuid="mysql"><jdbc-url>jdbc:mysql://mysql.example.com:3307/shop?password=do-not-copy</jdbc-url><user-name>app</user-name></data-source>
<data-source name="TEST" uuid="postgres"><jdbc-url>jdbc:postgresql://postgres.example.com:5433/shop</jdbc-url><user-name>app</user-name></data-source>
</project>"""})
        sources = dbtools.DbTools._db_idea_harvest(root)
        self.assertEqual([(d["name"], d["engine"], d["endpoint"]) for d in sources],
                         [("TEST", "mysql", "mysql.example.com:3307"), ("TEST", "postgres", "postgres.example.com:5433")])
        self.assertNotIn("do-not-copy", json.dumps(sources))
        self.assertTrue(all("host" not in d and "db_host" not in d for d in sources))

    def test_idea_harvest(self):
        root = _env.make_project("dbidea", {".idea/dataSources.xml": """<?xml version="1.0"?>
<project><component name="DataSourceManagerImpl">
<data-source source="LOCAL" name="webstore PROD" uuid="1"><jdbc-url>jdbc:mysql://localhost:33007/webstore</jdbc-url>
<user-name>webstore</user-name></data-source>
<data-source source="LOCAL" name="local" uuid="2"><jdbc-url>jdbc:mysql://localhost:3306</jdbc-url></data-source>
</component></project>"""})
        r = dbtools.DbTools._db_idea_harvest(root)
        self.assertEqual(r[0], {"name": "webstore PROD", "engine": "mysql", "user": "webstore", "database": "webstore",
                                "cls_guess": "prod", "file": "dataSources.xml", "endpoint": "localhost:33007"})
        self.assertNotIn("db_host", r[0])   # display-only; do not prefill a user's local forward
        ssh = _env.make_project("dbidea3", {
            ".idea/sshConfigs.xml": '<?xml version="1.0"?><project><component name="SshConfigs"><configs>'
                                    '<sshConfig host="test-tiles.example.com" id="s1" keyPath="$USER_HOME$/.ssh/id_ed25519" port="22" '
                                    'username="projects" /></configs></component></project>',
            ".idea/dataSources.xml": '<?xml version="1.0"?><project><component name="DataSourceManagerImpl">'
                                     '<data-source name="TEST" uuid="u1"><jdbc-url>jdbc:mysql://localhost:3306</jdbc-url>'
                                     '</data-source></component></project>',
            ".idea/dataSources.local.xml": '<?xml version="1.0"?><project><component name="dataSourceStorageLocal">'
                                           '<data-source name="TEST" uuid="u1"><user-name>shop_app</user-name><schema-mapping>'
                                           '<introspection-scope><node kind="schema"><name qname="@" /><name qname="shop_app" />'
                                           '</node></introspection-scope></schema-mapping><ssh-properties><enabled>true</enabled>'
                                           '<ssh-config-id>s1</ssh-config-id></ssh-properties></data-source></component></project>'})
        r = dbtools.DbTools._db_idea_harvest(ssh)
        self.assertEqual(r, [{"name": "TEST", "engine": "mysql", "user": "shop_app", "database": "shop_app", "cls_guess": "test",
                              "file": "dataSources.xml", "ssh": {"host": "test-tiles.example.com", "user": "projects", "key": "~/.ssh/id_ed25519"},
                              "db_host": "127.0.0.1", "db_port": 3306, "endpoint": "localhost:3306"}])
        bad = _env.make_project("dbidea2", {".idea/dataSources.xml": '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x/>'})
        self.assertEqual(dbtools.DbTools._db_idea_harvest(bad), [])

    def test_default_schema(self):
        # PostgreSQL / SQL Server name the database in the identity; the tree must open public / dbo
        self.assertEqual(dbtools.default_schema("postgres", "e2e", ["app", "public"]), "public")
        self.assertEqual(dbtools.default_schema("postgres", "e2e", ["app"]), "app")
        self.assertEqual(dbtools.default_schema("mssql", "S5_Agenda", ["AppDb", "S5_Agenda"]), "S5_Agenda")   # its meta lists databases
        self.assertEqual(dbtools.default_schema("mysql", "shop_live", ["shop_live", "mysql"]), "shop_live")
        self.assertEqual(dbtools.default_schema("oracle", "APP", ["APP"]), "APP")


class NoLsofTest(unittest.TestCase):
    """A stock WSL Ubuntu has no lsof: the listener checks fall back to ss."""
    SS = ('LISTEN 0 128 127.0.0.1:43211 0.0.0.0:* users:(("ssh",pid=4242,fd=5))\n'
          'LISTEN 0 128 [::1]:43211 [::]:* users:(("ssh",pid=4243,fd=6))\n')

    def run_(self, argv, **kw):
        if argv[0] == "lsof":
            raise FileNotFoundError("lsof")
        self.assertEqual(argv[:2], ["ss", "-Hltnp"])
        return subprocess.CompletedProcess(argv, 0, self.SS, "")

    def test_ss_fallback(self):
        from unittest import mock
        with mock.patch.object(dbtools.subprocess, "run", side_effect=self.run_):
            self.assertEqual(dbtools.listener_pid(43211), 4242)
            self.assertEqual(dbtools.port_holder(43211), " by ssh (pid 4242)")
            self.assertIsNone(dbtools.listener_pid(43212))


class DriverInstallTest(unittest.TestCase):
    """Install drivers on Debian/Ubuntu without python3-venv: `python -m venv` fails after it made a venv
    with python and no pip, and every later try (python3-venv installed by then) died on "No module named
    pip" until someone deleted ~/.piper/dbvenv by hand. Offline: a local wheel stands in for the drivers."""

    def setUp(self):
        import base64
        import hashlib
        import tempfile
        import zipfile
        from unittest import mock
        self.tmp = tempfile.mkdtemp(dir=_env.ROOT)
        self.venv = os.path.join(self.tmp, "dbvenv")
        whl = os.path.join(self.tmp, "piperfakedrv-1.0-py3-none-any.whl")
        files = {"piperfakedrv.py": "OK = 1\n",
                 "piperfakedrv-1.0.dist-info/METADATA": "Metadata-Version: 2.1\nName: piperfakedrv\nVersion: 1.0\n",
                 "piperfakedrv-1.0.dist-info/WHEEL": "Wheel-Version: 1.0\nGenerator: t\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
        rec = "".join("%s,sha256=%s,%d\n" % (n, base64.urlsafe_b64encode(hashlib.sha256(b.encode()).digest()).rstrip(b"=").decode(),
                                             len(b.encode())) for n, b in files.items())
        with zipfile.ZipFile(whl, "w") as z:
            for n, b in files.items():
                z.writestr(n, b)
            z.writestr("piperfakedrv-1.0.dist-info/RECORD", rec + "piperfakedrv-1.0.dist-info/RECORD,,\n")
        for patch in (mock.patch.object(dbtools, "VENV", self.venv), mock.patch.object(dbtools, "DRIVER_PKGS", [whl])):
            patch.start()
            self.addCleanup(patch.stop)

    def install(self):
        class M:
            _db_install = {"state": "", "error": "", "log": ""}

            def bump(self):
                pass
        m = M()
        dbtools.DbTools._db_install_run(m)
        return m._db_install

    def test_pipless_venv_is_recreated(self):
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", self.venv], check=True, capture_output=True)
        st = self.install()
        self.assertEqual(st["state"], "done", st["error"])
        r = subprocess.run([os.path.join(self.venv, "bin", "python"), "-c", "import pip, piperfakedrv"], capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_failed_venv_leaves_nothing_behind(self):
        from unittest import mock
        fake = os.path.join(self.tmp, "python-no-ensurepip")
        with open(fake, "w") as f:   # what Debian's python3 does without python3-venv: a venv with python, no pip
            f.write('#!/bin/sh\nmkdir -p "$3/bin" && cp %s "$3/bin/python"\n' % sys.executable
                    + "echo 'The virtual environment was not created successfully because ensurepip is not available.'\n"
                    + "for i in $(seq 40); do echo \"line $i of a long explanation\"; done\necho 'Failing command: x'\nexit 1\n")
        os.chmod(fake, 0o755)
        with mock.patch.object(dbtools.sys, "executable", fake):
            st = self.install()
        self.assertEqual(st["state"], "failed")
        self.assertFalse(os.path.exists(self.venv), "a half-made venv would break the next try")
        self.assertIn("sudo apt install python%d.%d-venv" % sys.version_info[:2], st["error"])
        self.assertIn("Failing command: x", st["error"][:400], "the GUI shows the first 400 characters: the cause's end too")
        st = self.install()   # python3-venv installed meanwhile: the next try just works
        self.assertEqual(st["state"], "done", st["error"])


class PiperdDbRoutesTest(unittest.TestCase):
    def test_routes_need_gui_scope(self):
        import piperd
        import test_piperd as tp

        class M(tp.FakeManager):
            def db_gui_connections(self, project, session="", scan_idea=False):
                return {"project": project, "connections": [], "scan_idea": scan_idea}

            def db_gui_query(self, *a):
                return {"rows": [[1]], "args": list(a)}

            def db_status(self):
                return {"ready": True}

            def db_install_start(self):
                return {"installing": True}

            def db_gui_running(self, *a):
                return {"running": [], "args": list(a)}

            def db_gui_cancel(self, *a):
                return {"cancelled": 1, "args": list(a)}

            def db_gui_kube(self):
                return {"kube_targets": [{"file": "c/x-test-mysql.ctx.yaml"}], "kube_dir": "/k"}
        old = piperd.MANAGER
        piperd.MANAGER = M()
        self.addCleanup(setattr, piperd, "MANAGER", old)
        tok, tty = common.mint_token("gui"), common.mint_token("tty")
        code, _, body = tp.get("/api/db/connections?project=p", token=tok)
        self.assertEqual((code, json.loads(body)["project"], json.loads(body)["scan_idea"]), (200, "p", False))
        self.assertEqual(tp.get("/api/db/connections?project=p", token=tty)[0], 403)
        code, _, body = tp.get("/api/db/connections?project=p&scan_idea=1", token=tok)
        self.assertEqual((code, json.loads(body)["scan_idea"]), (200, True))
        self.assertEqual(tp.get("/api/db/connections?project=p&scan_idea=1", token=tty)[0], 403)
        code, _, body = tp.get("/api/db/kube", token=tok)   # 9.159: no project
        self.assertEqual((code, json.loads(body)["kube_dir"]), (200, "/k"))
        self.assertEqual(tp.get("/api/db/kube", token=tty)[0], 403)
        code, _, body = tp.post("/api/db/query", {"project": "p", "connection": "c", "sql": "SELECT 1"}, token=tok)
        self.assertEqual((code, json.loads(body)["rows"]), (200, [[1]]))
        self.assertEqual(tp.post("/api/db/query", {"sql": "SELECT 1"}, token=tty)[0], 403)
        self.assertEqual(tp.post("/api/db/install", {}, token=tok)[0], 202)
        self.assertEqual(tp.post("/api/db/nope", {}, token=tok)[0], 404)
        self.assertEqual(tp.get("/api/db/status")[0], 401)
        # L7: the running statements and the cancel of a session's read
        code, _, body = tp.get("/api/db/running?project=p&connection=c", token=tok)
        self.assertEqual((code, json.loads(body)["args"]), (200, ["p", "c", ""]))
        self.assertEqual(tp.get("/api/db/running?project=p", token=tty)[0], 403)
        code, _, body = tp.post("/api/db/cancel", {"project": "p", "connection": "c", "owner": "s1"}, token=tok)
        self.assertEqual((code, json.loads(body)["args"]), (200, ["p", "c", "", "s1", ""]))
        code, _, body = tp.post("/api/db/cancel", {"project": "p", "connection": "c", "session": "context", "request_tag": "console"}, token=tok)
        self.assertEqual((code, json.loads(body)["args"]), (200, ["p", "c", "context", "", "console"]))



ORA = os.environ.get("PIPER_DB_E2E_ORACLE", "")      # host:port:user:password:service
MSSQL = os.environ.get("PIPER_DB_E2E_MSSQL", "")    # host:port:user:password:database (the seed of tests/piper-e2e/dbseed)


@unittest.skipUnless(ORA and MSSQL, "PIPER_DB_E2E_ORACLE / PIPER_DB_E2E_MSSQL not set (run with the drivers' venv python)")
class LiveOracleMssqlManagerTest(unittest.TestCase):
    """The session tools against live Oracle and SQL Server (saved dev connections): what an agent writes in lower case, a cut CLOB, the preview gate."""

    @classmethod
    def setUpClass(cls):
        oh, op, ou, opw, osvc = ORA.split(":", 4)
        cls.mh, mp, mu, mpw, cls.mdb = MSSQL.split(":", 4)
        cls.root = _env.make_project("dbtora", {"src/A.java": "class A {}\n"})
        cls.key = "team-x/dbtora"
        _env.register(cls.key, cls.root)
        os.environ["PIPER_DB_PYTHON"] = sys.executable
        cls.m = _env.manager(cls)
        cls.ora = cls.key + "/dev/oracle"
        cls.ms = cls.key + "/dev/mssql"
        cls.m.db_gui_save(cls.key, {"name": cls.ora, "cls": "dev", "engine": "oracle", "host": oh, "port": int(op),
                                    "user": ou, "database": osvc}, opw)
        cls.m.db_gui_save(cls.key, {"name": cls.ms, "cls": "dev", "engine": "mssql", "host": cls.mh, "port": int(mp),
                                    "user": mu, "database": cls.mdb}, mpw)

    @classmethod
    def tearDownClass(cls):
        for w in list(cls.m._db_workers.values()):
            w.kill()
        os.environ.pop("PIPER_DB_PYTHON", None)

    def setUp(self):
        import sessions
        self.asked, self.answer = [], True

        def ask(kind, s, summary, payload, timeout=840, always="", result=None, late=False):
            self.asked.append((kind, summary))
            if result is not None:
                result.update(always=False, answered=True)
            return self.answer
        self.m.ask = ask
        self.s = sessions.Session(kind="project", project=self.key, path=self.root, state="ready")
        self.m.sessions[self.s.id] = self.s
        self.addCleanup(self.m.sessions.pop, self.s.id, None)

    def t(self, tool, **a):
        self.m._db_req.t0 = time.time()
        return self.m.tool(self.s, tool, a)

    def test_both_listed_and_readable(self):
        names = [c["name"] for c in self.t("db_connections")["connections"]]
        self.assertIn(self.ora, names)
        self.assertIn(self.ms, names)
        r = self.t("db_query", connection=self.ora, sql="SELECT name FROM customer WHERE id = 1")
        self.assertEqual(r["rows"], [["Jürgen Müller"]])
        r = self.t("db_query", connection=self.ms, sql="SELECT name FROM customer WHERE id = 4")
        self.assertEqual(r["rows"], [["Emoji 🚀 עברית"]])

    def test_oracle_lower_case_names_like_an_agent_writes_them(self):
        d = self.t("db_describe", connection=self.ora, schema="shop", name="orders")
        self.assertEqual([k.lower() for k in d["primary_key"]], ["id"])
        self.assertEqual(d["foreign_keys"][0]["ref_table"].lower(), "customer")
        objs = [o["name"] for o in self.t("db_objects", connection=self.ora, schema="shop")["objects"]]
        self.assertIn("CUSTOMER", objs)

    def test_oracle_cut_clob_by_its_lower_case_column(self):
        r = self.t("db_query", connection=self.ora, sql="SELECT big FROM orders WHERE id = 1")
        self.assertTrue(r["truncated_cells"], r)
        v = self.t("db_cell", result_id=r["result_id"], row=0, column="big")
        self.assertGreaterEqual(len(v["value"]), 256 * 1024 - 10)

    def test_oracle_schema_qualified_write_has_no_guaranteed_rollback(self):
        self.answer = False
        with self.assertRaises(ValueError):
            self.t("db_execute", connection=self.ora, sql="UPDATE shop.customer SET note = 'x' WHERE id = 3", reason="t")
        self.assertIn("No guaranteed rollback", self.asked[-1][1])
        self.assertNotIn("unknown to information_schema", self.asked[-1][1])

    def test_mssql_write_has_no_preview_and_says_why(self):
        self.answer = False
        with self.assertRaises(ValueError):
            self.t("db_execute", connection=self.ms, sql="UPDATE customer SET note = N'x' WHERE id = 3", reason="t")
        self.assertIn("No guaranteed rollback", self.asked[-1][1])


class HistoryParamsTest(unittest.TestCase):
    """GUI grid writes keep their values for the history (runnable in the console) - never a masked column's."""

    def test_values_kept_masked_columns_and_big_ones_not(self):
        st = [{"sql": 'UPDATE "CUSTOMER" SET "NOTE" = %s WHERE "ID" = %s', "params": ["x", 5]},
              {"sql": "UPDATE `customer` SET `email` = %s WHERE `id` = %s", "params": ["kun@example.org", 1]},
              {"sql": "UPDATE [users] SET [password_hash] = %s WHERE [id] = %s", "params": ["hunter2", 2]},
              {"sql": "DELETE FROM t WHERE id = 9"}]
        self.assertEqual(dbtools._hist_params(st, dbsql.MASK_WORDS), [["x", 5], None, None, None])
        self.assertIsNone(dbtools._hist_params([{"sql": "UPDATE t SET a = %s", "params": ["y" * 9000]}], dbsql.MASK_WORDS))
        self.assertIsNone(dbtools._hist_params([{"sql": "DELETE FROM t"}], dbsql.MASK_WORDS))
        self.assertNotIn("glpat-abcdefghijklmnopqrst", json.dumps(dbtools._hist_params(
            [{"sql": "UPDATE t SET note = %s", "params": ["glpat-abcdefghijklmnopqrst"]}], dbsql.MASK_WORDS)))


if __name__ == "__main__":
    unittest.main()


E2E = os.environ.get("PIPER_DB_E2E_MYSQL", "")


@unittest.skipUnless(E2E, "PIPER_DB_E2E_MYSQL=host:port:user:password:db not set (run with the drivers' venv python)")
class LiveMySQLManagerTest(unittest.TestCase):
    """The whole path against a throwaway MySQL 8: a saved dev connection,
    preview on InnoDB leaves the data unchanged while the card waits, MEMORY gets no preview and
    nothing runs without the card (2a), the read connection refuses writes (2)."""

    @classmethod
    def setUpClass(cls):
        import pymysql
        host, port, user, pw, db = E2E.split(":")
        cls.raw = pymysql.connect(host=host, port=int(port), user=user, password=pw, autocommit=True)
        k = cls.raw.cursor()
        for s in ("CREATE DATABASE IF NOT EXISTS shop_t", "DROP USER IF EXISTS 'shopt'@'%'",
                  "CREATE USER 'shopt'@'%' IDENTIFIED WITH mysql_native_password BY 'live-pw'",
                  "GRANT ALL PRIVILEGES ON `shop_t`.* TO 'shopt'@'%'",
                  "DROP TABLE IF EXISTS shop_t.item", "DROP TABLE IF EXISTS shop_t.mem",
                  "DROP TABLE IF EXISTS shop_t.cat",
                  "CREATE TABLE shop_t.cat (id INT PRIMARY KEY, title VARCHAR(50)) ENGINE=InnoDB",
                  "CREATE TABLE shop_t.item (id INT PRIMARY KEY, cat_id INT, price INT, email VARCHAR(80), "
                  "FOREIGN KEY (cat_id) REFERENCES shop_t.cat(id)) ENGINE=InnoDB",
                  "CREATE TABLE shop_t.mem (x INT) ENGINE=MEMORY",
                  "INSERT INTO shop_t.cat VALUES (1, 'a')",
                  "INSERT INTO shop_t.item VALUES (1, 1, 10, 'a@x.example'), (2, 1, 20, 'b@x.example')"):
            k.execute(s)
        cls.root = _env.make_project("dbtlive", {"src/A.java": "class A {}\n"})
        cls.key = "team-x/dbtlive"
        _env.register(cls.key, cls.root)
        os.environ["PIPER_DB_PYTHON"] = sys.executable
        cls.m = _env.manager(cls)
        cls.conn = cls.key + "/dev/shop_t"
        cls.m.db_gui_save(cls.key, {"name": cls.conn, "cls": "dev", "engine": "mysql", "host": host, "port": int(port),
                                    "user": "shopt", "database": "shop_t"}, "live-pw")

    @classmethod
    def tearDownClass(cls):
        for w in list(cls.m._db_workers.values()):
            w.kill()
        os.environ.pop("PIPER_DB_PYTHON", None)

    def setUp(self):
        import sessions
        self.asked, self.answer, self.seen = [], True, []
        self.m._db_recent.clear()

        def ask(kind, s, summary, payload, timeout=840, always="", result=None, late=False):
            self.asked.append((kind, summary))
            self.seen.append(self.x("SELECT SUM(price) FROM shop_t.item")[0][0])   # while the card waits
            if result is not None:
                result.update(always=False, answered=True)
            return self.answer
        self.m.ask = ask
        self.s = sessions.Session(kind="project", project=self.key, path=self.root, state="ready")
        self.m.sessions[self.s.id] = self.s
        self.addCleanup(self.m.sessions.pop, self.s.id, None)

    def x(self, sql):
        k = self.raw.cursor()
        k.execute(sql)
        return k.fetchall()

    def t(self, tool, **a):
        self.m._db_req.t0 = time.time()
        return self.m.tool(self.s, tool, a)

    def test_listing_and_read(self):
        names = [c["name"] for c in self.t("db_connections")["connections"]]
        self.assertIn(self.conn, names)
        r = self.t("db_query", sql="SELECT id, price FROM item ORDER BY id")   # the only dev connection
        self.assertEqual(r["rows"], [[1, 10], [2, 20]])
        d = self.t("db_describe", name="item")
        self.assertEqual(d["primary_key"], ["id"])
        self.assertEqual(d["foreign_keys"][0]["ref_table"], "cat")
        self.assertIn("CREATE TABLE", d["ddl"])
        self.assertEqual(self.t("db_describe", name="cat")["referenced_by"][0]["table"], "item")
        e = self.t("db_explain", sql="SELECT * FROM item WHERE id = 1")
        self.assertTrue(e["rows"])

    def test_read_path_cannot_write(self):
        with self.assertRaises(ValueError):
            self.t("db_query", sql="UPDATE item SET price = 0")
        # past the text check, the server's READ ONLY transaction holds (GUI console path)
        with self.assertRaises(ValueError) as e:
            self.m.db_gui_query(self.key, self.conn, "SELECT * FROM item WHERE id IN (SELECT 1) FOR UPDATE")
        self.assertEqual(self.x("SELECT SUM(price) FROM shop_t.item")[0][0], 30)

    def test_innodb_preview_then_commit(self):
        r = self.t("db_execute", sql="UPDATE item SET price = price + 1 WHERE cat_id = 1", reason="e2e")
        self.assertEqual(self.seen, [30])                 # the preview was rolled back before the card
        self.assertIn("⚠ affects 2 rows", self.asked[0][1])
        self.assertEqual(r["rowcount"], [2])
        self.assertEqual(self.x("SELECT SUM(price) FROM shop_t.item")[0][0], 32)
        self.x("UPDATE shop_t.item SET price = id * 10")

    def test_memory_table_no_preview_no_write_without_card(self):
        self.answer = False
        with self.assertRaises(ValueError):
            self.t("db_execute", sql="INSERT INTO mem VALUES (1)")
        self.assertIn("⚠ no preview: table mem is MEMORY", self.asked[0][1])
        self.assertEqual(self.x("SELECT COUNT(*) FROM shop_t.mem")[0][0], 0)   # nothing ran (2a)
        self.answer = True
        self.t("db_execute", sql="INSERT INTO mem VALUES (2)")
        self.assertEqual(self.x("SELECT COUNT(*) FROM shop_t.mem")[0][0], 1)
        self.x("DELETE FROM shop_t.mem")

    def test_stored_function_blocks_preview_and_explain(self):
        """A function writing to a MyISAM table would write for real in a rolled-back preview."""
        for q in ("DROP FUNCTION IF EXISTS shop_t.f_log", "DROP TABLE IF EXISTS shop_t.wlog",
                  "CREATE TABLE shop_t.wlog (x INT) ENGINE=MyISAM",
                  "CREATE FUNCTION shop_t.f_log() RETURNS INT DETERMINISTIC MODIFIES SQL DATA "
                  "BEGIN INSERT INTO shop_t.wlog VALUES (1); RETURN 1; END"):
            self.x(q)
        self.answer = False
        with self.assertRaises(ValueError):
            self.t("db_execute", sql="UPDATE item SET price = price WHERE f_log() = 1")
        self.assertIn("calls stored function f_log", self.asked[0][1])
        with self.assertRaises(ValueError):
            self.t("db_explain", sql="UPDATE item SET price = price WHERE f_log() = 1")
        self.assertEqual(self.x("SELECT COUNT(*) FROM shop_t.wlog")[0][0], 0)   # nothing ran
        # review finding: the same call hidden in a versioned comment
        self.asked.clear()
        with self.assertRaises(ValueError):
            self.t("db_execute", sql="UPDATE item SET price = price /*!50000 + f_log() - 1 */ WHERE id = 1")
        self.assertIn("executable comment", self.asked[0][1])
        self.assertEqual(self.x("SELECT COUNT(*) FROM shop_t.wlog")[0][0], 0)
        with self.assertRaises(ValueError):   # a schema-qualified call: unknown, no preview either
            self.t("db_execute", sql="UPDATE item SET price = price WHERE shop_t.f_log() = 1")
        self.assertIn("another schema", self.asked[1][1])
        self.assertEqual(self.x("SELECT COUNT(*) FROM shop_t.wlog")[0][0], 0)
        # the read path: the READ ONLY transaction refuses the function's write
        with self.assertRaises(ValueError):
            self.t("db_query", sql="SELECT f_log()")
        self.assertEqual(self.x("SELECT COUNT(*) FROM shop_t.wlog")[0][0], 0)

    def test_masking_alias_and_expression(self):
        """On a masked connection an alias or an expression does not unmask personal data."""
        before = json.loads(json.dumps(self.m._db_store()))
        self.addCleanup(self.m._db_save, before)   # the saved connection stays for the next tests
        d = self.m._db_store()
        for cc in d["connections"]:
            if cc["name"] == self.conn:
                cc["mask"] = True
        if not any(cc["name"] == self.conn for cc in d["connections"]):
            d["connections"].append({"name": self.conn, "project": self.key, "cls": "dev", "mask": True})
        self.m._db_save(d)
        self.x("UPDATE shop_t.item SET email = 'a@x.example' WHERE id = 1")
        r = self.t("db_query", sql="SELECT id, email AS e, CONCAT('<', email, '>') AS c, price FROM item WHERE id = 1")
        self.assertEqual(r["rows"][0][1:3], [dbtools.MASK, dbtools.MASK])
        self.assertEqual(r["rows"][0][0], 1)          # a plain column with its own source stays
        self.assertNotEqual(r["rows"][0][3], dbtools.MASK)
        r = self.t("db_query", sql="SELECT COUNT(*) AS n, GROUP_CONCAT(email) AS g FROM item")
        self.assertNotEqual(r["rows"][0][0], dbtools.MASK)   # a number stays
        self.assertEqual(r["rows"][0][1], dbtools.MASK)      # computed text over the rows is masked
        with self.assertRaises(ValueError) as e:              # a quoted value in an error is masked too
            self.t("db_query", sql="SELECT CAST(email AS SIGNED) + (SELECT 1 FROM item WHERE email = 'a@x.example' AND x())")
        self.assertNotIn("a@x.example", str(e.exception))

    def test_full_scan_warning(self):
        self.answer = False
        with self.assertRaises(ValueError):
            self.t("db_execute", sql="UPDATE item SET price = price WHERE email LIKE '%x%'")
        self.assertIn("full table scan of item", self.asked[0][1])

    def test_gui_execute_and_kill(self):
        r = self.m.db_gui_execute(self.key, self.conn, [{"sql": "UPDATE item SET price=%s WHERE id=%s", "params": [11, 1]}])
        self.assertEqual(r["rowcount"], [1])
        self.x("UPDATE shop_t.item SET price = id * 10")


FAKE_KUBECTL = """#!/usr/bin/env python3
import os, socket, sys, time
a = sys.argv[1:]
with open(os.environ["FAKE_KUBE_ARGS"], "w") as f:
    f.write("\\n".join(a))
if os.environ.get("FAKE_KUBE_FAIL"):
    sys.stderr.write("error: error: listen tcp 127.0.0.1:8888: bind: address already in use\\n")
    sys.exit(1)
if os.environ.get("FAKE_KUBE_SIGNIN"):
    sys.stderr.write("Please visit the following URL in your browser: http://localhost:8888\\n")
    sys.stderr.flush()
    time.sleep(float(os.environ["FAKE_KUBE_SIGNIN"]))
port = int(a[-1].split(":")[0])
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("127.0.0.1", port))
s.listen(5)
print("Forwarding from 127.0.0.1:%d -> %s" % (port, a[-1].split(":")[1]), flush=True)
while True:
    c, _ = s.accept()
    c.close()
"""


class DbK8sTest(DbBase):
    """A K8S reach straight from a kubeconfig file: Piper runs `kubectl port-forward` itself - no dev stack
    tunnel configuration (a project with hooli/hooli-shop-test-mysql.ctx.yaml and nothing else)."""

    def setUp(self):
        so = socket.socket()
        try:
            so.bind(("127.0.0.1", 0))
        except OSError as e:
            self.skipTest("cannot bind a socket here: %s" % e)
        finally:
            so.close()
        super().setUp()
        self.kdir = os.path.join(_env.ROOT, "kube")
        for f, ns in (("hooli/hooli-shop-test-mysql.ctx.yaml", "hooli-shop-test-mysql"),
                      ("hooli/hooli-shop-test-app.ctx.yaml", "hooli-shop-test-app"),
                      ("globex/globex-store-prod-mysql.ctx.yaml", "globex-store-prod-mysql"),
                      ("globex/globex-store-next-app.ctx.yaml", "x"), ("globex/notes.txt", "")):
            os.makedirs(os.path.dirname(os.path.join(self.kdir, f)), exist_ok=True)
            with open(os.path.join(self.kdir, f), "w") as fh:
                fh.write("clusters:\n- name: c\ncontexts:\n- context:\n    namespace: %s\n" % ns)
        self.bin = os.path.join(_env.ROOT, "fake-kubectl")
        with open(self.bin, "w") as f:
            f.write(FAKE_KUBECTL)
        os.chmod(self.bin, 0o755)
        self.args = os.path.join(_env.ROOT, "fake-kube.args")
        os.environ.update(PIPER_KUBECTL_BIN=self.bin, FAKE_KUBE_ARGS=self.args, PIPER_KUBECONFIG_DIR=self.kdir)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("PIPER_KUBECTL_BIN", "FAKE_KUBE_ARGS", "PIPER_KUBECONFIG_DIR",
                                                                    "FAKE_KUBE_FAIL", "FAKE_KUBE_SIGNIN")])
        self.name = self.key + "/test/k8s"
        self.m.db_gui_save(self.key, {"name": self.name, "cls": "test", "engine": "mysql", "database": self.dbs["test"],
                                      "user": "u", "k8s": {"file": "hooli/hooli-shop-test-mysql.ctx.yaml",
                                                           "resource": "service/mysql", "port": 3306}}, "pw-k8s")
        d = common.read_json(dbtools.CONN_FILE, {})
        for c in d["connections"]:
            if c["name"] == self.name:
                c["engine"] = "sqlite"
        common.write_json(dbtools.CONN_FILE, d)
        self.addCleanup(lambda: self.m.db_gui_tunnel(self.key, self.name, "close"))

    def conn(self):
        return [c for g in self.m.db_gui_all()["projects"] for c in g["connections"] if c["name"] == self.name][0]

    def test_mariadb_pin_survives_a_pod_restart_not_another_cluster(self):
        """9.162: MariaDB has no @@server_uuid - the pin was @@server_id at the pod's name, new with every restart of
        a Deployment. A K8S reach pins the Deployment's name and the kubeconfig's cluster + namespace instead."""
        f = os.path.join(self.kdir, "hooli/hooli-shop-test-mysql.ctx.yaml")
        with open(f, "w") as fh:
            fh.write("clusters:\n- cluster:\n    server: https://k8s-test.example:6443\n  name: c\ncontexts:\n"
                     "- context:\n    cluster: c\n    namespace: hooli-shop-test-mysql\n")
        c = {"name": self.name, "cls": "test", "reach": "k8s", "k8s": {"file": "hooli/hooli-shop-test-mysql.ctx.yaml"}}
        pod = lambda name, sid="1": {"server_id": "mariadb:%s@%s" % (sid, name), "hostname": name}
        self.assertEqual(dbtools.pin_id(c, pod("mysql-6f54c8c7f-jtqgh")),
                         "mariadb:1@mysql k8s:https://k8s-test.example:6443/hooli-shop-test-mysql")
        self.assertEqual(dbtools.pin_id(c, pod("mysql-0")), "mariadb:1@mysql-0 k8s:https://k8s-test.example:6443/hooli-shop-test-mysql")
        self.assertEqual(dbtools.pin_id(c, {"server_id": "3e1f-uuid"}), "3e1f-uuid")   # MySQL: the uuid as before
        self.assertEqual(dbtools.pin_id(dict(c, reach="ssh", ssh={"host": "h"}), pod("db1")), "mariadb:1@db1")   # ssh: the host

        class W:
            killed = False
            def kill(self): self.killed = True
        store = lambda: self.m._db_store()["pins"].get(self.name)
        # pinned before 9.162 by the pod's full name: the same pod re-pins without a reset
        d = self.m._db_store(); d["pins"][self.name] = {"server_id": "mariadb:1@mysql-6f54c8c7f-jtqgh", "hostname": "x", "at": 1}
        self.m._db_save(d)
        self.m._db_pin(c, pod("mysql-6f54c8c7f-jtqgh"), W())
        self.assertEqual(store()["server_id"], "mariadb:1@mysql k8s:https://k8s-test.example:6443/hooli-shop-test-mysql")
        self.m._db_pin(c, pod("mysql-7d9b5c4f8-x2k9p"), W())   # the Deployment restarted: still the same server
        for other in ("server: https://k8s-prod.example:6443", "namespace: hooli-shop-prod-mysql"):   # another cluster / namespace
            with open(f) as fh:
                txt = fh.read()
            key = other.split(":")[0]
            with open(f, "w") as fh:
                fh.write(re.sub(r"(?m)^(\s+)%s:.*$" % key, lambda m: m.group(1) + other, txt))
            w = W()
            with self.assertRaises(dbtools.DbError) as e:
                self.m._db_pin(c, pod("mysql-6f54c8c7f-jtqgh"), w)
            self.assertIn("DIFFERENT server", str(e.exception))
            self.assertTrue(w.killed)
            with open(f, "w") as fh:
                fh.write(txt)
        with self.assertRaises(dbtools.DbError):
            self.m._db_pin(c, pod("mysql-6f54c8c7f-jtqgh", sid="2"), W())   # another server id

    def test_kubeconfig_names_with_or_without_a_tag(self):
        # <cluster_id>-<kind>[.<tag>].yaml: a plain .yaml / .yml and a tagged one are clusters, the label drops the suffix
        for n, want in (("a-b-test-mysql.yaml", ("a-b-test", "mysql")), ("a-test-app.yml", ("a-test", "app")),
                        ("a-prod-mysql.team.yaml", ("a-prod", "mysql"))):
            m = dbtools.KUBE_NAME_RX.match(n)
            self.assertEqual((m.group(1), m.group(2)) if m else None, want, n)
        for bad in ("notes.txt", "a-test-mysql.yaml.bak", "-test-mysql.yaml"):
            self.assertIsNone(dbtools.KUBE_NAME_RX.match(bad), bad)
        self.assertEqual(dbtools.k8s_label({"k8s": {"file": "g/a-test-mysql.team.yaml", "resource": "service/mysql", "port": 3306}}),
                         "a-test-mysql service/mysql:3306")

    def test_editor_lists_every_test_prod_kubeconfig_without_a_stack(self):
        r = self.m.db_gui_connections(self.key)
        self.assertEqual(r["tunnel_targets"], [])
        self.assertNotIn("kube_targets", r)   # the machine's list, read once by the editor, not with every project
        r = self.m.db_gui_kube()   # no project needed (the editor lists them before one is picked)
        self.assertEqual([(k["file"], k["env"], k["kind"], k["namespace"]) for k in r["kube_targets"]], [
            ("globex/globex-store-prod-mysql.ctx.yaml", "prod", "mysql", "globex-store-prod-mysql"),
            ("hooli/hooli-shop-test-app.ctx.yaml", "test", "app", "hooli-shop-test-app"),
            ("hooli/hooli-shop-test-mysql.ctx.yaml", "test", "mysql", "hooli-shop-test-mysql")])   # next / notes.txt: no class

    def test_spec_refuses_foreign_files_wrong_class_and_bad_resources(self):
        ok = {"file": "hooli/hooli-shop-test-mysql.ctx.yaml", "resource": "service/mysql", "port": "3306"}
        self.assertEqual(dbtools.k8s_spec(ok, "test"), dict(ok, port=3306))
        for bad, cls in ((dict(ok, file="../hooli/hooli-shop-test-mysql.ctx.yaml"), "test"),
                         (dict(ok, file="/etc/passwd"), "test"), (dict(ok, file="globex/notes.txt"), "test"),
                         (ok, "prod"),   # a test kubeconfig never serves a prod connection
                         (dict(ok, resource="mysql"), "test"), (dict(ok, resource="service/-x"), "test"),
                         (dict(ok, resource="service/a b"), "test"), (dict(ok, port=0), "test")):
            with self.assertRaises(dbtools.DbError, msg=(bad, cls)):
                dbtools.k8s_spec(bad, cls)
        with self.assertRaises(dbtools.DbError):
            self.m.db_gui_save(self.key, {"name": self.key + "/dev/k", "cls": "dev", "engine": "mysql", "k8s": ok})

    def test_open_use_close(self):
        c = self.conn()
        self.assertEqual((c["reach"], c["tunnel"]["env"], c["tunnel"]["state"]), ("k8s", "k8s", "closed"))
        self.assertEqual(c["tunnel"]["target"], "hooli-shop-test-mysql service/mysql:3306")
        self.assertEqual(c["def"]["k8s"]["file"], "hooli/hooli-shop-test-mysql.ctx.yaml")   # Edit reopens it as K8S
        self.assertNotIn("host", c)
        r = self.m.db_gui_meta(self.key, self.name, "objects")
        self.assertIn("customer", [o["name"] for o in r["objects"]])
        self.assertEqual(self.conn()["tunnel"]["state"], "open")
        with open(self.args) as f:
            argv = f.read().split("\n")
        self.assertEqual(argv[:6], ["--kubeconfig", os.path.join(self.kdir, "hooli/hooli-shop-test-mysql.ctx.yaml"),
                                    "port-forward", "--address", "127.0.0.1", "service/mysql"])
        port = int(argv[-1].split(":")[0])
        self.assertEqual(argv[-1], "%d:3306" % port)
        self.assertFalse(dbtools.port_free(port))
        self.m.db_gui_tunnel(self.key, self.name, "close")
        self.assertEqual(self.conn()["tunnel"]["state"], "closed")
        for _ in range(20):
            if dbtools.port_free(port):
                break
            time.sleep(0.1)
        self.assertTrue(dbtools.port_free(port))

    def test_signin_is_announced_and_then_opens(self):
        os.environ["FAKE_KUBE_SIGNIN"] = "1.5"
        from unittest import mock
        with mock.patch.object(self.m, "_db_signin_event") as ev:
            self.m.db_gui_tunnel(self.key, self.name, "open")
        ev.assert_called_once()
        self.assertEqual(ev.call_args[0][1], "http://localhost:8888")
        self.assertEqual(self.conn()["tunnel"]["state"], "open")

    def test_kubelogin_callback_port_taken_says_so(self):
        os.environ["FAKE_KUBE_FAIL"] = "1"
        with self.assertRaises(dbtools.DbError) as e:
            self.m.db_gui_tunnel(self.key, self.name, "open")
        self.assertIn("callback port 127.0.0.1:8888 is taken", str(e.exception))
        self.assertEqual(self.conn()["tunnel"]["state"], "closed")


@unittest.skipUnless(E2E, "PIPER_DB_E2E_MYSQL=host:port:user:password:db not set (run with the drivers' venv python)")
class LiveMySQLAnonymizationTest(unittest.TestCase):
    """The agent's path on a real MySQL 8 production connection with an extension's anonymization rules:
    the driver's source tables decide which values are rewritten; nothing raw reaches the agent."""

    RULES = {"tables": {
        "T_USER": {"columns": {"firstName": {"op": "token", "prefix": "A_", "when": "notnull"},
                               "login": {"op": "email", "domain": "anon.example", "when": {"like": "%@%"}},
                               "socialId": {"op": "column", "column": "id"}}},
        "T_ORDER": {"columns": {"contactPhone": {"op": "const", "value": "555000000"},
                                "data": {"op": "json", "paths": {"$.customer.name": {"op": "column", "column": "id",
                                                                                     "prefix": "name"}}}}},
        "V_USER": {"mask_all": True}}}

    @classmethod
    def setUpClass(cls):
        import pymysql
        host, port, user, pw, db = E2E.split(":")
        cls.raw = pymysql.connect(host=host, port=int(port), user=user, password=pw, autocommit=True)
        k = cls.raw.cursor()
        k.execute("DROP USER IF EXISTS 'anonro'@'%'")
        try:   # MySQL (started with --mysql-native-password=ON on 8.4); MariaDB has its own syntax
            k.execute("CREATE USER 'anonro'@'%' IDENTIFIED WITH mysql_native_password BY 'live-pw'")
        except pymysql.MySQLError:
            k.execute("CREATE USER 'anonro'@'%' IDENTIFIED BY 'live-pw'")
        for s in ("DROP DATABASE IF EXISTS anon_t", "CREATE DATABASE anon_t",
                  "GRANT SELECT, SHOW VIEW ON `anon_t`.* TO 'anonro'@'%'",
                  "DROP DATABASE IF EXISTS anon_other", "CREATE DATABASE anon_other",
                  "CREATE TABLE anon_other.T_X (id INT PRIMARY KEY)", "GRANT SELECT ON `anon_other`.* TO 'anonro'@'%'",
                  "CREATE TABLE anon_t.T_USER (id INT PRIMARY KEY, login VARCHAR(100), firstName VARCHAR(50), "
                  "socialId VARCHAR(20), phone VARCHAR(20))",
                  "CREATE TABLE anon_t.T_ORDER (id INT PRIMARY KEY, number VARCHAR(20), customer VARCHAR(100), "
                  "contactPhone VARCHAR(20), data JSON)",
                  "INSERT INTO anon_t.T_USER VALUES (1, 'jan@shop.example', 'Jan', 'sn-1', '+420602'), (2, 'eva', 'Eva', NULL, NULL)",
                  "INSERT INTO anon_t.T_ORDER VALUES (10, 'B1', 'jan@shop.example', '+420601000001', "
                  "'{\"customer\": {\"name\": \"Jan Novak\", \"zip\": \"11000\"}}'), (11, 'B2', 'eva', '+420601000002', NULL)",
                  "CREATE VIEW anon_t.V_USER AS SELECT id, firstName AS fn FROM anon_t.T_USER"):
            k.execute(s)
        cls.root = _env.make_project("dbanonlive", {"src/A.java": "class A {}\n"})
        cls.key = "team-x/dbanonlive"
        _env.register(cls.key, cls.root)
        os.environ["PIPER_DB_PYTHON"] = sys.executable
        cls.m = _env.manager(cls)
        cls.conn = cls.key + "/prod/anon_t"
        cls.m.db_gui_save(cls.key, {"name": cls.conn, "cls": "prod", "engine": "mysql", "host": host, "port": int(port),
                                    "user": "anonro", "database": "anon_t"}, "live-pw")

    @classmethod
    def tearDownClass(cls):
        for w in list(cls.m._db_workers.values()):
            w.kill()
        os.environ.pop("PIPER_DB_PYTHON", None)
        cls.raw.cursor().execute("DROP DATABASE IF EXISTS anon_t")
        cls.raw.cursor().execute("DROP DATABASE IF EXISTS anon_other")

    def setUp(self):
        import sessions
        self.asked, self.answer = [], True

        def ask(kind, s, summary, payload, timeout=840, always="", result=None, late=False):
            self.asked.append((kind, payload))
            if result is not None:
                result.update(always=False, answered=True)
            return self.answer if payload.get("personal_filter") else True   # the prod read card: yes
        self.m.ask = ask
        self.m._db_anon_cache.clear()
        self.reads = []
        real_each = dbtools.extensions.each

        def hook(conn, read):
            if conn["database"].lower() != "anon_t":
                return None   # like an extension's database without rules (information_schema)
            self.reads.append(read("SELECT COUNT(*) FROM T_USER"))
            return self.RULES
        patcher = mock.patch.object(dbtools.extensions, "each",
                                    side_effect=lambda a: [hook] if a == "db_anonymization" else real_each(a))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.s = sessions.Session(kind="project", project=self.key, path=self.root, state="ready")
        self.m.sessions[self.s.id] = self.s
        self.addCleanup(self.m.sessions.pop, self.s.id, None)

    def t(self, tool, **a):
        self.m._db_req.t0 = time.time()
        return self.m.tool(self.s, tool, dict(a, connection=self.conn))

    def personal_cards(self):
        return [p for k, p in self.asked if k == "db_unmask" and p.get("personal_filter")]

    def test_join_of_users_and_orders_is_anonymized(self):
        r = self.t("db_query", sql="SELECT u.id, firstName, CONCAT(firstName, ' - ', login) AS label, u.login, o.number, "
                                   "o.contactPhone, o.data, u.socialId FROM T_USER u LEFT JOIN T_ORDER o "
                                   "ON o.customer = u.login WHERE u.id IN (1, 2) ORDER BY u.id")
        self.assertEqual(self.personal_cards(), [])
        jan, eva = r["rows"]
        self.assertEqual(jan[0], 1)
        self.assertRegex(jan[1], r"^A_[0-9a-f]{8}$")
        self.assertEqual(jan[2], dbtools.MASK)                 # an expression over personal data
        self.assertRegex(jan[3], r"^[0-9a-f]{16}@anon\.example$")
        self.assertEqual(jan[4:6], ["B1", "555000000"])
        self.assertEqual(json.loads(jan[6]), {"customer": {"name": dbtools.MASK, "zip": "11000"}})   # o.id not read
        self.assertEqual(jan[7], "1")
        self.assertEqual(eva[3], "eva")                        # not an e-mail: the rule keeps it, like the dump
        self.assertIsNone(eva[7])
        text = json.dumps(r)
        for raw in ("jan@shop.example", "Jan", "Novak", "+420601", "sn-1"):
            self.assertNotIn(raw, text)
        self.assertEqual(self.reads, [[[2]]])                  # the rules read once, with the session's own read
        cell = self.t("db_cell", result_id=r["result_id"], row=0, column="login")
        self.assertEqual(cell["value"], jan[3])
        r = self.t("db_query", sql="SELECT o.id, o.data FROM T_ORDER o ORDER BY o.id")
        self.assertEqual(json.loads(r["rows"][0][1]), {"customer": {"name": "name10", "zip": "11000"}})

    def test_a_mask_word_column_the_rules_leave_is_readable(self):
        """2026-11-30: the old name masking hid T_USER.phone although the dump the rules describe keeps it."""
        r = self.t("db_query", sql="SELECT u.id, u.phone, u.firstName FROM T_USER u ORDER BY u.id")
        self.assertEqual([row[1] for row in r["rows"]], ["+420602", None])
        self.assertRegex(r["rows"][0][2], r"^A_[0-9a-f]{8}$")
        self.assertNotIn("phone", r.get("masked_columns", []))
        r = self.t("db_query", sql="SELECT CONCAT(u.phone, '') AS p FROM T_USER u WHERE u.id = 1")
        self.assertEqual(r["rows"], [[dbtools.MASK]])          # computed: the mask words, as before

    def test_another_schema_does_not_drop_the_rules_and_a_condition_in_the_select_list_asks(self):
        """2026-11-21 review on a real server: `schema` = information_schema with a qualified table read the
        rules of information_schema (none); CASE WHEN login LIKE … answered through its NULL."""
        r = self.t("db_query", schema="information_schema",
                   sql="SELECT u.firstName, u.login FROM anon_t.T_USER u ORDER BY u.id")
        self.assertRegex(r["rows"][0][0], r"^A_[0-9a-f]{8}$")
        self.assertRegex(r["rows"][0][1], r"@anon\.example$")
        self.assertNotIn("Jan", json.dumps(r))
        self.t("db_query", schema="information_schema", sql="SELECT u.id FROM anon_t.T_USER u WHERE u.login LIKE 'j%'")
        self.assertEqual(len(self.personal_cards()), 1)
        r = self.t("db_query", sql="SELECT id, CASE WHEN login LIKE 'j%' THEN 1 END AS c FROM T_USER ORDER BY id")
        self.assertEqual(len(self.personal_cards()), 2)
        self.assertEqual([row[1] for row in r["rows"]], [dbtools.MASK, dbtools.MASK])   # 1 and NULL alike

    def test_inner_alias_view_and_union_are_masked(self):
        r = self.t("db_query", sql="SELECT d.x, d.id FROM (SELECT login AS x, id FROM T_USER) d ORDER BY d.id")
        self.assertEqual([row[0] for row in r["rows"]], [dbtools.MASK, dbtools.MASK])
        self.assertEqual([row[1] for row in r["rows"]], [1, 2])
        r = self.t("db_query", sql="WITH c AS (SELECT firstName AS id FROM T_USER) SELECT id FROM c")
        self.assertEqual({row[0] for row in r["rows"]}, {dbtools.MASK})
        r = self.t("db_query", sql="SELECT fn FROM V_USER")
        self.assertEqual({row[0] for row in r["rows"]}, {dbtools.MASK})
        r = self.t("db_query", sql="SELECT firstName FROM T_USER UNION ALL SELECT number FROM T_ORDER")
        self.assertEqual({row[0] for row in r["rows"]}, {dbtools.MASK})
        self.assertNotIn("Jan", json.dumps(r))

    def test_selecting_rows_by_personal_data_asks_and_a_refusal_runs_nothing(self):
        self.answer = False
        with self.assertRaises(ValueError) as e:
            self.t("db_query", sql="SELECT id FROM T_USER WHERE login LIKE 'jan%'")
        self.assertIn("nothing ran", str(e.exception))
        self.assertIn("login in a condition", self.personal_cards()[0]["personal_filter"][0])
        with self.assertRaises(ValueError):
            self.t("db_explain", sql="SELECT id FROM T_USER WHERE login = 'jan@shop.example'")
        with self.assertRaises(ValueError):
            self.t("db_preview", table="T_USER", where="firstName = 'Jan'")
        self.assertEqual(len(self.personal_cards()), 3)
        self.answer = True
        r = self.t("db_query", sql="SELECT id FROM T_USER WHERE login LIKE 'jan%'")
        self.assertEqual(r["rows"], [[1]])
        self.assertEqual(len(self.personal_cards()), 4)

    def test_review_findings_hold_on_the_server(self):
        """2026-11-24 the seventh review and the strict gate on a real server (also run on MariaDB): an executable
        MariaDB comment is refused, text after `--` and a non-ASCII space (an identifier to the server) is scanned,
        a nested read over a rule table asks, an unread table list of another database fails closed."""
        self.answer = False
        with self.assertRaises(ValueError):
            self.t("db_query", sql="SELECT id FROM T_USER WHERE id = 1 /*M! AND login LIKE 'j%' */")
        with self.assertRaises(ValueError):
            self.t("db_query", sql="SELECT id FROM T_USER WHERE id = 1 --\u00a0\nAND login LIKE 'j%'")
        with self.assertRaises(ValueError):
            self.t("db_query", sql="SELECT id, '' || zone e FROM (SELECT id, login AS zone FROM T_USER) a ORDER BY e")
        with self.assertRaises(ValueError):
            self.t("db_query", sql="SELECT id FROM T_USER WHERE id IN (SELECT id FROM T_USER WHERE id > 0)")
        self.assertEqual(len(self.personal_cards()), 3)
        self.answer = True
        host, port, _, _, _ = E2E.split(":")
        conn = self.key + "/test/anon_other"
        self.m.db_gui_save(self.key, {"name": conn, "cls": "test", "engine": "mysql", "host": host, "port": int(port),
                                      "user": "anonro", "database": "anon_other"}, "live-pw")
        self.m._db_req.t0 = time.time()
        r = self.m.tool(self.s, "db_query", {"connection": conn,
                                             "sql": "SELECT id, firstName FROM (anon_t.T_USER) ORDER BY id"})
        self.assertEqual([row[0] for row in r["rows"]], [1, 2])
        self.assertEqual({row[1] for row in r["rows"]}, {dbtools.MASK})
        self.assertNotIn("Jan", json.dumps(r))


PG_E2E = os.environ.get("PIPER_DB_E2E_PG", "")


@unittest.skipUnless(PG_E2E, "PIPER_DB_E2E_PG=host:port:user:password:db not set (run with the drivers' venv python)")
class LivePostgresAnonymizationTest(unittest.TestCase):
    """The agent's path on a real PostgreSQL production connection with an extension's anonymization rules: the
    driver's table OIDs decide which values are rewritten; whole rows, nesting and personal filters ask."""

    RULES = {"tables": {"t_user": {"columns": {"first_name": {"op": "token", "prefix": "A_", "when": "notnull"},
                                                "login": {"op": "email", "domain": "anon.example",
                                                          "when": {"like": "%@%"}}}},
                        "t_order": {"columns": {"contact_phone": {"op": "const", "value": "555000000"}}}}}

    @classmethod
    def setUpClass(cls):
        import psycopg
        host, port, user, pw, db = PG_E2E.split(":")
        cls.db = db
        cls.raw = psycopg.connect(host=host, port=int(port), user=user, password=pw, dbname=db, autocommit=True)
        for s in ("DROP TABLE IF EXISTS t_order", "DROP TABLE IF EXISTS t_user", "DROP ROLE IF EXISTS anonro",
                  "CREATE ROLE anonro LOGIN PASSWORD 'live-pw'",
                  "CREATE TABLE t_user (id INT PRIMARY KEY, login TEXT, first_name TEXT)",
                  "CREATE TABLE t_order (id INT PRIMARY KEY, number TEXT, user_id INT, contact_phone TEXT)",
                  "INSERT INTO t_user VALUES (1, 'jan@shop.example', 'Jan'), (2, 'eva', 'Eva')",
                  "INSERT INTO t_order VALUES (10, 'B1', 1, '+420601000001'), (11, 'B2', 2, '+420601000002')",
                  "GRANT SELECT ON t_user, t_order TO anonro"):
            cls.raw.execute(s)
        cls.root = _env.make_project("dbanonpg", {"src/A.java": "class A {}\n"})
        cls.key = "team-x/dbanonpg"
        _env.register(cls.key, cls.root)
        os.environ["PIPER_DB_PYTHON"] = sys.executable
        cls.m = _env.manager(cls)
        cls.conn = cls.key + "/prod/pg"
        cls.m.db_gui_save(cls.key, {"name": cls.conn, "cls": "prod", "engine": "postgres", "host": host,
                                    "port": int(port), "user": "anonro", "database": db}, "live-pw")

    @classmethod
    def tearDownClass(cls):
        for w in list(cls.m._db_workers.values()):
            w.kill()
        os.environ.pop("PIPER_DB_PYTHON", None)
        for s in ("DROP TABLE IF EXISTS t_order", "DROP TABLE IF EXISTS t_user", "DROP ROLE IF EXISTS anonro"):
            cls.raw.execute(s)

    def setUp(self):
        import sessions
        self.asked, self.answer = [], True

        def ask(kind, s, summary, payload, timeout=840, always="", result=None, late=False):
            self.asked.append((kind, payload))
            if result is not None:
                result.update(always=False, answered=True)
            return self.answer if payload.get("personal_filter") else True
        self.m.ask = ask
        self.m._db_anon_cache.clear()
        real_each = dbtools.extensions.each

        def hook(conn, read):
            return self.RULES if conn["database"] == self.db else None
        patcher = mock.patch.object(dbtools.extensions, "each",
                                    side_effect=lambda a: [hook] if a == "db_anonymization" else real_each(a))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.s = sessions.Session(kind="project", project=self.key, path=self.root, state="ready")
        self.m.sessions[self.s.id] = self.s
        self.addCleanup(self.m.sessions.pop, self.s.id, None)

    def t(self, tool, **a):
        self.m._db_req.t0 = time.time()
        return self.m.tool(self.s, tool, dict(a, connection=self.conn))

    def personal_cards(self):
        return [p for k, p in self.asked if k == "db_unmask" and p.get("personal_filter")]

    def test_a_join_is_anonymized_by_the_source_table(self):
        r = self.t("db_query", sql="SELECT u.id, u.first_name, u.login, o.number, o.contact_phone, "
                                   "u.first_name || ' ' || u.login AS label FROM t_user u JOIN t_order o "
                                   "ON o.user_id = u.id ORDER BY u.id")
        self.assertEqual(self.personal_cards(), [])
        jan, eva = r["rows"]
        self.assertRegex(jan[1], r"^A_[0-9a-f]{8}$")
        self.assertRegex(jan[2], r"^[0-9a-f]{16}@anon\.example$")
        self.assertEqual(jan[3:5], ["B1", "555000000"])
        self.assertEqual(jan[5], dbtools.MASK)
        self.assertEqual(eva[2], "eva")
        for raw in ("jan@shop.example", "Jan", "+420601"):
            self.assertNotIn(raw, json.dumps(r))

    def test_filters_whole_rows_and_nesting_ask(self):
        self.answer = False
        for sql in ("SELECT id FROM t_user WHERE login LIKE 'jan%'",
                    "SELECT to_jsonb(u)::text FROM t_user u",
                    "SELECT id FROM t_user u WHERE u::text LIKE '%jan%'",
                    "SELECT id FROM t_order WHERE user_id IN (SELECT id FROM t_user)",
                    "WITH c AS (SELECT login FROM t_user) SELECT count(*) FROM c"):
            with self.subTest(sql=sql):
                n = len(self.personal_cards())
                with self.assertRaises(ValueError):
                    self.t("db_query", sql=sql)
                self.assertEqual(len(self.personal_cards()), n + 1)

    def test_an_error_does_not_quote_a_value(self):
        with self.assertRaises(Exception) as e:
            self.t("db_query", sql="SELECT login::int FROM t_user WHERE id = 1")
        self.assertNotIn("jan@shop.example", str(e.exception))

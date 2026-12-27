"""The DB driver process (dbworker.py): a fake driver for the protocol and the transaction
discipline, and - with PIPER_DB_E2E_MYSQL=host:port:user:password:db and pymysql importable (the
drivers' venv) - the live invariants against a throwaway MySQL 8:
UPDATE / CREATE through the read connection fail with 1792, a preview leaves InnoDB data
unchanged, KILL QUERY stops a long statement, a big result is cut, not drained."""
import io
import re
import json
import os
import threading
import time
import types
import unittest

import _env  # noqa: F401
import dbworker as W


class FakeCursor:
    def __init__(self, db):
        self.db, self.description, self.rowcount, self.lastrowid, self._rows = db, None, -1, None, []

    def execute(self, sql, params=None, prepare=None):
        self.db.log.append(sql)
        if self.db.status is not None:   # SERVER_STATUS_IN_TRANS as MySQL reports it after each statement
            if "DEADLOCK" in sql:   # InnoDB rolls the whole transaction back (a DDL: committed before it waited)
                self.db.status = 0
                raise RuntimeError(1213, "Deadlock found when trying to get lock; try restarting transaction")
            if sql.startswith(("START TRANSACTION", "BEGIN", "UPDATE")) or re.search(r"AND CHAIN|ROLLBACK TO", sql) \
                    or sql.startswith("SELECT") and " FROM " in sql:   # autocommit off: a change, a table read begins one
                self.db.status = 1
            elif sql.startswith(("ALTER", "COMMIT", "ROLLBACK", "LOCK")):   # implicit commit (before the DDL runs, even if it fails)
                self.db.status = 0
        if "FAIL" in sql:
            raise RuntimeError("boom with secret-pw inside")
        if sql.startswith("SELECT @@session.transaction_read_only"):
            self.description, self._rows = [("ro", 1)], [(0 if self.db.escaped else 1,)]
        elif sql.startswith("SELECT @@server_uuid"):
            self.description, self._rows = [("u", 1)] * 4, [("uuid-1", "host", "8.0", "db")]
        elif sql.startswith("SELECT"):
            n = self.db.rows
            self.description, self._rows = [("a", 3), ("b", 253)], [(i, "x" * self.db.cell) for i in range(n)]
        elif sql.startswith("UPDATE"):
            self.description, self.rowcount = None, self.db.affected

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchmany(self, n):
        return self._rows[:n]

    def fetchall(self):
        return self._rows

    def close(self):
        pass


class FakeConn:
    def __init__(self, db, mode):
        self.db, self.mode = db, mode

    def cursor(self, *a, **k):
        return FakeCursor(self.db)

    def rollback(self):
        self.db.log.append("ROLLBACK")
        if self.db.status is not None:
            self.db.status = 0

    def commit(self):
        self.db.log.append("COMMIT")
        if self.db.status is not None:
            self.db.status = 0
        if self.db.commit_fails:
            raise ConnectionError("lost connection")

    def ping(self, reconnect=False):
        if self in self.db.dead:
            raise ConnectionError("(2013, 'Lost connection to MySQL server during query')")

    def thread_id(self):
        return 7

    @property
    def server_status(self):
        return self.db.status

    def close(self):
        pass


class FakeDriver(W.MySQL):
    db = None

    def __init__(self, spec, mod=None):
        W.Driver.__init__(self, spec, None)

    def connect(self, mode):
        self.db.connects.append(mode)
        return FakeConn(self.db, mode)

    def cursor(self, conn, unbuffered):
        return conn.cursor()

    def kill(self, ctrl, tid):
        self.db.log.append("KILL QUERY %d" % tid)

    def warnings(self, cur):
        return []

    def type_name(self, code):
        return str(code)


class DB:
    def __init__(self):
        self.log, self.connects, self.rows, self.cell, self.affected = [], [], 3, 5, 2
        self.escaped, self.commit_fails = False, False
        self.dead = []   # connections the server killed: ping raises
        self.status = None   # pymysql's server_status; None = not reported (the old fakes)


class FakeWorker(unittest.TestCase):
    def setUp(self):
        self.db = DB()
        FakeDriver.db = self.db
        self.w = W.Worker(drivers={"mysql": FakeDriver}, out=io.StringIO())
        r = self.w.handle({"op": "open", "spec": {"engine": "mysql", "password": "secret-pw"}})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"]["server_id"], "uuid-1")

    def test_mysql_time_keys_keep_microseconds_and_sign(self):
        from datetime import timedelta
        for delta, shown in ((timedelta(hours=10), "10:00:00"),
                             (timedelta(hours=10, microseconds=123456), "10:00:00.123456"),
                             (timedelta(microseconds=-1), "-00:00:00.000001"),
                             (-timedelta(hours=838, seconds=1, microseconds=501), "-838:00:01.000501")):
            self.assertEqual(W.jsonable(delta, 100), (shown, False))

    def test_binary_values_stay_hex_even_when_the_bytes_are_utf8_text(self):
        for value, shown in ((b"abc", "0x616263"), (b"\x00\x01\xff", "0x0001ff"), (b"", "0x")):
            self.assertEqual(W.jsonable(value, 100), (shown, False))
        self.assertEqual(W.jsonable(b"abc", 6), ("0x6162", True))

    def test_grid_rowcount_conflict_is_not_committed(self):
        self.db.affected = 0
        response = self.w.handle({"op": "execute", "statements": [
            {"sql": "UPDATE t SET a = 2 WHERE a = 1", "expect_rowcount": 1},
        ]})
        self.assertFalse(response["ok"])
        self.assertEqual(response["code"], "conflict")
        self.assertNotIn("COMMIT", self.db.log)
        self.assertIn("ROLLBACK", self.db.log)

    def test_grid_conflict_rolls_back_an_open_transaction_on_every_engine(self):
        self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 1"}]})
        self.assertTrue(self.w.tx_open)
        self.db.affected = 0
        response = self.w.handle({"op": "tx_exec", "statements": [
            {"sql": "UPDATE t SET a = 2 WHERE a = 1", "expect_rowcount": 1},
        ]})
        self.assertFalse(response["ok"])
        self.assertEqual(response["code"], "conflict")
        self.assertFalse(self.w.tx_open)
        self.assertEqual(self.db.log[-1], "ROLLBACK")

    def test_console_reports_each_incomplete_value_before_a_copy_or_export(self):
        self.db.rows = 2
        self.db.cell = W.MAX_CELL_FULL + 1
        result = self.w.handle({"op": "tx_exec", "statements": [{"sql": "SELECT a,b FROM t"}]})
        row = result["result"]["results"][0]
        self.assertEqual(len(row["rows"][0][1]), W.MAX_CELL_FULL)
        self.assertEqual(row["truncated_cells"], [[0, "b"], [1, "b"]])
        self.assertFalse(row["truncated"])  # no more rows, still incomplete values

    def test_console_worker_keeps_only_its_write_connection_between_requests(self):
        result = self.w.handle({"op": "open", "spec": {"engine": "mysql"}, "transient_reads": True})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.w.conns, {})
        result = self.w.handle({"op": "tx_exec", "statements": [{"sql": "SELECT 1"}]})
        self.assertTrue(result["result"]["tx_open"], result)
        write = self.w.conns["write"]
        result = self.w.handle({"op": "query", "sql": "SELECT 1"})
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.w.conns, {"write": write})
        self.assertTrue(self.w.tx_open)

    def test_console_cannot_silently_write_a_different_schema_in_an_open_transaction(self):
        first = self.w.handle({"op": "tx_exec", "schema": "a", "statements": [{"sql": "UPDATE t SET a = 1"}]})
        self.assertTrue(first["ok"], first)
        self.db.log.clear()
        second = self.w.handle({"op": "tx_exec", "schema": "b", "statements": [{"sql": "UPDATE t SET a = 2"}]})
        self.assertFalse(second["ok"], second)
        self.assertEqual(second["code"], "tx_schema")
        self.assertNotIn("UPDATE t SET a = 2", self.db.log)
        self.assertTrue(self.w.tx_open, "the first transaction must remain available for rollback")
        self.assertEqual(self.w.handle({"op": "tx_state"})["result"]["schema"], "a")
        self.w.handle({"op": "tx_rollback"})
        fresh = self.w.handle({"op": "tx_exec", "schema": "b", "statements": [{"sql": "UPDATE t SET a = 3"}]})
        self.assertTrue(fresh["ok"], fresh)

    def tx(self, *stmts, **kw):
        return self.w.handle({"op": "tx_exec", "statements": [dict(zip(("sql", "kind", "lead", "plain"), x)) for x in stmts], **kw})

    def test_console_sees_mysql_end_the_transaction_with_a_ddl(self):
        # 2026-12-16 prod: after ALTER TABLE ... ADD INDEX the banner kept asking for Commit / Rollback
        self.db.status = 0
        first = self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        self.assertTrue(first["result"]["tx_open"], first)
        self.db.log.clear()
        ddl = self.tx(("ALTER TABLE t ADD INDEX ix (a)", "ddl", "ALTER"))
        self.assertTrue(ddl["ok"], ddl)
        self.assertFalse(ddl["result"]["tx_open"])
        self.assertEqual(ddl["result"]["ended"], "committed")
        self.assertEqual(ddl["result"]["results"][0]["tx_ended"], "committed")
        self.assertIn("DO 0", self.db.log, "the state is asked afresh, not read from the last reply")
        self.assertFalse(self.w.handle({"op": "tx_state"})["result"]["tx_open"])
        # the next statement begins a new transaction on the same connection (its session settings stay)
        conn = self.w.conns["write"]
        nxt = self.tx(("UPDATE t SET a = 2", "dml", "UPDATE"))
        self.assertTrue(nxt["result"]["tx_open"])
        self.assertIs(self.w.conns["write"], conn)
        # a DDL then a change in one batch: the DDL committed what was open, the change is open again
        both = self.tx(("ALTER TABLE t ADD INDEX iy (b)", "ddl", "ALTER"), ("UPDATE t SET a = 3", "dml", "UPDATE"))
        self.assertTrue(both["result"]["tx_open"])
        self.assertEqual(both["result"]["results"][0]["tx_ended"], "committed")
        self.assertNotIn("tx_ended", both["result"]["results"][1])
        self.assertTrue(self.w.tx_open)

    def test_console_names_how_the_server_ended_the_transaction(self):
        self.db.status = 0
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        rolled = self.tx(("ROLLBACK", "other", "ROLLBACK"))
        self.assertEqual(rolled["result"]["ended"], "rolled_back", "a typed ROLLBACK is no commit")
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        self.assertEqual(self.tx(("COMMIT", "other", "COMMIT"))["result"]["ended"], "committed")
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        dead = self.tx(("UPDATE t SET a = 2 DEADLOCK", "dml", "UPDATE"))
        self.assertFalse(dead["ok"])
        self.assertIn("rolled back", dead["error"])
        self.assertNotIn("committed", dead["error"])
        self.assertFalse(self.w.tx_open)

    def test_console_failed_ddl_reports_the_implicit_commit(self):
        self.db.status = 0
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        r = self.tx(("ALTER TABLE t FAIL", "ddl", "ALTER"))
        self.assertFalse(r["ok"])
        self.assertIn("MySQL commits implicitly", r["error"])
        self.assertFalse(self.w.tx_open)

    def test_console_plain_reads_end_the_transaction_they_began(self):
        self.db.status = 0
        r = self.tx(("SELECT a FROM t", "select", "SELECT", True))
        self.assertTrue(r["ok"], r)
        self.assertFalse(r["result"]["tx_open"])
        self.assertEqual(r["result"]["ended"], "read_only")
        self.assertEqual(self.db.log[-1], "ROLLBACK", "a read is rolled back, whatever function it called")
        self.assertEqual(len(r["result"]["results"][0]["rows"]), 3)
        self.assertTrue(r["result"]["new_session"], "the first batch connects")
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        inside = self.tx(("SELECT a FROM t", "select", "SELECT", True))
        self.assertTrue(inside["result"]["tx_open"], "a read never ends a transaction it did not begin")
        self.assertNotIn("new_session", inside["result"], "the same connection: its session stays")
        self.assertEqual(inside["result"]["affected"], 2)
        self.w.handle({"op": "tx_rollback"})
        # a SET of a session setting changes nothing to commit either
        self.assertFalse(self.tx(("SET SESSION lock_wait_timeout = 7", "other", "SET", True))["result"]["tx_open"])
        # live dbprod 2026-12-16: a ROLLBACK undid a PostgreSQL SET (statement_timeout) - SET only: COMMIT
        self.assertEqual(self.db.log[-1], "COMMIT", "a transactional SET (PostgreSQL) stays in force")
        self.tx(("SET @x = 1", "other", "SET", True), ("SELECT a FROM t", "select", "SELECT", True))
        self.assertEqual(self.db.log[-1], "ROLLBACK", "SET with a read: rolled back (the read may have called anything)")
        # a read that is not plain (FOR UPDATE, a stored function) keeps it
        self.assertTrue(self.tx(("SELECT a FROM t FOR UPDATE", "select", "SELECT", False))["result"]["tx_open"])
        self.w.handle({"op": "tx_rollback"})
        # review 2026-12-16: a FAILED plain read left the transaction it began open (a banner for nothing)
        bad = self.tx(("SELECT FAIL FROM t", "select", "SELECT", True))
        self.assertFalse(bad["ok"])
        self.assertIn("nothing was changed", bad["error"])
        self.assertFalse(self.w.tx_open)
        self.assertFalse(self.w.handle({"op": "tx_state"})["result"]["tx_open"])
        # review 2026-12-16: ALTER; SELECT - the read after the implicit commit began a new one (IN_TRANS): ended too
        both = self.tx(("ALTER TABLE t ADD INDEX ix (a)", "ddl", "ALTER"), ("SELECT a FROM t", "select", "SELECT", True))
        self.assertTrue(both["ok"], both)
        self.assertFalse(both["result"]["tx_open"])
        self.assertEqual(both["result"]["ended"], "committed")

    def test_console_ddl_failing_on_a_lock_still_committed(self):
        """Review 2026-12-16: ALTER waiting on a metadata lock fails with 1205 / 1213 AFTER MySQL committed
        the open transaction - "rolled back" would invite running the committed UPDATE again."""
        self.db.status = 0
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        r = self.tx(("ALTER TABLE t ADD INDEX ix (a) DEADLOCK", "ddl", "ALTER"))
        self.assertFalse(r["ok"])
        self.assertIn("committed", r["error"])
        self.assertNotIn("rolled back", r["error"])
        self.assertFalse(self.w.tx_open)
        self.assertEqual(self.w.handle({"op": "tx_state"})["result"]["ended"], "committed")

    def test_console_typed_begin_or_chain_commits_the_open_transaction(self):
        """Review 2026-12-16: START TRANSACTION / BEGIN inside an open MySQL transaction commits it and
        opens a new one - IN_TRANS stays 1, the banner must still say the earlier rows are saved."""
        self.db.status = 0
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        for sql, lead in (("START TRANSACTION", "START"), ("BEGIN", "BEGIN"), ("COMMIT AND CHAIN", "COMMIT")):
            self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
            r = self.tx((sql, "other", lead))
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"]["results"][0].get("tx_ended"), "committed", sql)
            self.assertTrue(r["result"]["tx_open"], sql)
            self.assertEqual(r["result"]["affected"], 0, "the rows before it are no longer pending")
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        chain = self.tx(("ROLLBACK AND CHAIN", "other", "ROLLBACK"))
        self.assertEqual(chain["result"]["results"][0].get("tx_ended"), "rolled_back")
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        sp = self.tx(("ROLLBACK TO SAVEPOINT s1", "other", "ROLLBACK"))
        self.assertNotIn("tx_ended", sp["result"]["results"][0], "a savepoint rollback stays inside")
        self.assertTrue(sp["result"]["tx_open"])

    def test_console_counts_only_the_rows_still_pending(self):
        self.db.status = 0
        r = self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"), ("ALTER TABLE t ADD INDEX ix (a)", "ddl", "ALTER"),
                    ("UPDATE t SET a = 2", "dml", "UPDATE"))
        self.assertEqual((r["result"]["tx_open"], r["result"]["affected"]), (True, 2))
        # and after a failed batch the state tells it (the GUI asks after an error)
        bad = self.tx(("UPDATE t SET a = 3", "dml", "UPDATE"), ("ALTER TABLE t FAIL", "ddl", "ALTER"))
        self.assertFalse(bad["ok"])
        st = self.w.handle({"op": "tx_state"})["result"]
        self.assertEqual((st["tx_open"], st["affected"], st["ended"]), (False, 0, "committed"))

    def test_console_session_locks_keep_commit_and_rollback_until_released(self):
        """Review 2026-12-16: LOCK TABLES commits (the transaction ends) but its locks stay with the
        kept connection - the banner stays until Commit / Rollback releases them."""
        self.db.status = 0
        r = self.tx(("LOCK TABLES t WRITE", "other", "LOCK"))
        self.assertTrue(r["result"]["tx_open"], r)
        self.assertEqual(r["result"]["locks"], ["tables"])
        named = self.tx(("SELECT GET_LOCK('job', 5)", "select", "SELECT", True))
        self.assertEqual(named["result"]["locks"], ["named", "tables"])
        self.db.log.clear()
        done = self.w.handle({"op": "tx_rollback"})["result"]
        self.assertFalse(done["tx_open"])
        self.assertIn("UNLOCK TABLES", self.db.log)
        self.assertIn("DO RELEASE_ALL_LOCKS()", self.db.log)
        self.assertNotIn("locks", done)
        # review 2026-12-16 (2nd): locks Commit / Rollback did not release, and a lock-only Commit read as "outcome unknown"
        for sql, lead, kind, held in (("SELECT pg_try_advisory_lock(1)", "SELECT", "select", "named"),
                                      ("FLUSH TABLES t FOR EXPORT", "FLUSH", "other", "tables"),
                                      ("LOCK INSTANCE FOR BACKUP", "LOCK", "other", "instance")):
            got = self.tx((sql, kind, lead))["result"]
            self.assertIn(held, got.get("locks", []), sql)
            self.db.log.clear()
            done = self.w.handle({"op": "tx_commit"})["result"]
            self.assertNotIn("locks", done, sql)
            if held == "instance":
                self.assertIn("UNLOCK INSTANCE", self.db.log)
        self.tx(("LOCK INSTANCE FOR BACKUP", "other", "LOCK"))
        self.assertNotIn("instance", self.tx(("UNLOCK INSTANCE", "other", "UNLOCK"))["result"].get("locks", []))
        self.w.handle({"op": "tx_rollback"})
        self.db.status = 0
        self.tx(("LOCK TABLES t WRITE", "other", "LOCK"))
        only = self.w.handle({"op": "tx_commit"})["result"]
        self.assertEqual((only["committed"], only.get("released")), (False, True))
        self.w.drv.engine = "postgres"   # PostgreSQL's LOCK TABLE ends with its transaction: no session lock
        try:
            self.w._locks_follow({"sql": "LOCK TABLE t IN EXCLUSIVE MODE", "lead": "LOCK"})
            self.assertEqual(self.w.locks_held, set())
        finally:
            self.w.drv.engine = "mysql"

    def test_console_without_a_server_state_trusts_only_a_typed_end(self):
        """Oracle / a driver without in_tx: a typed COMMIT / ROLLBACK ended it; a savepoint did not."""
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        self.assertEqual(self.tx(("COMMIT", "other", "COMMIT"))["result"].get("ended"), "committed")
        self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"))
        sp = self.tx(("ROLLBACK TO SAVEPOINT s", "other", "ROLLBACK"))
        self.assertTrue(sp["result"]["tx_open"])
        self.assertEqual(self.tx(("ROLLBACK", "other", "ROLLBACK"))["result"].get("ended"), "rolled_back")
        ora = W.Oracle({}, mod=types.SimpleNamespace(defaults=types.SimpleNamespace()))
        self.assertEqual(ora.ends_tx({"sql": "ALTER TABLE t ADD c INT", "kind": "ddl", "lead": "ALTER"}), "committed")
        self.assertIsNone(ora.ends_tx({"sql": "UPDATE t SET a = 1", "kind": "dml", "lead": "UPDATE"}))
        # review 2026-12-16 (2nd): ALTER SESSION commits nothing - "committed" then a rollback lost the UPDATE
        self.assertIsNone(ora.ends_tx({"sql": "ALTER SESSION SET NLS_DATE_FORMAT = 'YYYY'", "kind": "ddl", "lead": "ALTER"}))
        self.assertFalse(W.Oracle.probes or W.MSSQL.probes)
        # pytds begins a transaction before every query: @@TRANCOUNT >= 1 always - SQL Server must not probe it
        self.assertIs(W.MSSQL.in_tx, W.Driver.in_tx)
        # review 2026-12-16 (2nd): a change after an end in the same batch - closed, then the next begin rolled it back
        self.w.drv.probes = False
        try:
            r = self.tx(("UPDATE t SET a = 1", "dml", "UPDATE"), ("COMMIT", "other", "COMMIT"), ("UPDATE t SET a = 2", "dml", "UPDATE"))
            self.assertTrue(r["result"]["tx_open"], r)
            self.assertEqual(r["result"]["affected"], 2)
            self.db.log.clear()
            self.assertTrue(self.w.handle({"op": "tx_commit"})["result"]["committed"])
            self.assertEqual(self.db.log, ["COMMIT"])
            r = self.tx(("COMMIT", "other", "COMMIT"), ("SELECT a FROM t", "select", "SELECT", True))
            self.assertFalse(r["result"]["tx_open"], "a read after the end opens nothing")
        finally:
            self.w.drv.probes = True

    def test_tx_word_ignores_comments_and_mariadb_blocks(self):
        self.assertEqual(W.tx_word({"lead": "ROLLBACK", "sql": "ROLLBACK -- back to the start"}), "ROLLBACK")
        self.assertEqual(W.tx_word({"lead": "ROLLBACK", "sql": "ROLLBACK /* to */ TO SAVEPOINT s"}), "")
        self.assertEqual(W.tx_word({"lead": "BEGIN", "sql": "BEGIN NOT ATOMIC SELECT 1; END"}), "")
        self.assertEqual(W.tx_word({"lead": "COMMIT", "sql": "COMMIT /* and chain */"}), "COMMIT")

    def test_postgres_search_path_follows_a_transaction_ended_mid_batch(self):
        """Review 2026-12-16 (2nd): search_path is transaction-local - after COMMIT the next statement wrote
        to the default schema while the console showed its own."""
        self.db.status = 0
        calls = []
        orig = self.w.drv.begin_write
        self.w.drv.engine = "postgres"
        self.w.drv.begin_write = lambda conn, schema: (calls.append(schema), orig(conn, schema))
        try:
            r = self.w.handle({"op": "tx_exec", "schema": "tenant_b", "statements": [
                {"sql": "UPDATE t SET a = 1", "kind": "dml", "lead": "UPDATE"},
                {"sql": "COMMIT", "kind": "other", "lead": "COMMIT"},
                {"sql": "UPDATE t SET a = 2", "kind": "dml", "lead": "UPDATE"}]})
            self.assertTrue(r["ok"], r)
            self.assertEqual(calls, ["tenant_b", "tenant_b"], "the schema is set again before the statement after COMMIT")
        finally:
            self.w.drv.engine = "mysql"
            del self.w.drv.begin_write
            self.w.handle({"op": "tx_rollback"})

    def test_postgres_reads_libpq_transaction_status(self):
        pg = W.Postgres({}, mod=object())
        conn = types.SimpleNamespace(info=types.SimpleNamespace(transaction_status=0))
        self.assertFalse(pg.in_tx(conn))   # IDLE: a typed COMMIT ended it
        for status in (2, 3):              # INTRANS, INERROR
            conn.info.transaction_status = status
            self.assertTrue(pg.in_tx(conn))
        self.assertIsNone(pg.in_tx(object()))

    def test_query_in_read_only_transaction(self):
        self.db.log.clear()
        r = self.w.handle({"op": "query", "sql": "SELECT a, b FROM t", "max_rows": 10})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.db.log[0], "START TRANSACTION READ ONLY")
        self.assertIn("ROLLBACK", self.db.log)
        self.assertEqual(self.db.log[-1], "SELECT @@session.transaction_read_only")
        self.assertTrue(r["result"]["read_only_held"])
        self.assertEqual(len(r["result"]["rows"]), 3)

    def test_truncation_and_cells(self):
        self.db.rows, self.db.cell = 50, 3000
        r = self.w.handle({"op": "query", "sql": "SELECT a, b FROM t", "max_rows": 10, "max_cell": 100})["result"]
        self.assertTrue(r["truncated"])
        self.assertEqual(len(r["rows"]), 10)
        self.assertEqual(len(r["rows"][0][1]), 100)
        self.assertIn([0, 1], r["cut_cells"])
        self.assertIn("KILL QUERY 7", self.db.log)   # the rest is killed, not drained

    def test_a_console_transaction_killed_while_idle_is_lost_never_silently_reopened(self):
        """Review 2026-10-07: KILL / wait_timeout between two ⌘↩ - the ping in conn() reconnected and a
        NEW transaction answered tx_open, so ⌘⇧↩ said committed while the first UPDATE was gone."""
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 1"}]})
        self.assertTrue(r["result"]["tx_open"], r)
        self.db.dead.append(self.w.conns["write"])
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 2"}]})
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["code"], "tx_lost")
        r = self.w.handle({"op": "tx_commit"})
        self.assertFalse(r["result"]["committed"], r)   # nothing to commit: never "committed"
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 3"}]})
        self.assertTrue(r["ok"] and r["result"]["tx_open"], r)   # and the next one starts afresh

    def test_a_mysql_connection_lost_mid_statement_ends_the_transaction(self):
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 1"}]})
        self.assertTrue(r["result"]["tx_open"], r)
        e = RuntimeError(2013, "Lost connection to MySQL server during query")
        self.assertTrue(self.w.drv.lost(e))
        self.assertTrue(self.w.drv.lost(RuntimeError(2006, "MySQL server has gone away")))
        self.assertFalse(self.w.drv.lost(RuntimeError(1146, "Table 'x' doesn't exist")))

    def test_a_cancel_and_a_timeout_say_which_one_without_tool_names(self):
        # B-N3-2: the person clicked Cancel and read "cancelled (timeout or db_cancel)"; the agent still learns
        # whether its own cancel or the time limit stopped the statement (code "cancelled" either way)
        killed = threading.Event()
        orig_exec, orig_kill = FakeCursor.execute, FakeDriver.kill

        def execute(cur, sql, params=None, prepare=None):
            if "SLOW" in sql:
                killed.wait(10)
                raise RuntimeError("Query execution was interrupted")
            return orig_exec(cur, sql, params, prepare)

        def kill(drv, ctrl, tid):
            killed.set()
            return orig_kill(drv, ctrl, tid)
        FakeCursor.execute, FakeDriver.kill = execute, kill
        self.addCleanup(setattr, FakeCursor, "execute", orig_exec)
        self.addCleanup(setattr, FakeDriver, "kill", orig_kill)
        for how in ("cancel", "timeout"):
            killed.clear()
            res = {}
            req = {"id": "slow", "op": "query", "sql": "SELECT SLOW", "timeout_s": 60 if how == "cancel" else 1}
            th = threading.Thread(target=lambda: res.update(self.w.handle(req)))
            th.start()
            if how == "cancel":
                for _ in range(100):
                    if "slow" in self.w.running:
                        break
                    time.sleep(0.02)
                self.w.handle({"id": "c", "op": "cancel"})
            th.join(15)
            self.assertEqual(res.get("code"), "cancelled", res)
            self.assertNotIn("db_cancel", res["error"])
            if how == "cancel":
                self.assertRegex(res["error"], r"^cancelled after \d+\.\d s$")
            else:
                self.assertRegex(res["error"], r"^cancelled at the time limit after \d+\.\d s$")

    def test_escape_detected(self):
        self.db.escaped = True
        r = self.w.handle({"op": "query", "sql": "SELECT 1"})["result"]
        self.assertFalse(r["read_only_held"])
        self.assertNotIn("read", self.w.conns)   # the connection is dropped

    def test_cancel_while_sql_is_preparing_prevents_its_execution(self):
        from unittest import mock
        for op in ("query", "execute", "tx_exec"):
            with self.subTest(op=op):
                entered, release = threading.Event(), threading.Event()
                original = self.w.conn
                def connect(*args, **kwargs):
                    entered.set()
                    release.wait(5)
                    return original(*args, **kwargs)
                result = {}
                req = {"id": "preparing", "op": op, "sql": "SELECT PREPARING",
                       "statements": [{"sql": "SELECT PREPARING"}]}
                with mock.patch.object(self.w, "conn", side_effect=connect):
                    thread = threading.Thread(target=lambda: result.update(self.w.handle(req)))
                    thread.start()
                    try:
                        self.assertTrue(entered.wait(2))
                        cancelled = self.w.handle({"op": "cancel", "ids": ["preparing"]})
                    finally:
                        release.set()
                        thread.join(5)
                self.assertEqual(cancelled["result"]["cancelled"], 1)
                self.assertEqual(result.get("code"), "cancelled", result)
                self.assertNotIn("SELECT PREPARING", self.db.log)
                self.assertNotIn("preparing", self.w.running)
                self.assertNotIn("preparing", self.w.cancelled)
                self.w.handle({"op": "tx_rollback"})

    def test_cancel_before_write_explain_never_runs_the_statement(self):
        from unittest import mock

        begin = self.w.drv.begin_write

        def preparing(*args, **kwargs):
            begin(*args, **kwargs)
            self.w.handle({"op": "cancel", "ids": ["plan"]})

        with mock.patch.object(self.w.drv, "begin_write", preparing):
            result = self.w.handle({"op": "explain", "id": "plan", "on_write": True, "sql": "UPDATE t SET a=1"})
        self.assertEqual(result.get("code"), "cancelled", result)
        self.assertNotIn("EXPLAIN UPDATE t SET a=1", self.db.log)
        self.assertIn("ROLLBACK", self.db.log)

    def test_late_control_connection_cannot_kill_the_next_request(self):
        from unittest import mock

        for op in ("query", "execute", "tx_exec"):
            with self.subTest(op=op):
                waiting, resume, stopped = threading.Event(), threading.Event(), threading.Event()
                connect, execute = self.w.drv.connect, self.w._exec
                old = {"id": "old", "op": op, "sql": "SELECT first", "statements": [{"sql": "SELECT first"}]}
                new = {**old, "id": "new", "sql": "SELECT second", "statements": [{"sql": "SELECT second"}]}

                def cancel():
                    try:
                        self.w.handle({"op": "cancel", "ids": ["old"]})
                    finally:
                        stopped.set()

                def delayed(mode):
                    if mode == "control":
                        waiting.set()
                        resume.wait(6)
                    return connect(mode)

                def run(cur, sql, params):
                    if sql == "SELECT first":
                        thread.start()
                        self.assertTrue(waiting.wait(3))
                    elif sql == "SELECT second":
                        resume.set()  # the control connection opens while the same DB session is busy again
                        self.assertTrue(stopped.wait(3))
                    return execute(cur, sql, params)

                thread = threading.Thread(target=cancel)
                self.db.log.clear()
                with mock.patch.object(self.w.drv, "connect", delayed), mock.patch.object(self.w, "_exec", run):
                    try:
                        first = self.w.handle(old)
                        self.assertEqual(first.get("code"), "cancelled", first)
                        second = self.w.handle(new)
                        self.assertTrue(second["ok"], second)
                        self.assertTrue(resume.is_set() and stopped.is_set())
                    finally:
                        resume.set()
                        if thread.ident is not None:
                            thread.join(5)
                        self.w.handle({"op": "tx_rollback"})
                self.assertNotIn("KILL QUERY 7", self.db.log)

    def test_cancel_during_final_rowcount_check_prevents_commit(self):
        cancellations = []

        class Expected(list):
            def __iter__(counts):
                cancellations.append(self.w.handle({"op": "cancel", "ids": ["save"]})["result"]["cancelled"])
                return super().__iter__()

        result = self.w.handle({"op": "execute", "id": "save", "statements": [{"sql": "UPDATE t SET a=1"}],
                                "expect": Expected([2])})
        self.assertEqual(cancellations, [1])
        self.assertEqual(result.get("code"), "cancelled", result)
        self.assertIn("ROLLBACK", self.db.log)
        self.assertNotIn("COMMIT", self.db.log)

    def test_cancel_does_not_claim_to_stop_an_already_submitted_commit(self):
        from unittest import mock

        cancellations = []
        commit = FakeConn.commit

        def committing(conn):
            cancellations.append(self.w.handle({"op": "cancel", "ids": ["save"]})["result"]["cancelled"])
            commit(conn)

        with mock.patch.object(FakeConn, "commit", committing):
            result = self.w.handle({"op": "execute", "id": "save", "statements": [{"sql": "UPDATE t SET a=1"}]})
        self.assertTrue(result["result"]["committed"], result)
        self.assertEqual(cancellations, [0])
        self.assertNotIn("KILL QUERY 7", self.db.log)

    def test_read_cursor_is_closed_after_sql_failure_or_cancelled_fetch(self):
        from unittest import mock

        for sql in ("SELECT FAIL", "SELECT stopped"):
            with self.subTest(sql=sql):
                cur = FakeCursor(self.db)
                fetch = cur.fetchmany

                def cancelled(n):
                    self.w.handle({"op": "cancel", "ids": ["read"]})
                    return fetch(n)

                cur.fetchmany = cancelled
                with mock.patch.object(cur, "close") as close, mock.patch.object(self.w.drv, "cursor", return_value=cur):
                    result = self.w.handle({"op": "query", "id": "read", "sql": sql})
                self.assertFalse(result["ok"], result)
                if sql == "SELECT stopped":
                    self.assertEqual(result["code"], "cancelled", result)
                close.assert_called_once_with()
                self.assertTrue(self.w.handle({"op": "query", "sql": "SELECT 1"})["ok"])

    def test_a_cancel_just_before_the_server_starts_the_statement_still_stops_it(self):
        """A Cancel whose kill reaches the server before the statement is running there (KILL QUERY / interrupt on an
        idle connection does nothing) used to be lost: the statement then ran to its time limit (CI flake of
        test_dbtools...test_console_cancel_does_not_cancel_another_sessions_gui_transaction)."""
        from unittest import mock
        for op in ("query", "execute", "tx_exec"):
            with self.subTest(op=op):
                entered, gate = threading.Event(), threading.Event()
                state = {"started": False, "interrupted": False}
                original = FakeCursor.execute

                def execute(cur, sql, *args, **kwargs):
                    if sql != "SELECT LOOP":
                        return original(cur, sql, *args, **kwargs)
                    entered.set()          # the worker is past its own cancelled check ...
                    gate.wait(5)           # ... the server has not started the statement yet
                    state["started"] = True
                    deadline = time.time() + 6
                    while time.time() < deadline:
                        if state["interrupted"]:
                            raise RuntimeError("Query execution was interrupted")
                        time.sleep(0.01)
                    return original(cur, "SELECT 1", *args, **kwargs)   # never stopped: ran to the end

                def kill(drv, ctrl, tid):
                    if state["started"]:   # a kill of an idle connection is lost
                        state["interrupted"] = True
                result = {}
                req = {"id": "loop", "op": op, "sql": "SELECT LOOP", "timeout_s": 60,
                       "statements": [{"sql": "SELECT LOOP"}]}
                with mock.patch.object(FakeCursor, "execute", execute), mock.patch.object(FakeDriver, "kill", kill):
                    thread = threading.Thread(target=lambda: result.update(self.w.handle(req)))
                    thread.start()
                    try:
                        self.assertTrue(entered.wait(2))
                        cancelled = self.w.handle({"op": "cancel", "ids": ["loop"]})
                        self.assertFalse(state["interrupted"], "the first kill reached an idle connection")
                    finally:
                        gate.set()
                    thread.join(4)
                self.assertFalse(thread.is_alive(), "the statement ran past its Cancel")
                self.assertEqual(cancelled["result"]["cancelled"], 1)
                self.assertEqual(result.get("code"), "cancelled", result)
                self.assertNotIn("loop", self.w.executing)
                self.w.handle({"op": "tx_rollback"})

    def test_cancelled_mysql_tx_sleep_returning_rows_does_not_run_the_next_statement(self):
        from unittest import mock
        entered, release = threading.Event(), threading.Event()
        original = FakeCursor.execute
        def execute(cur, sql, *args, **kwargs):
            if sql == "SELECT SLEEP":
                entered.set()
                release.wait(5)
            return original(cur, sql, *args, **kwargs)
        result = {}
        with mock.patch.object(FakeCursor, "execute", execute), mock.patch.object(FakeDriver, "kill", side_effect=lambda *args: release.set()):
            thread = threading.Thread(target=lambda: result.update(self.w.handle({"id": "sleep", "op": "tx_exec",
                "statements": [{"sql": "SELECT SLEEP"}, {"sql": "UPDATE t SET a = 2"}]})))
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.w.handle({"op": "cancel", "ids": ["sleep"]})
            finally:
                release.set()
                thread.join(5)
        self.assertEqual(result.get("code"), "cancelled", result)
        self.assertNotIn("UPDATE t SET a = 2", self.db.log)
        self.assertTrue(self.w.tx_open)
        self.assertTrue(self.w.handle({"op": "tx_rollback"})["ok"])

    def test_serve_registers_sql_before_starting_its_thread(self):
        from unittest import mock
        queued = []
        def thread(*args, **kwargs):
            queued.append(kwargs["target"])
            return mock.Mock()
        with mock.patch.object(W.threading, "Thread", side_effect=thread):
            self.w.serve(io.StringIO('\n'.join(json.dumps(row) for row in [
                {"id": "queued", "op": "query", "sql": "SELECT QUEUED"},
                {"id": "cancel", "op": "cancel", "ids": ["queued"]}, {"op": "close"}])))
        cancelled = json.loads(self.w.out.getvalue().splitlines()[-1])
        self.assertEqual(cancelled["result"]["cancelled"], 1)
        queued[0]()
        result = json.loads(self.w.out.getvalue().splitlines()[-1])
        self.assertEqual(result.get("code"), "cancelled", result)
        self.assertNotIn("SELECT QUEUED", self.db.log)
        self.assertFalse(self.w.running)

    def test_error_scrubbed(self):
        r = self.w.handle({"op": "query", "sql": "SELECT FAIL"})
        self.assertFalse(r["ok"])
        self.assertNotIn("secret-pw", r["error"])

    def test_an_error_without_text_still_says_what_happened(self):
        # pytds on a closed port: TimeoutError("") after login_timeout - the GUI showed "cannot connect: failed"
        for exc, want in ((TimeoutError(), "no answer from the server"), (RuntimeError(), "RuntimeError")):
            self.w.op_boom = lambda req, rid, e=exc: (_ for _ in ()).throw(e)
            r = self.w.handle({"op": "boom"})
            self.assertFalse(r["ok"])
            self.assertIn(want, r["error"])

    def test_execute_preview_rolls_back(self):
        self.db.log.clear()
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a=1"}], "preview": True})
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["result"]["results"][0]["rowcount"], 2)
        self.assertNotIn("COMMIT", self.db.log)
        self.assertIn("ROLLBACK", self.db.log)
        self.assertFalse(r["result"]["committed"])

    def test_postgres_preview_sets_both_timeouts_and_rolls_back(self):
        self.w.drv.engine = "postgres"  # exercise PostgreSQL's protocol over the deterministic driver
        self.db.log.clear()
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a=1"}],
                           "preview": True, "timeout_s": 1.5})
        self.assertTrue(r["ok"], r)
        self.assertIn("SET LOCAL statement_timeout = 1500", self.db.log)
        self.assertIn("SET LOCAL lock_timeout = 1500", self.db.log)
        self.assertIn("ROLLBACK", self.db.log)
        self.assertNotIn("COMMIT", self.db.log)
        self.assertFalse(r["result"]["committed"])

    def test_optional_count_failure_preserves_the_existing_preview_sample(self):
        for engine in ("mysql", "postgres"):
            self.w.drv.engine = engine
            result = self.w._sample_before(self.w.conn("write"), {"select": "SELECT a, b FROM t", "table": "FAIL"})
            self.assertIsNotNone(result)
            self.assertEqual(len(result["rows"]), 3)
            self.assertIsNone(result["table_total"])
        self.assertIn("ROLLBACK TO SAVEPOINT piper_sample_count", self.db.log)

    def test_execute_commit_and_drift(self):
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a=1"}], "expect": [2]})
        self.assertTrue(r["result"]["committed"])
        self.db.log.clear()
        self.db.affected = 9
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a=1"}], "expect": [2]})
        self.assertEqual(r["code"], "drift")
        self.assertNotIn("COMMIT", self.db.log)

    def test_failed_statement_rolls_back_all(self):
        self.db.log.clear()
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a=1"}, {"sql": "UPDATE FAIL"}]})
        self.assertFalse(r["ok"])
        self.assertIn("statement 2", r["error"])
        self.assertNotIn("COMMIT", self.db.log)
        self.assertNotIn("secret-pw", r["error"])

    def test_commit_interrupted_is_unknown(self):
        self.db.commit_fails = True
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a=1"}]})
        self.assertEqual(r["code"], "outcome_unknown")

    def test_serve_protocol(self):
        out = io.StringIO()
        w = W.Worker(drivers={"mysql": FakeDriver}, out=out)
        inp = io.StringIO("\n".join(json.dumps(x) for x in [
            {"id": "1", "op": "ping"}, {"id": "2", "op": "open", "spec": {"engine": "nope"}}]) + "\n")
        w.serve(inp)
        time.sleep(0.2)
        lines = [json.loads(x) for x in out.getvalue().splitlines()]
        self.assertEqual({x["id"] for x in lines}, {"1", "2"})
        self.assertEqual([x for x in lines if x["id"] == "2"][0]["code"], "engine")


class MariaDb10(unittest.TestCase):
    """MariaDB 10.x (a test cluster ran 10.6.12) has no transaction_read_only - the read connection used to
    die at connect with 1193 Unknown system variable."""

    def _mod(self, known):
        seen = {}

        class Err(Exception):
            pass

        class Cur:
            def execute(self, sql, params=None):
                seen.setdefault("sql", []).append(sql)
                var = sql.rsplit(".", 1)[-1]
                if sql.startswith("SELECT @@session.") and var not in known:
                    raise Err(1193, "Unknown system variable '%s'" % var)
                if sql.startswith("SELECT @@server_uuid") and "server_uuid" not in known:
                    raise Err(1193, "Unknown system variable 'server_uuid'")
                self.v = (("uuid-8", "db-host", "8.4.0", "e2e") if sql.startswith("SELECT @@server_uuid") else
                          (1, "mysql-0", "10.6.12-MariaDB", "e2e") if sql.startswith("SELECT @@server_id") else (1,))

            def fetchone(self):
                return self.v

            def close(self):
                pass

        class Conn:
            client_flag = 0

            def cursor(self, *a):
                return Cur()

        class Mod:
            class constants:
                class CLIENT:
                    FOUND_ROWS, MULTI_STATEMENTS = 2, 65536

            @staticmethod
            def connect(**kw):
                init = kw.get("init_command", "")
                for name in ("transaction_read_only", "tx_read_only"):
                    if name in init and name not in known:
                        raise Err(1193, "Unknown system variable '%s'" % name)
                seen["init"] = init
                return Conn()
        return Mod, seen

    def test_pin_identity_without_server_uuid(self):
        """MariaDB has no @@server_uuid (1193 at every test / prod connect): the pin is server_id at the pod's hostname."""
        for known, want in ((("tx_read_only",), "mariadb:1@mysql-0"), (("transaction_read_only", "server_uuid"), "uuid-8")):
            mod, _ = self._mod(known)
            d = W.MySQL({"engine": "mysql", "host": "127.0.0.1", "port": 3306, "user": "u", "password": "p"}, mod)
            self.assertEqual(d.identity(d.connect("read"))["server_id"], want)

    def test_read_connection_is_read_only_on_mariadb_10_and_mysql_8(self):
        for known in (("tx_read_only",), ("transaction_read_only",)):   # MariaDB 10.x, MySQL 8 (tx_read_only removed)
            mod, seen = self._mod(known)
            d = W.MySQL({"engine": "mysql", "host": "127.0.0.1", "port": 3306, "user": "u", "password": "p"}, mod)
            conn = d.connect("read")
            self.assertEqual(seen["init"], "SET SESSION TRANSACTION READ ONLY")
            self.assertTrue(d.ro_ok(conn), known)
            self.assertTrue(d.ro_ok(conn), known)   # the variable's name is remembered: no second failed probe
            self.assertEqual(sum(1 for q in seen["sql"] if q.endswith(known[0])), 2, seen["sql"])
            self.assertLessEqual(len(seen["sql"]), 3, seen["sql"])


class OracleMssqlDrivers(unittest.TestCase):
    """The Oracle / SQL Server drivers' own discipline without a server (no image here)."""

    def test_pyformat_to_numeric(self):
        self.assertEqual(W._pyformat_to_numeric("UPDATE t SET a = %s, b = '%s' WHERE id = %s"),
                         "UPDATE t SET a = :1, b = '%s' WHERE id = :2")

    def _oracle(self):
        log = []

        class Cur:
            description, rowcount, arraysize = None, 1, 0

            def execute(self, sql, params=None):
                log.append((sql, params))

            def fetchone(self):
                return ("FREE", "host", "FREEPDB1", "APP")

            def close(self):
                pass

        class Conn:
            version, autocommit, module = "23.0", True, ""

            def cursor(self):
                return Cur()

            def rollback(self):
                log.append(("ROLLBACK", None))

            def commit(self):
                log.append(("COMMIT", None))

            def cancel(self):
                log.append(("CANCEL", None))

            def close(self):
                pass

        class Mod:
            class defaults:
                fetch_lobs = True

            @staticmethod
            def makedsn(host, port, service_name):
                return "%s:%s/%s" % (host, port, service_name)

            @staticmethod
            def connect(**kw):
                return Conn()

        class Ora(W.Oracle):
            def __init__(self, spec, mod=None):
                W.Oracle.__init__(self, spec, Mod)
        w = W.Worker(drivers={"oracle": Ora}, out=io.StringIO())
        self.assertTrue(w.handle({"op": "open", "spec": {"engine": "oracle"}})["ok"])
        self.assertFalse(Mod.defaults.fetch_lobs)
        return w, log

    def test_oracle_read_transaction_and_semicolon(self):
        w, log = self._oracle()
        log.clear()
        r = w.handle({"op": "query", "sql": "SELECT 1 FROM dual;", "schema": "APP"})
        self.assertTrue(r["ok"], r)
        sqls = [x[0] for x in log]
        self.assertLess(sqls.index('ALTER SESSION SET CURRENT_SCHEMA = "APP"'), sqls.index("SET TRANSACTION READ ONLY"))
        self.assertIn(("SELECT 1 FROM dual", []), log)            # the trailing ; stripped
        self.assertEqual(sqls[-1], "ROLLBACK")
        log.clear()
        w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a = %s WHERE id = %s", "params": [1, 2]},
                                                  {"sql": "BEGIN p(1); END;"}]})
        self.assertIn(("UPDATE t SET a = :1 WHERE id = :2", [1, 2]), log)
        self.assertIn(("BEGIN p(1); END;", []), log)              # PL/SQL keeps its ;
        self.assertIn(("COMMIT", None), log)

    def test_oracle_a_lower_case_schema_is_the_upper_case_user(self):
        # live Oracle 23: `UPDATE shop.customer` / schema "shop" from an agent named nobody - owners are upper case
        w, log = self._oracle()
        log.clear()
        self.assertTrue(w.handle({"op": "query", "sql": "SELECT 1 FROM dual", "schema": "shop"})["ok"])
        self.assertIn(('ALTER SESSION SET CURRENT_SCHEMA = "SHOP"', None), log)
        log.clear()
        w.handle({"op": "meta", "what": "objects", "schema": "shop"})
        self.assertIn(["SHOP"], [x[1] for x in log])
        self.assertEqual(W.Oracle.owner("MixedCase"), "MixedCase")   # a quoted name stays as written


class ErrorText(unittest.TestCase):
    def test_a_driver_error_with_a_none_detail_says_only_its_message(self):
        # live SQL Server (pytds): "Not saved: statement 1 failed: ('The DELETE statement conflicted ...', None)"
        w = W.Worker(out=io.StringIO())
        e = RuntimeError("The DELETE statement conflicted with the REFERENCE constraint", None)
        self.assertEqual(w.scrub(e), "The DELETE statement conflicted with the REFERENCE constraint")
        self.assertEqual(w.scrub(RuntimeError("a", "b")), "('a', 'b')")   # a real second part stays


class LostConnection(unittest.TestCase):
    """Live Oracle / SQL Server: a session the server killed (DBA, idle limit, restart) failed every later
    call (DPY-1001 / Invalid TDS marker) - oracledb thin and pytds have no socket to look at beforehand."""

    def _worker(self, err):
        state = {"connects": 0, "dead": set(), "log": []}

        class Cur:
            description, rowcount = None, 1

            def __init__(self, conn):
                self.conn = conn

            def execute(self, sql, params=None):
                if self.conn.n in state["dead"]:
                    raise RuntimeError(err)
                state["log"].append((self.conn.n, sql))
                if sql.startswith("SELECT"):
                    self.description = [("a", 1)]

            def fetchone(self):
                return ("x", "h", "c", "s")

            def fetchmany(self, n):
                return [(1,)]

            def fetchall(self):
                return [("t", "table")]

            def close(self):
                pass

        class Conn:
            version, autocommit, module = "23", False, ""

            def __init__(self):
                state["connects"] += 1
                self.n = state["connects"]

            def cursor(self):
                return Cur(self)

            def rollback(self):
                if self.n in state["dead"]:
                    raise RuntimeError(err)

            def commit(self):
                pass

            def cancel(self):
                pass

            def close(self):
                pass

        class Mod:
            class defaults:
                fetch_lobs = True

            @staticmethod
            def makedsn(host, port, service_name):
                return ""

            @staticmethod
            def connect(**kw):
                return Conn()

        class Ora(W.Oracle):
            def __init__(self, spec, mod=None):
                W.Oracle.__init__(self, spec, Mod)
        w = W.Worker(drivers={"oracle": Ora}, out=io.StringIO())
        self.assertTrue(w.handle({"op": "open", "spec": {"engine": "oracle", "user": "app"}})["ok"])
        return w, state

    def test_a_read_after_the_server_killed_the_session_runs_on_a_new_connection(self):
        w, st = self._worker("DPY-4011: the database or network closed the connection")
        for op in ({"op": "query", "sql": "SELECT 1 FROM dual"}, {"op": "meta", "what": "objects"}):
            st["dead"].add(st["connects"])            # the server kills the open read session
            before = st["connects"]
            r = w.handle(op)
            self.assertTrue(r["ok"], (op, r))
            self.assertEqual(st["connects"], before + 1)
            r = w.handle(op)
            self.assertTrue(r["ok"], r)                # and keeps working (no DPY-1001 forever)
            self.assertEqual(st["connects"], before + 1)

    def test_a_lost_read_never_drops_the_fresh_connection_another_request_made(self):
        """Review 2026-10-07: reads run in parallel - B, failing on the dead connection after A had already
        reconnected, dropped A's new one under it and A's single retry failed too."""
        w, st = self._worker("DPY-4011: the database or network closed the connection")
        self.assertTrue(w.handle({"op": "query", "sql": "SELECT 1 FROM dual"})["ok"])
        dead = w.conns["read"]                     # this thread's last connection
        fresh = w.drv.connect("read")
        w.conns["read"] = fresh                    # another request reconnected meanwhile
        self.assertTrue(w._lost(RuntimeError("DPY-4011: closed"), "read"))
        self.assertIs(w.conns.get("read"), fresh)  # kept
        w.conns["read"] = dead
        self.assertTrue(w._lost(RuntimeError("DPY-4011: closed"), "read"))
        self.assertNotIn("read", w.conns)          # its own dead one is dropped

    def test_any_other_error_is_not_retried(self):
        w, st = self._worker("ORA-00942: table or view does not exist")
        st["dead"].add(st["connects"])
        r = w.handle({"op": "query", "sql": "SELECT 1 FROM nope"})
        self.assertFalse(r["ok"])
        self.assertIn("ORA-00942", r["error"])
        self.assertEqual(st["connects"], 1)

    def test_a_write_on_a_killed_session_starts_on_a_new_connection(self):
        w, st = self._worker("ORA-00028: your session has been killed")
        self.assertTrue(w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a = 1 WHERE id = 1"}]})["ok"])
        st["dead"].add(st["connects"])
        r = w.handle({"op": "execute", "statements": [{"sql": "UPDATE t SET a = 2 WHERE id = 1"}]})
        self.assertTrue(r["ok"], r)                    # dead before anything ran: a new connection, the write runs once
        self.assertEqual([x for x in st["log"] if x[1].startswith("UPDATE")][-1], (st["connects"], "UPDATE t SET a = 2 WHERE id = 1"))

    def test_an_open_console_transaction_lost_says_so_then_the_next_one_works(self):
        w, st = self._worker("DPY-4011: the database or network closed the connection")
        r = w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 1 WHERE id = 1"}]})
        self.assertTrue(r["result"]["tx_open"], r)
        st["dead"].add(st["connects"])
        r = w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 2 WHERE id = 1"}]})
        self.assertFalse(r["ok"])
        self.assertEqual(r["code"], "tx_lost", r)       # never papered over: the first change is gone
        self.assertFalse(w.tx_open)
        r = w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE t SET a = 3 WHERE id = 1"}]})
        self.assertTrue(r["ok"], r)


E2E = os.environ.get("PIPER_DB_E2E_MYSQL", "")


@unittest.skipUnless(E2E, "PIPER_DB_E2E_MYSQL=host:port:user:password:db not set")
class LiveMySQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host, port, user, pw, db = E2E.split(":")
        cls.spec = {"engine": "mysql", "host": host, "port": int(port), "user": user, "password": pw, "database": db}
        import pymysql
        c = pymysql.connect(host=host, port=int(port), user=user, password=pw, database=db, autocommit=True)
        cls.addClassCleanup(c.close)
        k = c.cursor()
        for s in ("DROP TABLE IF EXISTS w_inno", "DROP TABLE IF EXISTS w_mem", "DROP TABLE IF EXISTS w_big",
                  "CREATE TABLE w_inno (id INT PRIMARY KEY, x INT) ENGINE=InnoDB", "INSERT INTO w_inno VALUES (1,0),(2,0)",
                  "CREATE TABLE w_mem (x INT) ENGINE=MEMORY",
                  "CREATE TABLE w_big (id INT AUTO_INCREMENT PRIMARY KEY, pad CHAR(200))"):
            k.execute(s)
        k.execute("INSERT INTO w_big (pad) VALUES " + ",".join(["('x')"] * 1000))
        for _ in range(7):
            k.execute("INSERT INTO w_big (pad) SELECT pad FROM w_big")
        cls.raw = c

    def setUp(self):
        self.w = W.Worker(out=io.StringIO())
        r = self.w.handle({"op": "open", "spec": self.spec})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["result"]["read_only"])

    def tearDown(self):
        for m in list(self.w.conns):
            self.w.drop(m)

    def x(self, sql):
        k = self.raw.cursor()
        k.execute(sql)
        return k.fetchall()

    def tx(self, *stmts, **kw):
        return self.w.handle({"op": "tx_exec", "statements": [dict(zip(("sql", "kind", "lead", "plain"), x)) for x in stmts], **kw})

    def test_console_follows_mysqls_implicit_end_of_a_transaction(self):
        """2026-12-16 prod: after ALTER TABLE ... ADD INDEX the console kept asking for Commit / Rollback.
        MySQL's SERVER_STATUS_IN_TRANS, asked with DO 0, tells a DDL's / typed COMMIT's / ROLLBACK's end."""
        self.x("DROP TABLE IF EXISTS w_ddl")
        self.x("CREATE TABLE w_ddl (id INT PRIMARY KEY, a INT) ENGINE=InnoDB")
        self.x("INSERT INTO w_ddl VALUES (1, 0)")
        self.assertFalse(self.tx(("SET SESSION lock_wait_timeout = 7", "other", "SET", True))["result"]["tx_open"],
                         "a session setting leaves nothing to commit")
        self.assertTrue(self.tx(("UPDATE w_ddl SET a = 1 WHERE id = 1", "dml", "UPDATE"))["result"]["tx_open"])
        ddl = self.tx(("ALTER TABLE w_ddl ADD INDEX ix_a (a)", "ddl", "ALTER"))
        self.assertTrue(ddl["ok"], ddl)
        self.assertEqual((ddl["result"]["tx_open"], ddl["result"].get("ended")), (False, "committed"))
        self.assertEqual(self.x("SELECT a FROM w_ddl"), ((1,),), "the UPDATE before the DDL is committed")
        # the session outlives the transaction; a plain read begins and ends its own
        read = self.tx(("SELECT @@session.lock_wait_timeout, connection_id()", "select", "SELECT", True))
        self.assertEqual((read["result"]["tx_open"], read["result"].get("ended")), (False, "read_only"))
        self.assertEqual(read["result"]["results"][0]["rows"][0][0], 7)
        # a DDL then a change in one batch: the change stays open
        both = self.tx(("ALTER TABLE w_ddl ADD INDEX ix_b (a, id)", "ddl", "ALTER"), ("UPDATE w_ddl SET a = 2 WHERE id = 1", "dml", "UPDATE"))
        self.assertTrue(both["result"]["tx_open"], both)
        self.assertNotIn("tx_ended", both["result"]["results"][1])
        self.assertEqual(self.x("SELECT a FROM w_ddl"), ((1,),))
        self.assertTrue(self.w.handle({"op": "tx_rollback"})["ok"])
        self.assertEqual(self.x("SELECT a FROM w_ddl"), ((1,),))
        # a failing DDL still commits what ran before it
        self.tx(("UPDATE w_ddl SET a = 3 WHERE id = 1", "dml", "UPDATE"))
        failed = self.tx(("ALTER TABLE w_ddl ADD INDEX ix_a (a)", "ddl", "ALTER"))
        self.assertFalse(failed["ok"])
        self.assertIn("MySQL commits implicitly", failed["error"])
        self.assertFalse(self.w.tx_open)
        self.assertEqual(self.x("SELECT a FROM w_ddl"), ((3,),))
        # typed COMMIT / ROLLBACK
        self.tx(("UPDATE w_ddl SET a = 4 WHERE id = 1", "dml", "UPDATE"))
        self.assertEqual(self.tx(("ROLLBACK", "other", "ROLLBACK"))["result"].get("ended"), "rolled_back")
        self.assertEqual(self.x("SELECT a FROM w_ddl"), ((3,),))
        self.tx(("UPDATE w_ddl SET a = 5 WHERE id = 1", "dml", "UPDATE"))
        self.assertEqual(self.tx(("COMMIT", "other", "COMMIT"))["result"].get("ended"), "committed")
        self.assertEqual(self.x("SELECT a FROM w_ddl"), ((5,),))
        # BEGIN inside an open transaction commits it (IN_TRANS stays 1)
        self.tx(("UPDATE w_ddl SET a = 6 WHERE id = 1", "dml", "UPDATE"))
        begin = self.tx(("BEGIN", "other", "BEGIN"))
        self.assertEqual(begin["result"]["results"][0].get("tx_ended"), "committed", begin)
        self.assertEqual(self.x("SELECT a FROM w_ddl"), ((6,),))
        self.w.handle({"op": "tx_rollback"})
        # ALTER; SELECT FROM: the read begins a new transaction after the implicit commit - ended as well
        mixed = self.tx(("ALTER TABLE w_ddl ADD INDEX ix_c (id, a)", "ddl", "ALTER"), ("SELECT a FROM w_ddl", "select", "SELECT", True))
        self.assertEqual((mixed["result"]["tx_open"], mixed["result"].get("ended")), (False, "committed"), mixed)
        # a failing plain read ends the transaction it began
        self.assertFalse(self.tx(("SELECT nope FROM w_ddl", "select", "SELECT", True))["ok"])
        self.assertFalse(self.w.tx_open)
        # LOCK TABLES: the transaction ends, the lock stays until Rollback releases it
        lock = self.tx(("LOCK TABLES w_ddl WRITE", "other", "LOCK"))
        self.assertEqual((lock["result"]["tx_open"], lock["result"]["locks"]), (True, ["tables"]), lock)
        self.assertFalse(self.w.handle({"op": "tx_rollback"})["result"]["tx_open"])
        self.x("SET SESSION lock_wait_timeout = 2")
        self.assertEqual(self.x("SELECT COUNT(*) FROM w_ddl"), ((1,),), "the other connection is not blocked any more")
        self.x("DROP TABLE w_ddl")

    def test_console_ddl_timing_out_on_a_metadata_lock_reports_the_commit(self):
        """Review 2026-12-16: an ALTER that waits for another session's metadata lock fails with 1205 -
        after MySQL committed the open transaction; "rolled back" would invite running it twice."""
        import pymysql
        self.x("DROP TABLE IF EXISTS w_mdl")
        self.x("CREATE TABLE w_mdl (id INT PRIMARY KEY, a INT) ENGINE=InnoDB")
        self.x("INSERT INTO w_mdl VALUES (1, 0)")
        s = self.spec
        other = pymysql.connect(host=s["host"], port=s["port"], user=s["user"], password=s["password"], database=s["database"])
        try:
            k = other.cursor()
            k.execute("BEGIN")
            k.execute("SELECT * FROM w_mdl")   # holds the table's metadata lock until it ends
            self.tx(("SET SESSION lock_wait_timeout = 1", "other", "SET", True))
            self.assertTrue(self.tx(("UPDATE w_inno SET x = 5 WHERE id = 1", "dml", "UPDATE"))["result"]["tx_open"])
            r = self.tx(("ALTER TABLE w_mdl ADD COLUMN b INT", "ddl", "ALTER"))
            self.assertFalse(r["ok"])
            self.assertIn("Lock wait timeout", r["error"])
            self.assertIn("committed", r["error"])
            self.assertNotIn("rolled back", r["error"])
            self.assertFalse(self.w.handle({"op": "tx_state"})["result"]["tx_open"])
            self.assertEqual(self.x("SELECT x FROM w_inno WHERE id = 1"), ((5,),), "the UPDATE before it is committed")
        finally:
            other.rollback()
            other.close()
            self.x("UPDATE w_inno SET x = 0 WHERE id = 1")
            self.x("DROP TABLE w_mdl")

    def test_a_console_transaction_killed_between_statements_is_lost_never_reopened(self):
        """Review 2026-10-07: KILL between two ⌘↩ - the ping reconnected, a new transaction answered
        tx_open and ⌘⇧↩ said committed, the first UPDATE silently gone."""
        self.x("UPDATE w_inno SET x = 0 WHERE id = 1")
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE w_inno SET x = 1 WHERE id = 1"}]})
        self.assertTrue(r["result"]["tx_open"], r)
        self.x("KILL %d" % self.w.conns["write"].thread_id())
        time.sleep(0.3)
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE w_inno SET x = x + 10 WHERE id = 1"}]})
        self.assertEqual(r.get("code"), "tx_lost", r)
        self.assertFalse(self.w.handle({"op": "tx_commit"})["result"]["committed"])
        self.assertEqual(self.x("SELECT x FROM w_inno WHERE id = 1")[0][0], 0)

    def test_bit_is_a_number(self):
        # a boolean column is BIT(1): the grid showed 0x00 / 0x01
        self.x("DROP TABLE IF EXISTS w_bit")
        self.x("CREATE TABLE w_bit (id INT PRIMARY KEY, f BIT(1), m BIT(10))")
        self.x("INSERT INTO w_bit VALUES (1, b'0', b'0000000101'), (2, b'1', NULL)")
        try:
            r = self.w.handle({"op": "query", "sql": "SELECT f, m FROM w_bit ORDER BY id"})
            self.assertTrue(r["ok"], r)
            self.assertEqual(r["result"]["rows"], [[0, 5], [1, None]])
        finally:
            self.x("DROP TABLE w_bit")

    def test_write_through_read_fails(self):
        for sql in ("UPDATE w_inno SET x=5", "CREATE TABLE w_never (a INT)", "INSERT INTO w_mem VALUES (1)"):
            r = self.w.handle({"op": "query", "sql": sql})
            self.assertFalse(r["ok"], sql)
            self.assertEqual(r["code"], "1792", r)
        self.assertEqual(self.x("SELECT SUM(x) FROM w_inno")[0][0], 0)
        self.assertEqual(self.x("SELECT COUNT(*) FROM w_mem")[0][0], 0)

    def test_preview_then_commit(self):
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE w_inno SET x=x+1"}], "preview": True})
        self.assertEqual(r["result"]["results"][0]["rowcount"], 2)
        self.assertEqual(self.x("SELECT SUM(x) FROM w_inno")[0][0], 0)
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE w_inno SET x=x+1"}], "expect": [2]})
        self.assertTrue(r["result"]["committed"], r)
        self.assertEqual(self.x("SELECT SUM(x) FROM w_inno")[0][0], 2)
        self.x("UPDATE w_inno SET x=0")

    def test_kill_long_query(self):
        t0 = time.time()
        res = {}
        th = threading.Thread(target=lambda: res.update(self.w.handle(
            {"id": "slow", "op": "query", "sql": "SELECT SLEEP(30), (SELECT COUNT(*) FROM w_big)", "timeout_s": 60})))
        th.start()
        time.sleep(1)
        self.w.handle({"id": "c", "op": "cancel"})
        th.join(15)
        self.assertLess(time.time() - t0, 10)
        self.assertEqual(res.get("code"), "cancelled", res)

    def test_timeout(self):
        t0 = time.time()
        for sql in ("SELECT BENCHMARK(2000000000, MD5('x'))", "SELECT SLEEP(20)"):
            t0 = time.time()
            r = self.w.handle({"op": "query", "sql": sql, "timeout_s": 2})
            self.assertLess(time.time() - t0, 10)
            self.assertFalse(r["ok"], sql)
            self.assertEqual(r["code"], "cancelled", r)

    def test_big_result_cut(self):
        t0 = time.time()
        r = self.w.handle({"op": "query", "sql": "SELECT a.id, b.pad FROM w_big a, w_big b", "max_rows": 100})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["result"]["truncated"])
        self.assertEqual(len(r["result"]["rows"]), 100)
        self.assertLess(time.time() - t0, 10)
        r = self.w.handle({"op": "query", "sql": "SELECT COUNT(*) FROM w_inno"})   # the connection still works
        self.assertTrue(r["ok"], r)

    def test_meta(self):
        r = self.w.handle({"op": "meta", "what": "engines"})["result"]["rows"]
        eng = {t: e for _, t, e in r}
        self.assertEqual(eng["w_inno"], "InnoDB")
        self.assertEqual(eng["w_mem"], "MEMORY")
        cols = self.w.handle({"op": "meta", "what": "columns", "name": "w_inno"})["result"]["rows"]
        self.assertEqual(cols[0][0], "id")
        self.assertEqual(cols[0][3], "PRI")
        ddl = self.w.handle({"op": "meta", "what": "ddl", "name": "w_inno"})["result"]["rows"][0][0]
        self.assertIn("CREATE TABLE", ddl)

    def test_schema_does_not_stick(self):
        """Review finding: a USE of one request must not leak into the next one without a schema."""
        self.raw.cursor().execute("CREATE DATABASE IF NOT EXISTS e2e_other")
        r = self.w.handle({"op": "query", "sql": "SELECT DATABASE()", "schema": "e2e_other"})
        self.assertEqual(r["result"]["rows"], [["e2e_other"]])
        r = self.w.handle({"op": "query", "sql": "SELECT DATABASE()"})
        self.assertEqual(r["result"]["rows"], [["e2e"]])

    def test_cancel_only_named_requests(self):
        res = {}
        th = threading.Thread(target=lambda: res.update(self.w.handle(
            {"id": "mine", "op": "query", "sql": "SELECT SLEEP(3)", "timeout_s": 60})))
        th.start()
        time.sleep(0.5)
        self.assertEqual(self.w.handle({"id": "c1", "op": "cancel", "ids": ["someone-else"]})["result"]["cancelled"], 0)
        th.join(10)
        self.assertTrue(res.get("ok"), res)   # not cancelled

    def test_no_multi_statements(self):
        r = self.w.handle({"op": "query", "sql": "SELECT 1; SELECT 2"})
        self.assertFalse(r["ok"])


PG = os.environ.get("PIPER_DB_E2E_PG", "")


@unittest.skipUnless(PG, "PIPER_DB_E2E_PG=host:port:user:password:db not set")
class LivePostgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host, port, user, pw, db = PG.split(":")
        cls.spec = {"engine": "postgres", "host": host, "port": int(port), "user": user, "password": pw, "database": db}
        import psycopg
        cls.raw = psycopg.connect(host=host, port=int(port), user=user, password=pw, dbname=db, autocommit=True)
        cls.addClassCleanup(cls.raw.close)
        for s in ("DROP TABLE IF EXISTS p_item", "CREATE TABLE p_item (id INT PRIMARY KEY, x INT, email TEXT)",
                  "INSERT INTO p_item VALUES (1, 0, 'a@x'), (2, 0, 'b@x')"):
            cls.raw.execute(s)

    def setUp(self):
        self.w = W.Worker(out=io.StringIO())
        r = self.w.handle({"op": "open", "spec": self.spec})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["result"]["read_only"])
        self.assertTrue(r["result"]["server_id"])

    def tearDown(self):
        for m in list(self.w.conns):
            self.w.drop(m)

    def test_read_and_refused_writes(self):
        r = self.w.handle({"op": "query", "sql": "SELECT id, x FROM p_item ORDER BY id"})
        self.assertEqual(r["result"]["rows"], [[1, 0], [2, 0]], r)
        for sql in ("UPDATE p_item SET x = 5", "CREATE TABLE p_never (a int)"):
            r = self.w.handle({"op": "query", "sql": sql, "unbuffered": False})
            self.assertFalse(r["ok"], sql)
            self.assertIn("read-only", r["error"])
        # simple-query protocol would run two statements; prepare=True refuses (13.1 #6)
        r = self.w.handle({"op": "query", "sql": "SELECT 1; SET default_transaction_read_only = off", "unbuffered": False})
        self.assertFalse(r["ok"])
        self.assertEqual(self.raw.execute("SELECT SUM(x) FROM p_item").fetchone()[0], 0)

    def test_result_columns_name_their_source_table(self):
        # anonymization rules are per table.column: an alias keeps its source, an expression has none
        r = self.w.handle({"op": "query", "sql": "SELECT i.email AS e, i.email || 'x' AS c, d.id FROM p_item i "
                                                 "JOIN (SELECT id FROM p_item) d ON d.id = i.id ORDER BY d.id"})
        e, c, d = r["result"]["columns"]
        self.assertEqual((e["org"], e["org_table"]), ("email", "p_item"))
        self.assertEqual(c["org"], "")
        self.assertNotIn("org_table", c)
        self.assertEqual((d["org"], d["org_table"]), ("id", "p_item"))

    def test_a_connection_the_server_dropped_is_replaced_before_the_next_read(self):
        # MySQL pings before each use; PostgreSQL must not fail the first read after a restart / idle kill
        for op in ({"op": "query", "sql": "SELECT 1"}, {"op": "meta", "what": "schemas"}):
            self.assertTrue(self.w.handle(op)["ok"])
            pid = self.w.conns["read"].info.backend_pid
            self.raw.execute("SELECT pg_terminate_backend(%s)", (pid,))
            time.sleep(0.3)
            r = self.w.handle(op)
            self.assertTrue(r["ok"], (op, r))
            self.assertNotEqual(self.w.conns["read"].info.backend_pid, pid)

    def test_a_console_transaction_whose_backend_was_terminated_is_lost(self):
        self.raw.execute("UPDATE p_item SET x = 0 WHERE id = 1")
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE p_item SET x = 1 WHERE id = 1"}]})
        self.assertTrue(r["result"]["tx_open"], r)
        self.raw.execute("SELECT pg_terminate_backend(%s)", (self.w.conns["write"].info.backend_pid,))
        time.sleep(0.3)
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE p_item SET x = x + 10 WHERE id = 1"}]})
        self.assertEqual(r.get("code"), "tx_lost", r)
        self.assertFalse(self.w.handle({"op": "tx_commit"})["result"]["committed"])
        self.assertEqual(self.raw.execute("SELECT x FROM p_item WHERE id = 1").fetchone()[0], 0)

    def test_show_and_explain(self):
        for sql in ("SHOW search_path", "EXPLAIN SELECT * FROM p_item"):
            r = self.w.handle({"op": "query", "sql": sql})
            self.assertTrue(r["ok"], (sql, r))
        r = self.w.handle({"op": "explain", "sql": "UPDATE p_item SET x = 1"})
        self.assertTrue(r["ok"], r)   # PostgreSQL allows EXPLAIN of DML in a read-only transaction

    def test_params_and_big_result(self):
        r = self.w.handle({"op": "query", "sql": "SELECT id FROM p_item WHERE id = %s", "params": [2]})
        self.assertEqual(r["result"]["rows"], [[2]], r)
        r = self.w.handle({"op": "query", "sql": "SELECT g FROM generate_series(1, 200000) g", "max_rows": 10})
        self.assertTrue(r["result"]["truncated"], r)

    def test_preview_commit_and_timeout(self):
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE p_item SET x = x + 1"}], "preview": True})
        self.assertEqual(r["result"]["results"][0]["rowcount"], 2, r)
        self.assertEqual(self.raw.execute("SELECT SUM(x) FROM p_item").fetchone()[0], 0)
        r = self.w.handle({"op": "execute", "statements": [{"sql": "CREATE TABLE p_ddl (a int)"}], "preview": True})
        self.assertTrue(r["ok"], r)   # transactional DDL: previewable, rolled back
        self.assertIsNone(self.raw.execute("SELECT to_regclass('p_ddl')").fetchone()[0])
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE p_item SET x = x + 1"}], "expect": [2]})
        self.assertTrue(r["result"]["committed"], r)
        self.assertEqual(self.raw.execute("SELECT SUM(x) FROM p_item").fetchone()[0], 2)
        self.raw.execute("UPDATE p_item SET x = 0")
        t0 = time.time()
        r = self.w.handle({"op": "query", "sql": "SELECT pg_sleep(20)", "timeout_s": 2})
        self.assertLess(time.time() - t0, 10)
        self.assertEqual(r.get("code"), "cancelled", r)

    def test_failed_sample_keeps_the_held_transaction(self):
        """Review finding: a sample SELECT that fails (an alias) must not abort PostgreSQL's open transaction."""
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE p_item SET x = 7 WHERE id = 1"}]})
        self.assertTrue(r["ok"], r)
        bad = {"select": "SELECT * FROM p_item WHERE o.id = 2\nLIMIT 20", "table": '"p_item"', "pk": ['"id"'], "pk_names": ["id"], "update": True}
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "UPDATE p_item o SET x = 8 WHERE o.id = 2"}], "sample": bad})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["result"]["tx_open"])
        self.assertNotIn("sample", r["result"])
        r = self.w.handle({"op": "tx_exec", "statements": [{"sql": "SELECT x FROM p_item ORDER BY id"}]})
        self.assertEqual(r["result"]["results"][0]["rows"], [[7], [8]])   # both changes still in the transaction
        self.w.handle({"op": "tx_rollback"})
        self.assertEqual(self.raw.execute("SELECT SUM(x) FROM p_item").fetchone()[0], 0)

    def test_meta(self):
        cols = self.w.handle({"op": "meta", "what": "columns", "name": "p_item"})
        self.assertEqual(cols["result"]["rows"][0][0], "id", cols)
        self.assertEqual(cols["result"]["rows"][0][3], "PRI")
        objs = self.w.handle({"op": "meta", "what": "objects"})["result"]["rows"]
        self.assertIn("p_item", [o[0] for o in objs])
        ddl = self.w.handle({"op": "meta", "what": "ddl", "name": "p_item"})["result"]["rows"][0][0]
        self.assertIn("CREATE TABLE", ddl)



ORA = os.environ.get("PIPER_DB_E2E_ORACLE", "")      # host:port:user:password:service (gvenzl/oracle-free: FREEPDB1)
ORA_SYS = os.environ.get("PIPER_DB_E2E_ORACLE_SYS", "")   # system:password - only for killing the worker's session


@unittest.skipUnless(ORA, "PIPER_DB_E2E_ORACLE=host:port:user:password:service not set")
class LiveOracle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host, port, user, pw, svc = ORA.split(":", 4)
        cls.spec = {"engine": "oracle", "host": host, "port": int(port), "user": user, "password": pw, "database": svc}
        import oracledb
        cls.dsn = oracledb.makedsn(host, int(port), service_name=svc)
        cls.raw = oracledb.connect(user=user, password=pw, dsn=cls.dsn)
        cls.raw.autocommit = True
        k = cls.raw.cursor()
        for s in ("DROP TABLE IF EXISTS o_item", "CREATE TABLE o_item (id NUMBER PRIMARY KEY, x NUMBER, email VARCHAR2(80), nick VARCHAR2(10 CHAR))",
                  "INSERT INTO o_item (id, x, email) VALUES (1, 0, 'a@x')", "INSERT INTO o_item (id, x, email) VALUES (2, 0, 'b@x')"):
            k.execute(s)
        time.sleep(4)   # a READ ONLY transaction cannot read a table younger than its snapshot (ORA-01466)

    def setUp(self):
        self.w = W.Worker(out=io.StringIO())
        r = self.w.handle({"op": "open", "spec": self.spec})
        self.assertTrue(r["ok"], r)
        self.assertTrue(r["result"]["server_id"])

    def tearDown(self):
        for m in list(self.w.conns):
            self.w.drop(m)

    def x(self, sql):
        k = self.raw.cursor()
        k.execute(sql)
        return k.fetchall() if k.description else None

    def test_read_and_refused_writes(self):
        r = self.w.handle({"op": "query", "sql": "SELECT id, x FROM o_item ORDER BY id"})
        self.assertEqual(r["result"]["rows"], [[1, 0], [2, 0]], r)
        r = self.w.handle({"op": "query", "sql": "UPDATE o_item SET x = 5"})
        self.assertFalse(r["ok"])
        self.assertIn("ORA-01456", r["error"])           # READ ONLY transaction
        self.assertEqual(self.x("SELECT SUM(x) FROM o_item")[0][0], 0)

    def test_a_lower_case_schema_is_the_user(self):
        me = self.spec["user"].lower()
        r = self.w.handle({"op": "query", "sql": "SELECT COUNT(*) FROM o_item", "schema": me})
        self.assertTrue(r["ok"], r)
        objs = self.w.handle({"op": "meta", "what": "objects", "schema": me})["result"]["rows"]
        self.assertIn("O_ITEM", [o[0] for o in objs])
        eng = self.w.handle({"op": "meta", "what": "engines", "schema": me})["result"]["rows"]
        self.assertIn("O_ITEM", [e[1] for e in eng])      # dbtools' preview gate reads this

    @unittest.skipUnless(ORA_SYS, "PIPER_DB_E2E_ORACLE_SYS=system:password not set")
    def test_a_session_the_server_killed_is_replaced(self):
        import oracledb
        u, p = ORA_SYS.split(":", 1)
        sysc = oracledb.connect(user=u, password=p, dsn=self.dsn)
        sysc.autocommit = True
        for op in ({"op": "query", "sql": "SELECT 1 FROM dual"}, {"op": "meta", "what": "schemas"}):
            self.assertTrue(self.w.handle(op)["ok"])
            k = sysc.cursor()
            k.execute("SELECT sid, serial# FROM v$session WHERE module = 'piper-read'")
            for sid, ser in k.fetchall():
                k.execute("ALTER SYSTEM KILL SESSION '%d,%d' IMMEDIATE" % (sid, ser))
            time.sleep(0.5)
            r = self.w.handle(op)
            self.assertTrue(r["ok"], (op, r))
            self.assertTrue(self.w.handle(op)["ok"])
        sysc.close()

    def test_preview_commit_and_timeout(self):
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE o_item SET x = x + 1"}], "preview": True})
        self.assertEqual(r["result"]["results"][0]["rowcount"], 2, r)
        self.assertEqual(self.x("SELECT SUM(x) FROM o_item")[0][0], 0)
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE o_item SET x = x + 1"}], "expect": [2]})
        self.assertTrue(r["result"]["committed"], r)
        self.assertEqual(self.x("SELECT SUM(x) FROM o_item")[0][0], 2)
        self.x("UPDATE o_item SET x = 0")
        t0 = time.time()
        r = self.w.handle({"op": "query", "sql": "SELECT COUNT(*) FROM all_objects a, all_objects b, all_objects c",
                           "timeout_s": 2})
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(r.get("code"), "cancelled", r)
        self.assertTrue(self.w.handle({"op": "query", "sql": "SELECT 1 FROM dual"})["ok"])   # still usable

    def test_meta_and_big_cell(self):
        cols = self.w.handle({"op": "meta", "what": "columns", "name": "O_ITEM"})["result"]["rows"]
        self.assertEqual((cols[0][0], cols[0][3]), ("ID", "PRI"))
        types = {c[0]: c[1] for c in cols}
        self.assertEqual(types["EMAIL"], "VARCHAR2(80)")
        self.assertEqual(types["NICK"], "VARCHAR2(10 CHAR)")   # was VARCHAR2(40): bytes of a 10-character column
        r = self.w.handle({"op": "query", "sql": "SELECT TO_CLOB(RPAD('x', 4000, 'x')) || RPAD('y', 4000, 'y') FROM dual"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(r["result"]["rows"][0][0]), 8000)   # a CLOB comes back as text, not a locator


MSSQL = os.environ.get("PIPER_DB_E2E_MSSQL", "")    # host:port:user:password:database


@unittest.skipUnless(MSSQL, "PIPER_DB_E2E_MSSQL=host:port:user:password:database not set")
class LiveMSSQL(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        host, port, user, pw, db = MSSQL.split(":", 4)
        cls.spec = {"engine": "mssql", "host": host, "port": int(port), "user": user, "password": pw, "database": db}
        import pytds
        cls.raw = pytds.connect(dsn=host, port=int(port), user=user, password=pw, database=db, autocommit=True,
                                bytes_to_unicode=True)
        k = cls.raw.cursor()
        for s in ("DROP TABLE IF EXISTS m_child", "DROP TABLE IF EXISTS m_item", "CREATE TABLE m_item (id INT PRIMARY KEY, x INT, email NVARCHAR(80))",
                  "INSERT INTO m_item VALUES (1, 0, N'a@x'), (2, 0, N'b@x')"):
            k.execute(s)

    def setUp(self):
        self.w = W.Worker(out=io.StringIO())
        r = self.w.handle({"op": "open", "spec": self.spec})
        self.assertTrue(r["ok"], r)

    def tearDown(self):
        for m in list(self.w.conns):
            self.w.drop(m)

    def x(self, sql):
        k = self.raw.cursor()
        k.execute(sql)
        return k.fetchall() if k.description else None

    def test_read_is_rolled_back(self):
        r = self.w.handle({"op": "query", "sql": "SELECT id, x FROM m_item ORDER BY id"})
        self.assertEqual(r["result"]["rows"], [[1, 0], [2, 0]], r)
        self.w.handle({"op": "query", "sql": "UPDATE m_item SET x = 5"})   # dbsql refuses it before; here: rolled back
        self.assertEqual(self.x("SELECT SUM(x) FROM m_item")[0][0], 0)

    def test_a_locked_row_is_a_quick_clear_error_not_a_hang(self):
        import pytds
        host, port, user, pw, db = MSSQL.split(":", 4)
        holder = pytds.connect(dsn=host, port=int(port), user=user, password=pw, database=db, autocommit=False)
        try:
            holder.cursor().execute("UPDATE m_item SET x = 9 WHERE id = 1")   # an open transaction holds the row
            t0 = time.time()
            r = self.w.handle({"op": "query", "sql": "SELECT x FROM m_item WHERE id = 1", "timeout_s": 60})
            self.assertLess(time.time() - t0, 15)
            self.assertEqual(r.get("code"), "locked", r)
        finally:
            holder.rollback()
            holder.close()
        r = self.w.handle({"op": "query", "sql": "SELECT x FROM m_item WHERE id = 1"})
        self.assertEqual(r["result"]["rows"], [[0]], r)    # the same worker reads again

    def test_cancel_then_the_next_call_works(self):
        t0 = time.time()
        r = self.w.handle({"op": "query", "sql": "WAITFOR DELAY '00:00:20'; SELECT 1", "timeout_s": 2})
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(r.get("code"), "cancelled", r)
        for _ in range(3):   # pytds after a cancel: the stream was out of step (Invalid TDS marker)
            r = self.w.handle({"op": "query", "sql": "SELECT id FROM m_item ORDER BY id"})
            self.assertEqual(r["result"]["rows"], [[1], [2]], r)

    def test_a_session_the_server_killed_is_replaced(self):
        for op in ({"op": "query", "sql": "SELECT 1"}, {"op": "meta", "what": "schemas"}):
            self.assertTrue(self.w.handle(op)["ok"])
            for (spid,) in self.x("SELECT session_id FROM sys.dm_exec_sessions WHERE program_name = 'piper-read'"):
                self.x("KILL %d" % spid)
            time.sleep(0.5)
            r = self.w.handle(op)
            self.assertTrue(r["ok"], (op, r))
            self.assertTrue(self.w.handle(op)["ok"])
        self.assertTrue(self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE m_item SET x = 0 WHERE id = 2"}]})["ok"])
        for (spid,) in self.x("SELECT session_id FROM sys.dm_exec_sessions WHERE program_name = 'piper-write'"):
            self.x("KILL %d" % spid)
        time.sleep(0.5)
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE m_item SET x = 0 WHERE id = 2"}]})
        self.assertTrue(r["ok"], r)

    def test_preview_commit_and_meta(self):
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE m_item SET x = x + 1"}], "preview": True})
        self.assertEqual(r["result"]["results"][0]["rowcount"], 2, r)
        self.assertEqual(self.x("SELECT SUM(x) FROM m_item")[0][0], 0)
        r = self.w.handle({"op": "execute", "statements": [{"sql": "UPDATE m_item SET x = x + 1"}], "expect": [2]})
        self.assertTrue(r["result"]["committed"], r)
        self.assertEqual(self.x("SELECT SUM(x) FROM m_item")[0][0], 2)
        self.x("UPDATE m_item SET x = 0")
        cols = self.w.handle({"op": "meta", "what": "columns", "name": "m_item"})["result"]["rows"]
        self.assertEqual((cols[0][0], cols[0][3]), ("id", "PRI"))
        self.x("DROP TABLE IF EXISTS m_child")
        self.x("CREATE TABLE m_child (id INT PRIMARY KEY, item_id INT REFERENCES m_item(id), d DECIMAL(10,2), t NVARCHAR(MAX))")
        types = {c[0]: c[1] for c in self.w.handle({"op": "meta", "what": "columns", "name": "m_child"})["result"]["rows"]}
        self.assertEqual((types["d"], types["t"]), ("decimal(10,2)", "nvarchar(max)"))   # was decimal / nvarchar(-1)
        # Piper's "schema" on SQL Server is the database: an FK jump opened schema "dbo" -> "Database 'dbo' does not exist"
        fk = self.w.handle({"op": "meta", "what": "fks", "name": "m_child"})["result"]["rows"][0]
        ref = self.w.handle({"op": "meta", "what": "refs", "name": "m_item"})["result"]["rows"][0]
        self.assertEqual((fk[2], ref[0]), (self.spec["database"], self.spec["database"]))
        self.assertIn(self.spec["database"], [r[0] for r in self.w.handle({"op": "meta", "what": "schemas"})["result"]["rows"]])


if __name__ == "__main__":
    unittest.main()

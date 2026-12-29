"""Who may write, what happens to existing data, and what children are allowed to see."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.adapters.persistence.llm_store.core import catalog_checksum, create_database  # noqa: E402
from backend.adapters.persistence.llm_store.schema import SCHEMA_CHECKSUM  # noqa: E402
from harness import CONTROL_TOKEN, Machine, PLUGIN_ROOT, TOKEN, process_alive, wait_until  # noqa: E402


class StorageAndLifecycle(unittest.TestCase):
    def setUp(self):
        self.machine = Machine()
        self.addCleanup(self.machine.close)

    def backups(self) -> list[dict]:
        return json.loads((self.machine.plugin / "data/backups/index.json").read_text())["backups"]

    def test_standby_reads_but_writes_nothing(self):
        self.machine.add_model("Alpha")
        plugin = self.machine.start(active=False)
        health = plugin.internal("health")[1]
        self.assertEqual((health["lifecycle"], health["lifecycle_role"]), (1, "standby"))
        self.assertEqual([row["name"] for row in plugin.get("/models")[1]["models"]], ["Alpha"])
        self.assertFalse(self.machine.database.exists())
        self.assertFalse((self.machine.plugin / "config/models.json").exists())

        self.assertEqual(plugin.activate("take_over", 3), (200, {"role": "active", "epoch": 3}))
        self.assertEqual(plugin.activate("take_over", 3), (200, {"role": "active", "epoch": 3}))
        self.assertEqual(plugin.lifecycle("take_over", 2)[0], 409)
        with sqlite3.connect(self.machine.database) as db:
            self.assertEqual(catalog_checksum(db), SCHEMA_CHECKSUM)
        db.close()
        self.assertEqual(self.machine.database.stat().st_mode & 0o777, 0o600)

    def test_only_one_process_is_active_and_release_hands_over(self):
        first = self.machine.start()
        second = self.machine.start(active=False)
        status, body = second.lifecycle("take_over", 2)
        self.assertEqual((status, body["retryable"], second.internal("health")[1]["lifecycle_role"]), (503, True, "standby"))
        self.assertEqual(first.lifecycle("release", 3), (200, {"role": "released", "epoch": 3}))
        self.assertEqual(second.activate("take_over", 4)[0], 200)
        self.assertEqual(first.lifecycle("resume", 5)[0], 503)
        self.machine.add_model("Late")
        self.assertEqual([row["name"] for row in first.get("/models")[1]["models"]], ["Late"])
        self.assertFalse((self.machine.plugin / "config/models.json").exists())
        second.stop()
        self.assertEqual(first.activate("resume", 6), (200, {"role": "active", "epoch": 6}))

    def test_existing_data_is_adopted_and_backed_up_once_per_version(self):
        create_database(self.machine.database, app_version="earlier", now=1)
        with sqlite3.connect(self.machine.database) as db:
            db.execute("INSERT INTO t_llm_tests(tested_at, model, is_ok, tok_s) VALUES (?, 'A', 1, 9)", (time.time(),))
            before = db.execute("SELECT * FROM t_llm_schema_migrations").fetchall()
        db.close()
        for version, reasons in (
            ("0.1.0", ["first_takeover"]),
            ("0.1.0", ["first_takeover"]),
            ("0.1.1", ["before_update", "first_takeover"]),
            ("0.1.2", ["before_update", "before_update"]),
        ):
            plugin = self.machine.start(version=version)
            self.assertEqual(plugin.get("/history/model?model=A")[1]["test_stats"]["count"], 1)
            plugin.stop()
            self.assertEqual([row["reason"] for row in self.backups()], reasons)
        files = {path.stem for path in (self.machine.plugin / "data/backups").glob("*.db")}
        self.assertEqual(files, {row["backup_id"] for row in self.backups()})
        with sqlite3.connect(self.machine.database) as db:
            self.assertEqual(db.execute("SELECT * FROM t_llm_schema_migrations").fetchall(), before)
            self.assertEqual(catalog_checksum(db), SCHEMA_CHECKSUM)
        db.close()

    def test_a_database_it_cannot_use_is_left_alone_and_reported(self):
        create_database(self.machine.database, app_version="earlier", now=1)
        with sqlite3.connect(self.machine.database) as db:
            db.execute("PRAGMA user_version = 5")
            db.execute("PRAGMA journal_mode = DELETE")
        db.close()
        old = self.machine.database.read_bytes()
        self.machine.add_model("Alpha")
        plugin = self.machine.start()
        self.assertEqual(plugin.internal("health")[1]["storage_error"], "schema_too_old")
        status, body = plugin.get("/history/model?model=A")
        self.assertEqual((status, body["error"]["code"]), (503, "storage.control_unavailable"))
        listing = plugin.rescanned_models()
        self.assertEqual(([row["name"] for row in listing["models"]], listing["db_available"]), (["Alpha"], False))
        plugin.stop()
        self.assertEqual(self.machine.database.read_bytes(), old)

        self.machine.database.write_bytes(b"not a database" * 100)
        damaged = self.machine.database.read_bytes()
        plugin = self.machine.start(version="0.1.1")
        self.assertEqual(plugin.internal("health")[1]["storage_error"], "backup_failed")
        self.assertEqual(self.machine.database.read_bytes(), damaged)

    def test_children_see_the_users_home_and_no_credential(self):
        self.machine.context["env"] = {"HTTPS_PROXY": "http://user:pass@127.0.0.1:9"}
        plugin = self.machine.start(PLUGIN_SECRETS_FILE="/secret/place", SOIADECK_NOTIFY_TOKEN="notify-credential")
        plugin.rescanned_models()
        seen = (self.machine.commands / "env.log").read_text()
        self.assertIn(f"HOME={self.machine.home}\n", seen)
        for hidden in (TOKEN, CONTROL_TOKEN, "PLUGIN_", "SOIADECK_"):
            self.assertNotIn(hidden, seen)
        log = plugin.log.read_text()
        for hidden in (TOKEN, CONTROL_TOKEN, "user:pass"):
            self.assertNotIn(hidden, log)

    def stored(self) -> dict:
        """The runtime rows, and every file of the plugin with the time it was last written."""
        with sqlite3.connect(f"file:{self.machine.database}?mode=ro", uri=True) as db:
            rows = db.execute("SELECT name, updated_at FROM t_llm_runtime ORDER BY name").fetchall()
        db.close()
        # Reading maps the index of the journal, which touches it.
        files = [path for path in (self.machine.plugin / "data").rglob("*") if path.suffix != ".db-shm"]
        return {"runtime": rows, "files": {str(path): path.stat().st_mtime_ns for path in files if path.is_file()}}

    def test_nothing_runs_or_is_written_while_nobody_asks(self):
        self.machine.add_model("Alpha")
        plugin = self.machine.start()
        plugin.rescanned_models()
        counts = [-1]

        def settled() -> bool:
            counts.append(self.machine.calls())
            time.sleep(0.5)
            return counts[-1] == counts[-2] == self.machine.calls()

        self.assertTrue(wait_until(settled))
        before, stored = self.machine.calls(), self.stored()
        self.assertGreater(before, 0)
        self.assertEqual([name for name, updated in stored["runtime"] if updated], ["Alpha"])
        for _ in range(5):
            plugin.internal("health")
            time.sleep(0.6)
        self.assertEqual((self.machine.calls(), self.stored()), (before, stored))

    def test_it_exits_when_the_host_disappears(self):
        launcher = (
            "import subprocess, sys, os\n"
            "p = subprocess.Popen([sys.executable, sys.argv[1]], start_new_session=True, stdout=subprocess.PIPE)\n"
            "p.stdout.readline(); print(p.pid, flush=True); os._exit(0)\n"
        )
        env = {
            "PATH": f"{self.machine.commands}:/usr/bin:/bin",
            "PLUGIN_DATA_DIR": str(self.machine.plugin / "data"),
            "PLUGIN_PROXY_TOKEN": TOKEN,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        out = subprocess.run(
            [sys.executable, "-c", launcher, str(PLUGIN_ROOT / "backend/main.py")],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        pid = int(out.stdout.split()[0])
        self.assertTrue(wait_until(lambda: not process_alive(pid), 10), out.stderr)

    def test_model_log_rotation_and_retention(self):
        import os
        import tempfile
        from pathlib import Path

        sys.path.insert(0, str(PLUGIN_ROOT))
        try:
            from backend.host.model_launcher import rotate_and_prune_model_logs
        finally:
            if sys.path and sys.path[0] == str(PLUGIN_ROOT):
                sys.path.pop(0)

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "model-logs"
            model_dir = base / "Alpha"
            old_month = model_dir / "2026-10"
            old_month.mkdir(parents=True)
            now = time.time()

            active_log = model_dir / "serve_Alpha.log"
            active_log.write_bytes(b"0123456789" * 20)
            os.utime(active_log, (now, now))

            expired_log = old_month / "serve_Alpha.2026-10-01.log"
            expired_log.write_bytes(b"expired-log-data")
            expired_ts = now - (20 * 86400)
            os.utime(expired_log, (expired_ts, expired_ts))

            stats = rotate_and_prune_model_logs(base, max_file_bytes=64, retention_days=14, now=now)
            self.assertEqual(stats["rotated_files"], 1)
            self.assertEqual(stats["pruned_files"], 1)
            self.assertFalse(active_log.exists())
            self.assertFalse(expired_log.exists())
            self.assertFalse(old_month.exists())
            archived_logs = list(model_dir.glob("*/*.log"))
            self.assertEqual(len(archived_logs), 1)
            self.assertEqual(archived_logs[0].stat().st_size, 64)


if __name__ == "__main__":
    unittest.main()

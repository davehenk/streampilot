import contextlib
import importlib.machinery
import importlib.util
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "scripts" / "streampilot-tech"
loader = importlib.machinery.SourceFileLoader("tech_cli", str(path))
spec = importlib.util.spec_from_loader(loader.name, loader)
tech_cli = importlib.util.module_from_spec(spec)
loader.exec_module(tech_cli)


class TechCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        config, base = root / "etc", root / "instances"
        config.mkdir()
        (base / "61003" / "streampilot").mkdir(parents=True)
        self.env = config / "61003.env"
        self.env.write_text('SP_VIEWER_USER="viewer"\nOTHER="keep untouched"\n')
        self.env.chmod(0o600)
        self.server = base / "61003" / "streampilot" / "server.py"
        self.server.write_text("def _is_tech(): pass\ntech_export and _is_tech()\n" +
                               "@require_login(tech_export=True)\n" * 3)
        self.db_path = base / "61003" / "mini.db"
        with sqlite3.connect(self.db_path) as db:
            db.execute("CREATE TABLE auth_credentials(id INTEGER PRIMARY KEY, username TEXT, password_hash TEXT)")
            db.execute("INSERT INTO auth_credentials VALUES(1, 'admin', 'hash')")
        for name, value in (("CONFIG", config), ("BASE", base), ("LOCK", root / "lock")):
            patcher = patch.object(tech_cli, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_roundtrip_disable_and_preserve_other_settings(self):
        password = 'a complex "$\\ café password'
        with contextlib.redirect_stdout(io.StringIO()):
            tech_cli.save_tech(61003, password)
            self.assertEqual(tech_cli.settings(self.env),
                             {"SP_VIEWER_USER": "viewer", "SP_TECH_USER": "tech",
                              "SP_TECH_PASSWORD": password})
            self.assertEqual(self.env.stat().st_mode & 0o777, 0o600)
            tech_cli.save_tech(61003)
        self.assertEqual(self.env.read_text(), 'SP_VIEWER_USER="viewer"\nOTHER="keep untouched"\n')

    def test_reject_collisions_and_unguarded_code(self):
        original = self.env.read_bytes()
        with self.assertRaises(ValueError):
            tech_cli.save_tech(61003, "short")
        self.env.write_text('SP_VIEWER_USER="tech"\n')
        with self.assertRaisesRegex(ValueError, "viewer username"):
            tech_cli.save_tech(61003, "long-enough-password")
        self.env.write_bytes(original)
        with sqlite3.connect(self.db_path) as db:
            db.execute("UPDATE auth_credentials SET username='tech'")
        with self.assertRaisesRegex(ValueError, "admin username"):
            tech_cli.save_tech(61003, "long-enough-password")
        self.server.write_text("unprotected")
        with self.assertRaisesRegex(ValueError, "authorization code"):
            tech_cli.save_tech(61003, "long-enough-password")
        self.assertEqual(self.env.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()

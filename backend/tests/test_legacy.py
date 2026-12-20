"""Things made before the product was renamed from Mira to TiTia must keep working."""
import json
import shutil
import unittest
import zipfile

import _env  # noqa: F401

from app import backup, config, hooks
from app.api import auth


class LegacyNames(unittest.TestCase):
    def test_old_mira_api_keys_still_log_in(self):
        old = "mira_oldkeyfromtheolddays"
        auth._save(auth._load() + [{"id": "legacy01", "name": "old", "scope": "chat", "hash": auth._hash(old), "prefix": old[:9], "created": 0, "last_used": None}])
        try:
            self.assertEqual(auth.check(old, "master-key-x", "10.9.9.9"), "chat")
            new, _ = auth.create("new key")
            self.assertTrue(new.startswith("titia_"))
            self.assertEqual(auth.check(new, "master-key-x", "10.9.9.9"), "chat")
        finally:
            auth._save([r for r in auth._load() if r["id"] != "legacy01" and r["name"] != "new key"])

    def test_old_mira_backups_are_listed_verified_and_not_confused(self):
        made = backup.create("legacy")
        new_path = backup._path(made["name"])
        old_name = "mira-backup-20200101-000000.zip"
        old_path = new_path.with_name(old_name)
        with zipfile.ZipFile(new_path) as zin, zipfile.ZipFile(old_path, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "manifest.json":
                    m = json.loads(data)
                    m["app"] = "mira"                    # what a pre-rename backup says about itself
                    data = json.dumps(m).encode()
                zout.writestr(item, data)
        try:
            self.assertIn(old_name, [b["name"] for b in backup.list_all()])
            self.assertEqual(backup.verify(old_name)["app"], "mira")
            with self.assertRaises(ValueError):
                backup._path("evil-backup-20200101-000000.zip")
        finally:
            old_path.unlink(missing_ok=True)
            backup.remove(made["name"])

    def test_inbound_webhook_accepts_the_old_signature_header_name(self):
        made = hooks.add_inbound("legacyhook", "Say hi.")
        raw = b'{"hello": 1}'
        sig = hooks.sign(made["secret"], raw)
        try:
            status, _ = hooks.handle_inbound("legacyhook", raw, {"X-Mira-Signature": sig, "X-Mira-Delivery": "legacy-1"})
            self.assertEqual(status, 202)
            self.assertEqual(hooks.handle_inbound("legacyhook", raw, {"X-Mira-Signature": "sha256=wrong"})[0], 401)
        finally:
            hooks.remove_inbound("legacyhook")

if __name__ == "__main__":
    unittest.main()

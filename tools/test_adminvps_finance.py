import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import adminvps_finance as worker


class TestServer(unittest.TestCase):
    def setUp(self):
        day = worker.datetime.now(worker.finance.MSK).date().isoformat()
        self.package = {name: dict(org_id=worker.DEFAULT_ORG, report_through=day)
                        for name in ("osv.json", "creditors.json", "debtors.json", "bank_operations.json")}
        self.package["bank_operations.json"].update(count=1, items=[{}])

    def test_incomplete(self):
        del self.package["debtors.json"]
        self.assertRaises(ValueError, worker.verify, self.package)

    def test_wrong_org(self):
        self.package["osv.json"]["org_id"] = "other"
        self.assertRaises(ValueError, worker.verify, self.package)

    def test_old(self):
        self.package["creditors.json"]["report_through"] = "2001-01-01"
        self.assertRaises(ValueError, worker.verify, self.package)

    def test_count(self):
        self.package["bank_operations.json"]["count"] = 2
        self.assertRaises(ValueError, worker.verify, self.package)

    def test_dry_run_and_receipt(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, CREDENTIALS_DIRECTORY=folder), \
                patch.object(worker.finance, "collect_package", return_value=self.package), \
                patch.object(worker.finance, "post") as post, patch.object(sys, "argv", ["worker"]):
            Path(folder, "ingest").write_text("test-only")
            worker.run()
            post.assert_not_called()
            sys.argv.append("--publish")
            post.return_value = {"ok": True, "files": ["osv.json"]}
            self.assertRaises(ValueError, worker.run)
            post.return_value["files"] = list(self.package)
            worker.run()
            self.assertEqual(post.call_count, 2)


if __name__ == "__main__":
    unittest.main()

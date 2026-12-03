import sqlite3
from contextlib import closing
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from printing import Journal


class JournalTests(unittest.TestCase):
    def test_idle_recovery_reuses_snapshot_and_mutation_invalidates_it(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = Journal(Path(folder) / 'journal.db')
            with patch('printing.sqlite3.connect', wraps=sqlite3.connect) as connect:
                self.assertEqual(journal.pending('shop'), [])
                self.assertEqual(journal.pending('shop'), [])
                self.assertEqual(connect.call_count, 1)
            journal.put('shop', 'job', 'token', 'failed')
            self.assertEqual(journal.pending('shop')[0]['id'], 'job')
            journal.put('shop', 'job', 'token', 'acknowledged')
            self.assertEqual(journal.pending('shop'), [])

    def test_existing_recovery_records_survive_schema_upgrade_then_expire(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'journal.db'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE attempts(scope TEXT,id TEXT,token TEXT,state TEXT,detail TEXT,PRIMARY KEY(scope,id))')
                db.execute("INSERT INTO attempts VALUES ('shop','job','token','submitted','')")
            journal = Journal(path)
            self.assertEqual(journal.pending('shop')[0]['id'], 'job')
            with closing(sqlite3.connect(path)) as db, db: db.execute('UPDATE attempts SET updated_at=?', (time.time() - 86401,))
            journal.last_cleanup -= 3601
            self.assertEqual(journal.pending('shop'), [])


if __name__ == '__main__': unittest.main()

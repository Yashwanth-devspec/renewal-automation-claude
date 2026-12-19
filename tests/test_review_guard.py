"""Exercise dashboard confirmations on temporary CSVs. No delivery script should run."""
import csv
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))


class ReviewGuard(unittest.TestCase):
    def setUp(self):
        import main
        self.main = main
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.object(main, 'ADVISORS_DIR', tmp.name):
            self.ws = main.Workspace('demo')
        self.file = Path(self.ws.csv)
        self.original = ("policy_no,name,mobile,premium,reminder_sent,expiry_date\n"
                         "A,Sample A,9000000001,1000,No,2026-12-20\n"
                         "B,Sample B,9000000001,2000,No,2026-12-20\n")
        self.file.write_text(self.original)
        config = patch.object(main, 'settings', return_value=dict(SAFE_TEST_MODE=False, ADVISOR_PHONE='', TEST_NUMBER=''))
        config.start()
        self.addCleanup(config.stop)

    def review(self):
        return self.main._pending_snapshot(self.ws)['revision']

    def confirm(self, revision):
        request = self.main.ConfirmSendRequest(revision=revision, excluded=['A'])
        return self.main.confirm_send(request, self.ws)

    def test_changed_review(self):
        rev = self.review()
        changed = self.original.replace('2000', '3000')
        self.file.write_text(changed)
        self.assertIn('error', self.confirm(rev))
        self.assertEqual(self.file.read_text(), changed)

    def test_selection_and_second_confirmation(self):
        reply = self.confirm(self.review())
        self.assertEqual(reply['confirmed'], 1)
        with self.file.open() as f:
            self.assertEqual([r['send_whatsapp'] for r in csv.DictReader(f)], ['No', 'Yes'])
        self.file.write_text(self.original)
        req = self.main.Phase2Request(mode='reminder', from_date='', to_date='', revision=reply['revision'])
        with patch.object(self.main, 'run_script', side_effect=AssertionError('must not send')):
            self.assertEqual(self.main.start_phase2(req, self.ws)['status'], 'error')
        self.assertFalse(self.ws.running)

    def test_running_blocks_confirm(self):
        rev = self.review()
        self.ws.running = True
        self.assertIn('error', self.confirm(rev))

    def test_duplicate_number(self):
        self.file.write_text(self.original.replace('B,Sample', 'A,Sample'))
        self.assertIn('error', self.confirm(self.review()))

    def test_reminder_requires_same_scrape_term_and_phone(self):
        from copy import deepcopy
        customer = dict(policy_no='ABC123', mobile='9000000001', to_date='2026-12-25', portal_run_at='run1')
        candidates = [customer, dict(customer, mobile='9000000002'), dict(customer, to_date='2026-12-26'),
                      dict(customer, portal_run_at='run2')]
        for target, expected in [('test', 'Test only'), ('customer', 'Sent')]:
            self.file.write_text("policy_no,expiry_date,mobile,portal_run_at,reminder_sent,send_target,send_status,reminder_from,reminder_to\n"
                                 f"ABC123,25-12-2026,9000000001,run1,Yes,{target},Sent,2026-12-19,2026-12-25\n")
            with patch.object(self.main, 'voice_relay', return_value=dict(candidates=deepcopy(candidates))):
                result = self.main.voice_candidates(self.ws)
            self.assertEqual(result['reminder_range'], ['2026-12-19', '2026-12-25'])
            self.assertEqual([p.get('whatsapp_reminder') for p in result['candidates']], [expected, None, None, None])

    def test_customer_filters(self):
        today = date.today()
        db = self.main.book_conn(self.ws)
        try:
            rows = [(str(i), str(9100000000+i), today.isoformat()) for i in range(301)]
            rows += [('past', '9200000000', (today-timedelta(days=3)).isoformat()),
                     ('soon', '9200000000', (today+timedelta(days=7)).isoformat())]
            db.executemany('INSERT INTO policies(policy_no, mobile, to_date) VALUES(?,?,?)', rows)
            db.commit()
        finally:
            db.close()
        result = self.main.list_customers(ws=self.ws)
        self.assertEqual(len(result['customers']), 302)
        self.assertEqual(result['summary']['due_7_days'], 302)
        shared = next(c for c in result['customers'] if c['mobile'] == '9200000000')
        self.assertEqual([t['status']['days'] for t in shared['terms']], [-3, 7])

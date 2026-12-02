import unittest
from concurrent.futures import ThreadPoolExecutor

from tests.test_broadcast import BEAT_NS, HeldCandidate, RadioCase, scenario


class ReviewTest(RadioCase, unittest.TestCase):
    def close_show(self):
        return self.radio.desk.post('session_close', {'session': 'show'})

    def test_cannot_close_missing_frame(self):
        self.radio.open_pcm([17, 19])
        self.radio.now = 2 * BEAT_NS
        self.radio.send(1)
        self.assertEqual(self.close_show(), {
            'state': 'incomplete', 'session': 'show',
            'coverage': {'planned': 2, 'delivered': 1, 'missing': [2]},
        })
        self.assertEqual(self.radio.desk.post('review_list', {}), [])
        self.assertEqual(self.radio.desk.post('session_get', {'session': 'show'})['state'], 'open')

    def test_dispatched_only(self):
        self.radio.open_pcm([17, 19])
        self.radio.now = 2 * BEAT_NS
        self.radio.send(1)
        held = HeldCandidate('show', 2)
        self.radio.to_desk.hold_candidate = held
        with ThreadPoolExecutor(max_workers=1) as worker:
            last = worker.submit(self.radio.send, 2)
            try:
                self.assertTrue(held.reached.wait(5), 'last candidate was not dispatched')
                self.assertEqual(self.radio.desk.post('dispatch_status', {'session': 'show'})['cursor'], 2)
                self.assertEqual([row['frame'] for row in self.radio.history()], [1])
                incomplete = self.close_show()
                self.assertEqual(incomplete['state'], 'incomplete')
                self.assertEqual(incomplete['coverage'], {'planned': 2, 'delivered': 1, 'missing': [2]})
                self.assertEqual(self.radio.desk.post('review_list', {}), [])
                self.assertEqual(self.radio.desk.post('session_get', {'session': 'show'})['state'], 'open')
            finally:
                held.release.set()
            self.assertEqual(last.result(timeout=10)['frame'], 2)
        self.assertEqual(self.close_show()['coverage'], {'planned': 2, 'delivered': 2, 'missing': []})

    def test_closed_report_survives_restart(self):
        self.radio.open_pcm([31, 37], empty=1)
        self.radio.now = 3 * BEAT_NS
        self.radio.send(1)
        receipt = self.radio.redact(2, 2)
        self.radio.send(2)
        self.radio.send(3)
        signed = self.close_show()
        self.assertEqual(signed['state'], 'closed')
        self.assertEqual(signed['coverage'], {'planned': 3, 'delivered': 3, 'missing': []})
        self.assertEqual(signed['orders'], [receipt])
        expected = [
            {'frame': 1, 'planned_kind': 'original', 'actual_kind': 'original',
             'source': {'clip': 'voice', 'revision': 1, 'offset': 0}, 'send_operation': 'send-1', 'redactions': []},
            {'frame': 2, 'planned_kind': 'original', 'actual_kind': 'redacted',
             'source': {'clip': 'voice', 'revision': 1, 'offset': 1}, 'send_operation': 'send-2', 'redactions': ['quiet']},
            {'frame': 3, 'planned_kind': 'empty', 'actual_kind': 'empty',
             'source': None, 'send_operation': 'send-3', 'redactions': []},
        ]
        self.assertEqual(signed['rows'], expected)
        self.radio.restart()
        stored = self.radio.desk.post('review_get', {'report_id': signed['report_id']})
        self.assertEqual(stored, signed)
        self.assertEqual(self.radio.status(), receipt)
        self.assertEqual(self.radio.desk.post('session_get', {'session': 'show'})['report_id'], signed['report_id'])
        self.assertEqual(self.radio.desk.post('review_list', {}), [signed['report_id']])
        scenario('V8', {'sources': [0, 1, None], 'redaction': [2, 2]}, expected, signed['rows'],
                 expected, stored['rows'], ['review/evidence.py', 'review/reconcile.py', 'review/archive.py'],
                 'Frozen material offsets 0 and 1 occupy the first two positions. The second was protected before its first delivery, and the last is explicit silence.')

    def test_reused_source_positions(self):
        self.radio.add('notice', [81])
        repeated = {'clip': 'notice', 'revision': 1, 'offset': 0, 'count': 1}
        self.radio.open([repeated, repeated, {'empty': 1}])
        self.radio.now = 3 * BEAT_NS
        self.radio.send(1)
        self.radio.redact(2, 2)
        self.radio.send(2)
        self.radio.send(3)
        self.assertEqual([(row['frame'], row['kind']) for row in self.radio.history()], [
            (1, 'original'), (2, 'redacted'), (3, 'empty'),
        ])
        signed = self.close_show()
        a, b, empty = signed['rows']
        self.assertEqual(a['source'], {'clip': 'notice', 'revision': 1, 'offset': 0})
        self.assertEqual(b['source'], a['source'])
        self.assertEqual([(row['actual_kind'], row['redactions']) for row in (a, b, empty)], [
            ('original', []), ('redacted', ['quiet']), ('empty', []),
        ])
        self.radio.restart()
        self.assertEqual(self.radio.desk.post('review_get', {'report_id': signed['report_id']}), signed)

    def test_unknown_report(self):
        with self.assertRaisesRegex(ValueError, '^report_not_found$'):
            self.radio.desk.post('review_get', {'report_id': 'review-missing'})

    def test_repeat_close(self):
        self.radio.open_pcm([29])
        self.radio.now = BEAT_NS
        self.radio.to_air.block_redaction_apply = True
        pending = self.radio.redact(1, 1)
        self.assertEqual(pending['state'], 'pending')
        self.assertEqual(self.radio.send(1)['kind'], 'original')
        signed = self.close_show()
        self.assertEqual(signed['state'], 'closed')
        self.assertEqual(signed['orders'], [pending])
        self.radio.restart()
        self.assertEqual(self.radio.redact(1, 1)['state'], 'confirmed')
        with self.assertRaisesRegex(ValueError, '^session_closed$'):
            self.radio.redact(1, 1, 'new-after-close')
        self.assertEqual(self.close_show(), signed)
        self.assertEqual(self.radio.desk.post('review_list', {}), [signed['report_id']])

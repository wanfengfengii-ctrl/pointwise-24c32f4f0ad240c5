import unittest

from tests.test_broadcast import FORMAT, RadioCase, encoded, pcm, scenario


class PrepareTest(RadioCase, unittest.TestCase):
    def test_rundown_frame_spans(self):
        opening = self.radio.add('opening', [120])
        notice = self.radio.add('notice', [-80])
        program = self.radio.open([
            {'clip': 'opening', 'revision': opening['revision'], 'offset': 0, 'count': 1},
            {'clip': 'notice', 'revision': notice['revision'], 'offset': 0, 'count': 1},
            {'empty': 1},
        ])
        expected = [[1, 1, 'opening'], [2, 2, 'notice'], [3, 3, None]]
        actual = [[row['first'], row['last'], row['source']['clip'] if row['source'] else None]
                  for row in program['spans']]
        self.assertEqual([opening['frames'], notice['frames']], [1, 1])
        self.assertEqual(program['frame_count'], 3)
        self.assertEqual(actual, expected)
        self.assertEqual(program['beats'][2], {'frame': 3, 'source': None})
        self.radio.now = 60_000_000
        for frame in (1, 2, 3):
            self.radio.send(frame)
        report = self.radio.desk.post('session_close', {'session': 'show'})
        downstream = [row['actual_kind'] for row in report['rows']]
        expected_kinds = ['original', 'original', 'empty']
        self.assertEqual(downstream, expected_kinds)
        scenario('V1', {'clip_pcm_bytes': [320, 320], 'explicit_empty_beats': 1},
                 expected, actual, expected_kinds, downstream,
                 ['material/ingest.py', 'schedule/rundown.py', 'schedule/dispatch.py', 'review/reconcile.py'],
                 'Two 320 byte clips each occupy one position. The one explicit empty beat is third.')

    def test_pinned_revision(self):
        first = self.radio.add('opening', [11, 27])
        newer = self.radio.add('opening', [99])
        self.assertEqual((first['revision'], newer['revision']), (1, 2))
        program = self.radio.open([
            {'clip': 'opening', 'revision': 1, 'offset': 0, 'count': 2}, {'empty': 1},
        ])
        self.assertEqual(program['spans'][0]['last'], 2)
        self.assertEqual(program['beats'], [
            {'frame': 1, 'source': {'clip': 'opening', 'revision': 1, 'offset': 0}},
            {'frame': 2, 'source': {'clip': 'opening', 'revision': 1, 'offset': 1}},
            {'frame': 3, 'source': None},
        ])
        self.radio.now = 60_000_000
        self.assertEqual(self.radio.send(1)['audio_b64'], encoded(b'\x0b\x00' * 160))
        self.assertEqual(self.radio.send(2)['audio_b64'], encoded(b'\x1b\x00' * 160))
        self.assertEqual(self.radio.send(3)['kind'], 'empty')

    def test_idempotent_init(self):
        self.radio.add('opening', [12])
        self.radio.add('opening', [46, 48])
        program = self.radio.open([{'clip': 'opening', 'revision': 2, 'offset': 1, 'count': 1}])
        self.radio.now = 20_000_000
        first = self.radio.send(1)
        self.radio.restart()
        self.assertEqual(self.radio.desk.post('material_get', {'clip': 'opening', 'revision': 2})['frames'], 2)
        self.assertEqual(self.radio.desk.post('session_get', {'session': 'show'}), program)
        self.assertEqual(self.radio.desk.post('dispatch_status', {'session': 'show'})['cursor'], 1)
        self.assertEqual(self.radio.send(1), first)
        self.assertEqual(first['audio_b64'], encoded(b'\x30\x00' * 160))
        self.assertEqual(self.radio.add('opening', [7])['revision'], 3)
        self.assertEqual(len(self.radio.history()), 1)

    def test_short_clip_refuses_open(self):
        clip = self.radio.add('short', [1, 2])
        entry = {'clip': 'short', 'revision': clip['revision'], 'offset': 0, 'count': 3}
        with self.assertRaisesRegex(ValueError, '^span_out_of_bounds$'):
            self.radio.open([{'empty': 1}, entry])
        with self.assertRaisesRegex(ValueError, '^session_not_found$'):
            self.radio.desk.post('session_get', {'session': 'show'})
        with self.assertRaisesRegex(ValueError, '^material_not_found$'):
            self.radio.open([{**entry, 'revision': 2}])
        legal = self.radio.open([{**entry, 'count': 2}])
        self.assertEqual(legal['frame_count'], 2)

    def test_partial_frame(self):
        with self.assertRaisesRegex(ValueError, '^partial_frame$'):
            self.radio.desk.post('material_add', {
                'clip': 'partial', 'format': FORMAT, 'audio_b64': encoded(pcm([10, 11]) + b'\xf0'),
            })
        with self.assertRaisesRegex(ValueError, '^material_not_found$'):
            self.radio.desk.post('material_get', {'clip': 'partial', 'revision': 1})
        with self.assertRaisesRegex(ValueError, '^incompatible_format$'):
            self.radio.desk.post('material_add', {
                'clip': 'partial', 'format': {**FORMAT, 'channels': 2}, 'audio_b64': encoded(pcm([10, 11])),
            })
        self.assertEqual(self.radio.add('partial', [10, 11]), {'clip': 'partial', 'revision': 1, 'frames': 2})

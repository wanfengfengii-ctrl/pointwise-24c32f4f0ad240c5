import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from material.library import MaterialLibrary
from tests.test_broadcast import BEAT_NS, FORMAT, HeldCandidate, Radio, RadioCase, encoded, pcm, scenario
from air.stream import PortUnavailable
import base64
import struct


def first_sample(receipt):
    return struct.unpack_from('<h', base64.b64decode(receipt['audio_b64']))[0]


class CustodyTest(RadioCase, unittest.TestCase):
    def open_hot(self, values, hot_frames, session='show', empty=0):
        revision = self.radio.add('voice', values)['revision']
        rundown = [{'clip': 'voice', 'revision': revision, 'offset': 0, 'count': len(values)}]
        if empty:
            rundown.append({'empty': empty})
        return self.radio.desk.post('session_open', {
            'session': session, 'hot_frames': hot_frames, 'rundown': rundown,
        })

    def air_audio_frames(self, session='show'):
        with sqlite3.connect(self.radio.directory / 'air.sqlite') as db:
            return [row[0] for row in db.execute(
                "SELECT frame FROM deliveries WHERE session = ? AND instr(receipt, '\"audio_b64\"') > 0 "
                'ORDER BY frame', (session,))]

    def test_bounded_air_keeps_latest_frames(self):
        program = self.open_hot([11, 22, 33, 44], 3, session='sample')
        self.radio.now = program['opened_ns'] + 4 * BEAT_NS
        for frame in range(1, 5):
            self.radio.send(frame, session='sample')
        self.assertEqual(self.air_audio_frames('sample'), [2, 3, 4])
        with patch.object(MaterialLibrary, 'read_frame', side_effect=ValueError('source_unavailable')):
            history = self.radio.history('sample')
            self.assertEqual([(row['frame'], first_sample(row)) for row in history],
                             [(1, 11), (2, 22), (3, 33), (4, 44)])
            self.assertEqual(self.radio.send(1, session='sample'), history[0])
            report = self.radio.desk.post('session_close', {'session': 'sample'})
        self.assertEqual(report['state'], 'closed')
        self.assertEqual(report['coverage'], {'planned': 4, 'delivered': 4, 'missing': []})
        scenario('V9', {'hot_frames': 3, 'frames': 4}, [2, 3, 4], self.air_audio_frames('sample'),
                 [(1, 11), (4, 44)], [(history[0]['frame'], first_sample(history[0])),
                                      (history[3]['frame'], first_sample(history[3]))],
                 ['air/ledger.py', 'air/playout.py', 'desk/custody.py', 'air/history.py'],
                 'Only the newest three frame payloads survive in the air library; the console still returns every first receipt.')

    def test_mixed_kinds_survive_bounded_air(self):
        values = [0, 22, 33, 44]
        revision = self.radio.add('voice', values)['revision']
        program = self.radio.desk.post('session_open', {
            'session': 'sample', 'hot_frames': 2,
            'rundown': [{'clip': 'voice', 'revision': revision, 'offset': 0, 'count': 4},
                        {'empty': 1}],
        })
        self.radio.now = program['opened_ns'] + 5 * BEAT_NS
        self.radio.redact(2, 2, session='sample')
        for frame in range(1, 6):
            self.radio.send(frame, session='sample')
        late = self.radio.redact(1, 5, operation='after', session='sample')
        self.assertEqual(late['frames'], [
            {'frame': 1, 'classification': 'sent_original'},
            {'frame': 2, 'classification': 'sent_silence'},
            {'frame': 3, 'classification': 'sent_original'},
            {'frame': 4, 'classification': 'sent_original'},
            {'frame': 5, 'classification': 'sent_silence'},
        ])
        with patch.object(MaterialLibrary, 'read_frame', side_effect=ValueError('source_unavailable')):
            report = self.radio.desk.post('session_close', {'session': 'sample'})
        self.assertEqual([row['actual_kind'] for row in report['rows']],
                         ['original', 'redacted', 'original', 'original', 'empty'])
        self.assertEqual(report['rows'][0]['source'], {'clip': 'voice', 'revision': 1, 'offset': 0})
        self.assertIsNone(report['rows'][4]['source'])

    def test_custody_loss_returns_503_and_incomplete(self):
        program = self.open_hot([11, 22, 33, 44], 3, session='sample')
        self.radio.now = program['opened_ns'] + 4 * BEAT_NS
        for frame in (1, 2, 3):
            self.radio.send(frame, session='sample')
        original = self.radio.to_desk.forward

        def block(path, data):
            if path == 'internal_custody':
                return False, None
            return original(path, data)

        self.radio.to_desk.forward = block
        with self.assertRaises(PortUnavailable):
            self.radio.send(4, session='sample')
        self.radio.to_desk.forward = original
        with self.assertRaisesRegex(ValueError, '^frame_not_found$'):
            self.radio.air.post('frame_receipt', {'session': 'sample', 'frame': 4})
        self.assertEqual(self.radio.desk.post('session_close', {'session': 'sample'})['state'], 'incomplete')
        self.assertEqual([row['frame'] for row in self.radio.history('sample')], [1, 2, 3])
        recovered = self.radio.send(4, session='sample')
        self.assertEqual((recovered['frame'], recovered['operation']), (4, 'send-4'))
        self.assertEqual(self.radio.desk.post('session_close', {'session': 'sample'})['state'], 'closed')

    def test_same_bytes_other_session_cannot_fill(self):
        revision = self.radio.add('voice', [11])['revision']
        first = self.radio.desk.post('session_open', {
            'session': 'a', 'hot_frames': 1, 'rundown': [{'clip': 'voice', 'revision': revision, 'offset': 0, 'count': 1}],
        })
        self.radio.now = first['opened_ns'] + BEAT_NS
        self.radio.send(1, session='a')
        second = self.radio.desk.post('session_open', {
            'session': 'b', 'hot_frames': 1, 'rundown': [{'clip': 'voice', 'revision': revision, 'offset': 0, 'count': 1}],
        })
        self.radio.now = second['opened_ns'] + BEAT_NS
        self.radio.send(1, session='b')
        with sqlite3.connect(self.radio.directory / 'desk.sqlite') as db:
            db.execute("DELETE FROM custody WHERE session = 'b'")
        with sqlite3.connect(self.radio.directory / 'air.sqlite') as db:
            import json
            stored = db.execute("SELECT receipt FROM deliveries WHERE session = 'b' AND frame = 1").fetchone()[0]
            metadata = json.loads(stored)
            metadata.pop('audio_b64', None)
            db.execute("UPDATE deliveries SET receipt = ? WHERE session = 'b' AND frame = 1", (json.dumps(metadata),))
        with self.assertRaises(PortUnavailable):
            self.radio.air.post('frame_receipt', {'session': 'b', 'frame': 1})
        self.assertEqual(self.radio.desk.post('session_close', {'session': 'b'})['state'], 'incomplete')
        self.assertEqual(self.radio.desk.post('session_close', {'session': 'a'})['state'], 'closed')

    def test_invalid_hot_frames_keeps_session_free(self):
        revision = self.radio.add('voice', [1, 2])['revision']
        rundown = [{'clip': 'voice', 'revision': revision, 'offset': 0, 'count': 2}]
        for bad in (0, -1, True, 1.5, '3', None, []):
            with self.subTest(hot_frames=bad):
                with self.assertRaisesRegex(ValueError, '^invalid_request$'):
                    self.radio.desk.post('session_open', {
                        'session': 'same', 'hot_frames': bad, 'rundown': rundown,
                    })
        self.assertEqual(self.radio.desk.post('session_open', {
            'session': 'same', 'hot_frames': 1, 'rundown': rundown,
        })['frame_count'], 2)

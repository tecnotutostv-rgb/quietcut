"""Tests for acoustic word boundaries, cores, bodies, and sequence clip mapping."""
import unittest

import numpy as np

import silences as S
import words as W

T = S.TICKS_PER_SECOND
FRAME = 4237833600


def q(x):
    return (round(x * T) // FRAME) * FRAME


class WordAcousticsTests(unittest.TestCase):
    def test_pause_and_cut_point(self):
        env = np.full(300, -12.0, dtype=np.float32)
        env[140:180] = -50.0
        res = W.analyze_word_acoustics(env, 0.0, [(1.0, 1.50), (1.50, 2.2)], 0.0, 3.0)
        pause, early, late, _n0, _n1 = res[1][:5]
        self.assertGreaterEqual(pause, 0.06)
        self.assertTrue(1.40 <= early < 1.80, early)
        self.assertTrue(1.40 <= late < 1.80, late)

    def test_core_excludes_stretched_pause(self):
        env = np.full(300, -60.0, dtype=np.float32)
        env[100:130] = -35.0
        a, b = W.word_core(env, 0.0, 0.95, 1.80, 0.0, 3.0)
        self.assertAlmostEqual(a, 1.00, delta=0.011)
        self.assertAlmostEqual(b, 1.30, delta=0.011)

    def test_core_does_not_bridge_long_pause_inside_word(self):
        env = np.full(300, -45.0, dtype=np.float32)
        env[100:112] = -10.0
        env[152:175] = -12.0
        a, b = W.word_core(env, 0.0, 1.0, 1.8, 0.0, 3.0)
        self.assertTrue(b <= 1.13 or a >= 1.50, (a, b))

    def test_cut_point_does_not_enter_previous_word_stop_consonant(self):
        env = np.full(300, -25.0, dtype=np.float32)
        env[100:126] = -10.0
        env[126:136] = -40.0
        env[136:144] = -9.0
        res = W.analyze_word_acoustics(env, 0.0, [(1.0, 1.44), (1.44, 1.70)], 0.0, 3.0)
        _p, early, late, _n0, _n1 = res[1][:5]
        self.assertGreaterEqual(late, 1.43)
        self.assertGreaterEqual(early, 1.43)

    def test_body_protects_soft_trailing_syllables(self):
        env = np.full(300, -70.0, dtype=np.float32)
        env[100:120] = -21.0
        env[120:145] = -40.0
        env[145:149] = -58.0
        env[149:155] = -22.0
        env[155:160] = -45.0
        env[190:220] = -40.0
        res = W.analyze_word_acoustics(env, 0.0, [(1.0, 1.50)], 0.0, 3.0)
        n0, n1, c0, c1 = res[0][3:]
        self.assertLess(n1, 1.25)
        self.assertAlmostEqual(c0, 1.00, delta=0.011)
        self.assertAlmostEqual(c1, 1.60, delta=0.011)

    def test_body_does_not_cross_real_pause(self):
        env = np.full(300, -70.0, dtype=np.float32)
        env[100:112] = -10.0
        env[152:175] = -12.0
        c0, c1 = W.analyze_word_acoustics(env, 0.0, [(1.0, 1.8)], 0.0, 3.0)[0][5:]
        self.assertTrue(c1 <= 1.131 or c0 >= 1.50, (c0, c1))

    def test_continuous_speech_has_no_pause(self):
        env = np.full(300, -12.0, dtype=np.float32)
        self.assertLess(W.analyze_word_acoustics(env, 0.0, [(1.0, 1.5), (1.5, 2.2)], 0.0, 3.0)[1][0], 0.06)


class SequenceMappingTests(unittest.TestCase):
    def test_words_distributed_across_split_clips_single_transcription(self):
        clips = [
            {"id": "a0-0", "type": "audio", "track": 0, "file": "x.mp4", "name": "x",
             "start": q(0), "end": q(2), "inPoint": q(0), "speed": 1},
            {"id": "a0-1", "type": "audio", "track": 0, "file": "x.mp4", "name": "x",
             "start": q(2), "end": q(4), "inPoint": q(5), "speed": 1},
        ]
        calls = []

        def transcriber(file_path, start_s, duration_s):
            calls.append(file_path)
            return [
                {"text": "a", "start": 0.5, "end": 0.8},
                {"text": "b", "start": 3.0, "end": 3.3},
                {"text": "c", "start": 5.5, "end": 5.9},
            ], False

        words, _stats = W.sequence_words(clips, transcriber)
        self.assertEqual(len(calls), 1)
        self.assertEqual([w["text"] for w in words], ["a", "c"])
        self.assertAlmostEqual(words[1]["start"] / T, 2.5, delta=0.02)


class ClipEdgeBoundaryTests(unittest.TestCase):
    def test_first_word_near_clip_edge_snaps_to_edge(self):
        clips = [
            {"id": "a0-0", "type": "audio", "track": 0, "file": "x.mp4", "start": q(0), "end": q(2),
             "inPoint": q(0), "speed": 1},
            {"id": "a0-1", "type": "audio", "track": 0, "file": "x.mp4", "start": q(2), "end": q(4),
             "inPoint": q(5), "speed": 1},
        ]
        words = [
            {"text": "mean?", "start": 1.2, "end": 1.9},
            {"text": "That", "start": 5.0, "end": 5.08},
            {"text": "if", "start": 5.18, "end": 5.3},
        ]
        env = np.full(800, -15.0, dtype=np.float32)
        env[509:515] = -40.0
        mapped, _ = W.sequence_words(
            clips,
            transcriber=lambda f, s, d: (words, True),
            envelope_fn=lambda f, s, d: env[int(s * 100):int((s + d) * 100)],
        )
        that_w = [w for w in mapped if w["text"] == "That"][0]
        self.assertEqual(that_w["lateSilence"], q(2))
        self.assertEqual(that_w["earlySilence"], q(2))


if __name__ == "__main__":
    unittest.main()

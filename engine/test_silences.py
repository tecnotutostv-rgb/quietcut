"""Unit and FFmpeg integration tests for QuietCut silence planner.

Run from repository root:
    python -m unittest discover -s engine -v
"""

import os
import subprocess
import tempfile
import unittest

import silences as S

T = S.TICKS_PER_SECOND
FRAME = 4237833600  # 59.94 fps


def sec(x):
    return round(x * T)


class IntervalTests(unittest.TestCase):
    def test_merge(self):
        self.assertEqual(S.merge_intervals([(5, 7), (1, 3), (2, 4), (7, 8)]), [(1, 4), (5, 8)])

    def test_complement(self):
        self.assertEqual(S.complement_intervals([(2, 3), (5, 6)], 0, 10), [(0, 2), (3, 5), (6, 10)])
        self.assertEqual(S.complement_intervals([(0, 10)], 0, 10), [])

    def test_intersect(self):
        self.assertEqual(S.intersect_intervals([(0, 5), (8, 12)], [(3, 9)]), [(3, 5), (8, 9)])


class SpeechSpanTests(unittest.TestCase):
    P = {"minSilence": 0.5, "minSpeech": 0.2, "padBefore": 0.1, "padAfter": 0.15, "thresholdDb": -35}

    def spans(self, speech_s, end_s=20, coverage=None, **overrides):
        p = dict(self.P, **overrides)
        cov = coverage or [(0, sec(end_s))]
        speech = [(sec(a), sec(b)) for a, b in speech_s]
        return S.build_speech_spans(speech, cov, sec(end_s), FRAME, p)

    def test_short_silence_is_bridged(self):
        self.assertEqual(len(self.spans([(1, 2), (2.3, 4)])), 1)

    def test_long_silence_is_cut(self):
        self.assertEqual(len(self.spans([(1, 2), (3, 4)])), 2)

    def test_short_speech_blip_is_discarded(self):
        self.assertEqual(len(self.spans([(1, 3), (6, 6.1)])), 1)

    def test_padding_and_frame_alignment(self):
        (a, b), = self.spans([(1, 2)])
        self.assertEqual(a % FRAME, 0)
        self.assertEqual(b % FRAME, 0)
        self.assertLessEqual(a, sec(0.9))
        self.assertGreaterEqual(b, sec(2.15))
        self.assertLess(sec(0.9) - a, FRAME)
        self.assertLess(b - sec(2.15), FRAME)

    def test_padding_clamped_to_media_coverage(self):
        (a, b), = self.spans([(1, 2)], coverage=[(0, sec(2))])
        self.assertEqual(b, sec(2))


class PlanCutsTests(unittest.TestCase):
    def payload(self, clips, end_s):
        return {
            "ticksPerFrame": str(FRAME),
            "sequenceEnd": str(sec(end_s)),
            "analysisTracks": [0],
            "videoTracks": 3,
            "audioTracks": 3,
            "params": {"minSilence": 0.5, "minSpeech": 0.2, "padBefore": 0, "padAfter": 0},
            "clips": clips,
        }

    def clip(self, id_, type_, start_s, end_s, in_s, file="a.mp4", track=0):
        q = lambda x: (sec(x) // FRAME) * FRAME  # noqa: E731
        return {
            "id": id_, "type": type_, "track": track, "file": file,
            "start": str(q(start_s)), "end": str(q(end_s)), "inPoint": str(q(in_s)), "speed": 1,
        }

    def test_saved_cuts_are_preserved(self):
        clips = [self.clip("v1", "video", 0, 10, 0), self.clip("a1", "audio", 0, 10, 0)]
        detector = lambda a, u: [(sec(1), sec(3)), (sec(6), sec(9))]  # noqa: E731
        without = S.plan_cuts(self.payload(clips, 10), detector=detector)
        gap = next([int(a), int(b)] for a, b in without["silences"] if int(a) <= sec(4) < int(b))
        with_saved = S.plan_cuts(dict(self.payload(clips, 10), saved=[[str(gap[0]), str(gap[1])]]), detector=detector)
        self.assertEqual(with_saved["summary"]["cuts"], without["summary"]["cuts"] - 1)
        self.assertEqual(with_saved["summary"]["saved"], 1)
        self.assertFalse(any(int(a) <= sec(4) < int(b) for a, b in with_saved["silences"]))
        self.assertAlmostEqual(
            with_saved["summary"]["newDuration"] - without["summary"]["newDuration"],
            (gap[1] - gap[0]) / S.TICKS_PER_SECOND,
            places=2,
        )

    def test_paired_clips_and_contiguous_destinations(self):
        clips = [
            self.clip("v1", "video", 0, 10, 5), self.clip("a1", "audio", 0, 10, 5),
            self.clip("v2", "video", 15, 20, 0, "b.mp4"), self.clip("a2", "audio", 15, 20, 0, "b.mp4"),
        ]

        def detector(analysis, _threshold):
            return [(sec(1), sec(3)), (sec(6), sec(9)), (int(analysis[1]["start"]), int(analysis[1]["end"]))]

        r = S.plan_cuts(self.payload(clips, 20), detector=detector)
        self.assertTrue(r["ok"])
        for g in r["placements"]:
            self.assertIsNotNone(g["videoClip"])
            self.assertIsNotNone(g["audioClip"])
        cursor = 0
        for g in r["placements"]:
            self.assertEqual(int(g["dest"]), cursor)
            cursor += int(g["outPoint"]) - int(g["inPoint"])
        first = r["placements"][0]
        self.assertAlmostEqual(int(first["inPoint"]) / T, 6 - 1 / 59.94, delta=1 / 59.94)
        self.assertAlmostEqual(r["summary"]["newDuration"], 2 + 3 + 5, delta=0.05)

    def test_quiet_word_protected_by_whisper(self):
        clips = [self.clip("v1", "video", 0, 6, 0), self.clip("a1", "audio", 0, 6, 0)]
        detector = lambda a, u: [(sec(0), sec(2)), (sec(3), sec(5))]  # noqa: E731
        word = [(sec(2.4), sec(2.6))]
        words_fn = lambda _an: ([{"coreStart": a, "coreEnd": b} for a, b in word], {})  # noqa: E731
        without = S.plan_cuts(self.payload(clips, 6), detector=detector)
        with_prot = S.plan_cuts(dict(self.payload(clips, 6), protectWords=True), detector=detector, words_fn=words_fn)
        covers = lambda r: any(int(a) <= sec(2.45) and int(b) >= sec(2.55) for a, b in r["speechSpans"])  # noqa: E731
        self.assertFalse(covers(without))
        self.assertTrue(covers(with_prot))
        self.assertEqual(with_prot["summary"]["rescuedWords"], 1)

    def test_scope_single_clip_leaves_outside_untouched(self):
        clips = [
            self.clip("v1", "video", 0, 10, 5), self.clip("a1", "audio", 0, 10, 5),
            self.clip("v2", "video", 10, 20, 0, "b.mp4"), self.clip("a2", "audio", 10, 20, 0, "b.mp4"),
        ]
        seen = []

        def detector(analysis, _threshold):
            seen.extend((c["file"], int(c["start"]), int(c["end"])) for c in analysis)
            return [(sec(12), sec(14)), (sec(17), sec(19))]

        q = lambda x: (sec(x) // FRAME) * FRAME  # noqa: E731
        data = dict(self.payload(clips, 20), scope=[[str(q(10)), str(sec(20))]])
        r = S.plan_cuts(data, detector=detector)
        self.assertEqual([v[0] for v in seen], ["b.mp4"])
        spans = [(int(a) / T, int(b) / T) for a, b in r["speechSpans"]]
        self.assertAlmostEqual(spans[0][0], 0, delta=0.001)
        self.assertAlmostEqual(spans[0][1], 10, delta=0.02)
        self.assertEqual(len(spans), 3)
        self.assertAlmostEqual(r["summary"]["newDuration"], 10 + 2 + 2, delta=0.1)
        self.assertTrue(all(int(a) >= q(10) for a, _b in r["silences"]))

    def test_scope_in_out_slices_clip(self):
        clips = [self.clip("v1", "video", 0, 10, 5), self.clip("a1", "audio", 0, 10, 5)]
        q = lambda x: (sec(x) // FRAME) * FRAME  # noqa: E731
        data = dict(self.payload(clips, 10), scope=[[str(q(4)), str(q(8))]])
        _c, _f, _clips, analysis, _nv, _na = S.prepare_sequence(data)
        self.assertEqual(len(analysis), 1)
        self.assertEqual((analysis[0]["start"], analysis[0]["end"]), (q(4), q(8)))
        self.assertEqual(analysis[0]["inPoint"], q(5) + q(4))
        r = S.plan_cuts(data, detector=lambda a, u: [(sec(5), sec(6))])
        self.assertAlmostEqual(r["summary"]["newDuration"], 4 + 1 + 2, delta=0.1)
        with self.assertRaises(S.AnalysisError):
            S.prepare_sequence(dict(self.payload(clips, 20), scope=[[str(q(12)), str(q(15))]]))

    def test_rejects_non_unit_speed(self):
        clips = [self.clip("v1", "video", 0, 10, 0), self.clip("a1", "audio", 0, 10, 0)]
        clips[0]["speed"] = 2
        with self.assertRaises(S.AnalysisError):
            S.plan_cuts(self.payload(clips, 10), detector=lambda a, u: [])


@unittest.skipUnless(S.ffmpeg_path(), "FFmpeg unavailable")
class FFmpegIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.file = os.path.join(cls.dir.name, "test.mp4")
        subprocess.run([
            S.ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=gray:s=320x240:r=30000/1001:d=8",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=8:sample_rate=48000",
            "-af", "volume=enable='between(t,2,3.5)+between(t,4.5,4.8)':volume=0",
            "-c:v", "libx264", "-c:a", "aac", "-ac", "2", "-shortest", cls.file,
        ], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def test_full_file(self):
        s = S.detect_silences(self.file, 0, 8, -35)
        self.assertEqual(len(s), 2)
        self.assertAlmostEqual(s[0][0], 2.0, delta=0.05)
        self.assertAlmostEqual(s[0][1], 3.5, delta=0.05)

    def test_span_with_in_point(self):
        s = S.detect_silences(self.file, 1, 6, -35)
        self.assertAlmostEqual(s[0][0], 1.0, delta=0.05)

    def test_silence_until_end(self):
        s = S.detect_silences(self.file, 1.5, 1.5, -35)
        self.assertAlmostEqual(s[-1][1], 1.5, delta=0.01)

    def test_missing_file(self):
        with self.assertRaises(S.AnalysisError):
            S.detect_silences(os.path.join(self.dir.name, "missing.mp4"), 0, 1, -35)


class SingleScanPerFileTests(unittest.TestCase):
    SILENCES = [(0.0, 1.0), (2.0, 2.5), (4.0, 4.5), (6.5, 6.90625), (7.0, 9.0)]

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.file = os.path.join(self.dir.name, "a.wav")
        with open(self.file, "wb") as f:
            f.write(b"x")
        S._scanned_spans.clear()
        self.calls = []

    def tearDown(self):
        S._scanned_spans.clear()
        self.dir.cleanup()

    def detector(self, file_path, start_s, duration_s, threshold_db):
        self.calls.append((start_s, duration_s))
        out = []
        for a, b in self.SILENCES:
            x, y = max(a, start_s), min(b, start_s + duration_s)
            if y - x >= S.FFMPEG_SILENCE_S:
                out.append((x - start_s, y - start_s))
        return out

    def make_clips(self, spans):
        clips, cursor = [], 0
        for k, (a, b) in enumerate(spans):
            clips.append({
                "id": f"a0-{k}", "type": "audio", "track": 0, "file": self.file, "name": "a",
                "start": cursor, "end": cursor + sec(b - a), "inPoint": sec(a), "speed": 1.0,
            })
            cursor += sec(b - a)
        return clips

    def clip_by_clip(self, clips):
        speech = []
        for c in clips:
            e0, dur = c["inPoint"] / T, (c["end"] - c["start"]) / T
            sil = self.detector(self.file, e0, dur, -27)
            speech += [(c["start"] + round(a * T), c["start"] + round(b * T)) for a, b in S.complement_intervals(sil, 0.0, dur)]
        return speech

    def test_nearby_clips_scanned_once_with_identical_output(self):
        clips = self.make_clips([(0.5, 2.25), (2.25, 4.25), (4.25, 6.5), (6.875, 8.0)])
        expected = self.clip_by_clip(clips)
        self.calls.clear()
        speech = S.analyze_speech(clips, -27, detector=self.detector)
        self.assertEqual(self.calls, [(0.5, 7.5)])
        self.assertEqual(sorted(speech), sorted(expected))
        S.analyze_speech(clips, -27, detector=self.detector)
        self.assertEqual(len(self.calls), 1)

    def test_reuses_previously_scanned_full_file(self):
        S.analyze_speech(self.make_clips([(0.0, 9.0)]), -27, detector=self.detector)
        self.calls.clear()
        clips = self.make_clips([(1.0, 2.0), (2.5, 4.0), (4.5, 7.0)])
        speech = S.analyze_speech(clips, -27, detector=self.detector)
        self.assertEqual(self.calls, [])
        self.assertEqual(sorted(speech), sorted(self.clip_by_clip(clips)))
        self.calls.clear()
        S.analyze_speech(clips, -30, detector=self.detector)
        self.assertEqual(self.calls, [(1.0, 6.0)])

    def test_distant_clips_scanned_separately(self):
        self.SILENCES = [(0.0, 1.0), (500.0, 501.0)]
        clips = self.make_clips([(0.5, 2.0), (300.0, 302.0), (499.0, 502.0)])
        S.analyze_speech(clips, -27, detector=self.detector)
        self.assertEqual(sorted(self.calls), [(0.5, 1.5), (300.0, 2.0), (499.0, 3.0)])

    def test_silence_to_clip_edge_leaves_no_microsecond_sliver(self):
        self.SILENCES = [(1.5, 2.0 - 0.000008)]
        speech = S.analyze_speech(self.make_clips([(1.0, 2.0)]), -27, detector=self.detector)
        self.assertEqual(speech, [(0, sec(0.5))])


class TightCutTests(unittest.TestCase):
    def edge(self, total, low=None, db=None, core=None, is_onset=True):
        import numpy as np

        total = np.array(total, dtype=np.float32)
        low = np.array(low if low is not None else [v if v > -10 else -60 for v in total], dtype=np.float32)
        return S.voice_edge(
            total, low, db or S.TIGHT_CUT["onset_db"], S.TIGHT_CUT["low_band_db"], S.TIGHT_CUT["gap_s"], core, is_onset=is_onset
        )

    def test_breath_before_voice_is_trimmed(self):
        self.assertEqual(self.edge([-25] * 8 + [-40] * 8 + [0] * 60), 15.5)
        self.assertEqual(self.edge([-25] * 8 + [-40] * 8 + [0] * 60, is_onset=False), 16)

    def test_soft_voiced_syllable_is_kept(self):
        total = [-22] * 8 + [-27] * 5 + [0] * 60
        low = [-18] * 8 + [-30] * 5 + [0] * 60
        self.assertEqual(self.edge(total, low), -0.5)

    def test_mouth_click_before_word_is_removed(self):
        self.assertEqual(self.edge([-24] * 6 + [-40] * 8 + [-16] + [-26] * 3 + [0] * 60), 17.5)
        self.assertEqual(self.edge([-60] * 5 + [-16] * 2 + [-40] * 3 + [0] * 60), 9.5)

    def test_short_voice_ramp_snaps_to_strong_onset(self):
        self.assertEqual(self.edge([-60] * 5 + [-16] * 2 + [0] * 60), 6.5)

    def test_sustained_soft_consonant_is_kept(self):
        self.assertEqual(self.edge([-60] * 5 + [-15] * 4 + [0] * 60), 4.5)

    def test_word_starting_with_fricative_s(self):
        total = [-28, -26, -24, -23, -22, -21, -20, -19] + [0] * 60
        self.assertGreater(self.edge(total), 3)
        self.assertEqual(self.edge(total, db=S.TIGHT_CUT["fricative_db"]), -0.5)

    def test_quiet_first_word_is_not_clipped(self):
        self.assertEqual(self.edge([-20] * 30 + [0] * 70, [-20] * 30 + [0] * 70, core=(0, 20)), -0.5)

    def test_whisper_core_protects_soft_onset(self):
        self.assertEqual(self.edge([-60] * 3 + [-16] * 2 + [0] * 60, core=(3, 30)), 2.5)

    def test_distant_voice_leaves_edge_untouched(self):
        self.assertIsNone(self.edge([-30] * 50 + [0] * 100))

    def test_starts_with_fricative(self):
        for text in ("Sin", "¿Cinco", "funciona", "5", "chip", "gente", "Sí,", "$200", "She", "The", "Phone"):
            self.assertTrue(S.starts_with_fricative(text), text)
        for text in ("Y", "Hasta", "Para", "casa", "gato", "¿Qué", "Además,", ""):
            self.assertFalse(S.starts_with_fricative(text), text)

    def plan_tight(self, words_fn=None, **overrides):
        import numpy as np

        q = lambda x: (sec(x) // FRAME) * FRAME  # noqa: E731
        clips = [
            {"id": t[0] + "1", "type": t, "track": 0, "file": "a.mp4", "start": "0", "end": str(q(6)), "inPoint": "0", "speed": 1}
            for t in ("video", "audio")
        ]
        data = {
            "ticksPerFrame": str(FRAME), "sequenceEnd": str(q(6)), "analysisTracks": [0],
            "videoTracks": 1, "audioTracks": 1, "clips": clips,
            "params": {"minSilence": 0.2, "minSpeech": 0.1, "padBefore": 0, "padAfter": 0},
        }
        data.update(overrides)

        def envelope_fn(_file, _start_s, _duration_s):
            total = np.full(600, -60.0, dtype=np.float32)
            total[85:93] = -25
            total[100:300] = 0
            total[300:310] = -32
            return total, np.where(total > -10, total, -60).astype(np.float32)

        detector = lambda _analysis, _threshold: [(sec(0.85), sec(0.93)), (sec(1.0), sec(3.1))]  # noqa: E731
        (a, b), = S.plan_cuts(data, detector=detector, words_fn=words_fn, envelope_fn=envelope_fn)["speechSpans"]
        return int(a), int(b)

    def test_plan_with_tight_cut(self):
        a, b = self.plan_tight()
        self.assertEqual(a % FRAME, 0)
        self.assertEqual(b % FRAME, 0)
        self.assertGreaterEqual(a, sec(0.995))
        self.assertLess(a - sec(0.995), FRAME)
        self.assertGreaterEqual(b, sec(3.0))
        self.assertLess(b - sec(3.0), FRAME)

    def test_plan_without_tight_cut(self):
        a, b = self.plan_tight(tightCut=False)
        self.assertLessEqual(a, sec(0.85))
        self.assertGreaterEqual(b, sec(3.1))

    def test_plan_with_words_trims_cleanly(self):
        words_fn = lambda _an: ([{"text": "go", "coreStart": sec(1.0), "coreEnd": sec(3.0)}], {})  # noqa: E731
        a, b = self.plan_tight(words_fn, protectWords=True)
        self.assertGreaterEqual(a, sec(0.995))
        self.assertLess(a - sec(0.995), FRAME)
        self.assertLess(b - sec(3.0), FRAME)

    def test_never_trims_past_whisper_word(self):
        words_fn = lambda _an: (  # noqa: E731
            [{"text": "And", "coreStart": sec(0.85), "coreEnd": sec(0.93)},
             {"text": "go", "coreStart": sec(1.0), "coreEnd": sec(3.0)}],
            {},
        )
        a, _b = self.plan_tight(words_fn, protectWords=True)
        self.assertLess(a - sec(0.845), FRAME)

    def test_pad_before_adds_breathing_room(self):
        a, _b = self.plan_tight(params={"minSilence": 0.2, "minSpeech": 0.1, "padBefore": 0.03, "padAfter": 0})
        self.assertLessEqual(a, sec(0.985))
        self.assertGreaterEqual(a, sec(0.965))


class RestoreSequenceTests(unittest.TestCase):
    def test_restores_all_clips_at_original_positions(self):
        clips = [
            {"id": "v0-0", "type": "video", "track": 0, "file": "a.mp4", "name": "a", "start": str(2 * T),
             "end": str(10 * T), "inPoint": str(5 * T), "speed": 1},
            {"id": "a0-0", "type": "audio", "track": 0, "file": "a.mp4", "name": "a", "start": str(2 * T),
             "end": str(10 * T), "inPoint": str(5 * T), "speed": 1},
            {"id": "a1-0", "type": "audio", "track": 1, "file": "m.wav", "name": "m", "start": "0",
             "end": str(12 * T), "inPoint": "0", "speed": 1},
        ]
        r = S.restore_sequence({"sequenceEnd": str(12 * T), "clips": clips, "videoTracks": 1, "audioTracks": 2})
        by_file = {g["file"]: g for g in r["placements"]}
        self.assertEqual(len(r["placements"]), 2)
        self.assertEqual(by_file["a.mp4"]["dest"], str(2 * T))
        self.assertEqual(by_file["a.mp4"]["inPoint"], str(5 * T))
        self.assertEqual(by_file["a.mp4"]["outPoint"], str(13 * T))
        self.assertEqual(by_file["m.wav"]["audioTrack"], 1)


if __name__ == "__main__":
    unittest.main()

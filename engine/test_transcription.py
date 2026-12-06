"""Tests for span-anchored Whisper transcription and hallucination filtering."""
import sys
import types
import unittest

import numpy as np

import audio as A
import progress
import transcription as T


def make_peaks(*spans, dur=10.0, speech=-8.0, noise=-60.0):
    p = np.full(int(dur / A.ENVELOPE_WINDOW_S), noise, dtype=np.float32)
    for a, b in spans:
        p[int(a / A.ENVELOPE_WINDOW_S):int(b / A.ENVELOPE_WINDOW_S)] = speech
    return p


class SpeechChunksTests(unittest.TestCase):
    def test_two_phrases_with_pause_split_into_separate_chunks(self):
        chunks = T.speech_chunks(make_peaks((1.0, 3.3), (3.76, 5.6)), 10.0)
        self.assertEqual(len(chunks), 2)
        self.assertLessEqual(chunks[0][1], chunks[1][0])

    def test_long_span_splits_at_longest_pause(self):
        pieces = [(i * 2.0, i * 2.0 + 1.85) for i in range(20)]
        pieces[9] = (18.0, 19.5)
        chunks = T.speech_chunks(make_peaks(*pieces, dur=42.0), 42.0)
        self.assertTrue(all(b - a <= T.SPAN_MAX_S + 2 * T.SPAN_PAD_S for a, b in chunks))
        self.assertTrue(any(abs(b - 19.5) < T.SPAN_PAD_S + 0.01 for _a, b in chunks))

    def test_word_stretched_over_silence_is_trimmed(self):
        p = make_peaks((19.0, 19.7), dur=25.0)
        w = T.trim_words_to_sound([{"text": "word,", "start": 19.2, "end": 22.16}], p)[0]
        self.assertAlmostEqual(w["end"], 19.7, places=2)
        self.assertEqual(w["start"], 19.2)

    def test_short_consonant_margins_are_not_trimmed(self):
        p = make_peaks((1.05, 2.0))
        w = T.trim_words_to_sound([{"text": "yes", "start": 1.0, "end": 2.05}], p)[0]
        self.assertEqual((w["start"], w["end"]), (1.0, 2.05))


class ProgressTests(unittest.TestCase):
    def test_chunked_transcription_reports_fraction(self):
        samples = np.zeros(A.SAMPLE_RATE * 4, dtype=np.float32)
        samples[A.SAMPLE_RATE // 2:A.SAMPLE_RATE] = 0.5
        samples[A.SAMPLE_RATE * 2:A.SAMPLE_RATE * 3] = 0.5
        seen = []
        words = T._transcribe_by_spans(
            lambda m, chunk, is_chunk=False, language=None: [{"text": "hi", "start": 0.1, "end": 0.3}],
            None,
            samples,
            on_progress=seen.append,
        )
        self.assertEqual(len(words), 2)
        self.assertEqual(seen, [0.5, 1.0])

    def test_progress_module(self):
        progress.set_status("Transcribing", 0.25)
        self.assertEqual({k: progress.read()[k] for k in ("text", "fraction")}, {"text": "Transcribing", "fraction": 0.25})
        progress.clear()
        self.assertEqual(progress.read()["text"], "")
        self.assertIsNone(progress.read()["fraction"])


class HallucinationTests(unittest.TestCase):
    def test_filters_common_whisper_hallucinations(self):
        self.assertTrue(T.is_hallucination(["Gracias", "por", "ver", "el", "video."], [0.31, 0.05, 0.98, 0.97, 0.92]))
        self.assertTrue(T.is_hallucination(["Thank", "you", "for", "watching."], [0.2, 0.9, 0.9, 0.9]))
        self.assertTrue(T.is_hallucination(["Cough,", "Cough,", "Cough."], [0.16, 0.57, 0.93]))
        self.assertTrue(T.is_hallucination(["Verbatim", "transcription,", "hesitations,", "words"], [0.02, 0.03, 0.05, 0.08]))
        self.assertTrue(T.is_hallucination(["Yohut."], [0.21]))
        self.assertTrue(T.is_hallucination(["See", "you", "next", "time."], [0.01, 0.9, 0.98, 0.9]))
        self.assertTrue(T.is_hallucination(["Convert."], [0.49]))
        self.assertFalse(T.is_hallucination(["More", "information", "is", "in", "the", "description", "below"], [1.0] * 7))
        self.assertFalse(T.is_hallucination(["it", "will", "convert", "it", "automatically"], [1.0] * 5))

    def test_keeps_real_phrases(self):
        self.assertFalse(T.is_hallucination(["And", "look,", "all", "these", "features"], [0.87, 0.99, 1.0, 1.0, 1.0]))
        self.assertFalse(T.is_hallucination(["But"], [0.9]))
        self.assertFalse(T.is_hallucination(["Thanks", "to", "this", "feature", "you", "can", "edit", "faster"], [0.95] * 8))


class MlxBackendTests(unittest.TestCase):
    def setUp(self):
        self.received = {}
        fake = types.ModuleType("mlx_whisper")

        def transcribe(samples, **opts):
            self.received = opts
            return {
                "segments": [{
                    "words": [{"word": " But", "start": 0.1, "end": 0.2, "probability": 0.9}],
                    "no_speech_prob": 0.0,
                    "avg_logprob": -0.2,
                }]
            }

        fake.transcribe = transcribe
        self._prev = sys.modules.get("mlx_whisper")
        sys.modules["mlx_whisper"] = fake

    def tearDown(self):
        if self._prev is None:
            sys.modules.pop("mlx_whisper", None)
        else:
            sys.modules["mlx_whisper"] = self._prev

    def test_chunk_mode_disables_hallucination_silence_threshold(self):
        words = T._transcribe_mlx("repo", np.zeros(16000, dtype=np.float32), is_chunk=True)
        self.assertNotIn("hallucination_silence_threshold", self.received)
        self.assertEqual([w["text"] for w in words], ["But"])

    def test_full_file_mode_keeps_hallucination_silence_threshold(self):
        T._transcribe_mlx("repo", np.zeros(16000, dtype=np.float32), is_chunk=False, language="en")
        self.assertEqual(self.received.get("hallucination_silence_threshold"), 2.0)
        self.assertEqual(self.received.get("language"), "en")
        self.assertEqual(self.received.get("temperature"), T.TEMPERATURE)


if __name__ == "__main__":
    unittest.main()

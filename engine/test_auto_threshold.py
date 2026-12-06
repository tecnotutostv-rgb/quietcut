"""Tests for automatic silence threshold suggestion."""
import unittest

import auto_threshold as A
import silences as S

T = S.TICKS_PER_SECOND
FRAME = 4237833600


def q(x):
    return (round(x * T) // FRAME) * FRAME


def sec(x):
    return round(x * T)


class AutoThresholdTests(unittest.TestCase):
    def test_picks_highest_threshold_needing_minimal_word_protection(self):
        # 10 words of 0.3s separated by 0.7s noise at -45 dB: 7 loud (-12 dB), 3 quiet (-24 dB).
        levels = [-12, -12, -24, -12, -12, -24, -12, -12, -24, -12]
        words = [
            {"text": f"w{k}", "start": sec(0.5 + k), "end": sec(0.8 + k), "coreStart": sec(0.5 + k), "coreEnd": sec(0.8 + k)}
            for k in range(10)
        ]

        def detector(_analysis, threshold):
            return [(w["start"], w["end"]) for w, lvl in zip(words, levels) if lvl > threshold]

        clips = [{"id": "a0-0", "type": "audio", "track": 0, "file": "x.mp4", "start": "0", "end": str(q(11)),
                  "inPoint": "0", "speed": 1}]
        data = {
            "ticksPerFrame": str(FRAME),
            "sequenceEnd": str(q(11)),
            "analysisTracks": [0],
            "videoTracks": 0,
            "audioTracks": 1,
            "clips": clips,
            "params": {"minSilence": 0.1, "minSpeech": 0.1, "padBefore": 0.0, "padAfter": 0.06},
        }
        r = A.suggest_threshold(data, detector=detector, words_fn=lambda _an: (words, {}))
        self.assertEqual(r["threshold"], -25)
        self.assertEqual(r["rescuedWords"], 0)


if __name__ == "__main__":
    unittest.main()

"""Tests for waveform envelope assembly."""
import unittest

import numpy as np

import silences as S
import waveform as W

T = S.TICKS_PER_SECOND
FRAME = 4237833600


def q(x):
    return (round(x * T) // FRAME) * FRAME


class WaveformTests(unittest.TestCase):
    def test_places_clip_peaks_at_timeline_positions(self):
        peaks = np.full(1000, -60.0, dtype=np.float32)
        peaks[200:400] = -10.0
        clips = [{
            "id": "a0-0", "type": "audio", "track": 0, "file": "x.mp4",
            "start": str(q(5)), "end": str(q(11)), "inPoint": str(q(1)), "speed": 1,
        }]
        data = {
            "ticksPerFrame": str(FRAME), "sequenceEnd": str(q(12)), "analysisTracks": [0],
            "videoTracks": 0, "audioTracks": 1, "clips": clips,
        }
        r = W.sequence_waveform(data, peak_fn=lambda f, s, d: peaks[int(s * 100):int((s + d) * 100)])
        db = r["db"]
        step = r["step"]
        at = lambda s: db[int(s / step)]  # noqa: E731
        self.assertEqual(at(2.0), W.NO_AUDIO_DB)
        self.assertEqual(at(5.5), -60)
        self.assertEqual(at(6.5), -10)
        self.assertEqual(at(8.5), -60)
        self.assertEqual(at(11.5), W.NO_AUDIO_DB)


if __name__ == "__main__":
    unittest.main()

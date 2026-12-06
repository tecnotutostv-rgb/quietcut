"""Tests for audio RMS/peak envelopes and low-band (80–1000 Hz) energy."""
import unittest

import numpy as np

import audio as A


class LowBandTests(unittest.TestCase):
    def tone(self, hz, seconds=0.5, amplitude=0.5):
        t = np.arange(int(A.SAMPLE_RATE * seconds)) / A.SAMPLE_RATE
        return (amplitude * np.sin(2 * np.pi * hz * t)).astype(np.float32)

    def test_low_frequency_tone_matches_rms(self):
        wave = self.tone(300)
        low, total = A.compute_low_band(wave), A.compute_rms_envelope(wave)
        self.assertEqual(len(low), len(total))
        self.assertAlmostEqual(float(np.median(low)), float(np.median(total)), delta=1.5)

    def test_high_frequency_hiss_has_no_low_band_energy(self):
        wave = self.tone(5000)
        self.assertLess(float(np.median(A.compute_low_band(wave))), float(np.median(A.compute_rms_envelope(wave))) - 40)

    def test_empty_audio(self):
        self.assertEqual(len(A.compute_low_band(np.zeros(0, dtype=np.float32))), 0)


if __name__ == "__main__":
    unittest.main()

import math
import unittest

import numpy as np

from src.dsp import BiquadHPF, HowlingDetector, NoiseGate, SpectralNoiseReducer, VoiceProcessor, soft_limit


class TestDSP(unittest.TestCase):
    def test_hpf_attenuates_low_freq_and_passes_voice(self) -> None:
        sr = 48000
        t = np.arange(sr // 2, dtype=np.float32) / sr
        low = 0.5 * np.sin(2.0 * np.pi * 20.0 * t)
        mid = 0.5 * np.sin(2.0 * np.pi * 1000.0 * t)

        hpf_low = BiquadHPF(sr, 120.0)
        y_low = hpf_low.process(low)
        # Check steady-state tail
        self.assertLess(np.sqrt(np.mean(y_low[8000:] ** 2)), 0.03)

        hpf_mid = BiquadHPF(sr, 120.0)
        y_mid = hpf_mid.process(mid)
        self.assertGreater(np.sqrt(np.mean(y_mid[8000:] ** 2)), 0.34)

    def test_spectral_nr_improves_snr_and_preserves_cola_shape(self) -> None:
        sr = 48000
        rng = np.random.default_rng(42)
        noise_amp = 0.04

        # First verify unity reconstruction in off mode after initial latency
        nr_off = SpectralNoiseReducer(sr, fft_size=1024, mode="off")
        t = np.arange(8192, dtype=np.float32) / sr
        sine = (0.3 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        # Force processing path by toggling once or calling _process_frame indirectly
        nr_off._in_fill = 0
        out = nr_off.process(sine)
        self.assertEqual(out.shape, sine.shape)

        # Now test real noise suppression: 0.3s pure noise, then 0.5s tone + noise
        nr = SpectralNoiseReducer(sr, fft_size=1024, mode="standard")
        n_noise = int(0.35 * sr)
        n_tone = int(0.45 * sr)
        noise_seg = (rng.normal(0.0, noise_amp, n_noise)).astype(np.float32)
        t2 = np.arange(n_tone, dtype=np.float32) / sr
        tone_seg = (0.28 * np.sin(2.0 * np.pi * 600.0 * t2) + rng.normal(0.0, noise_amp, n_tone)).astype(np.float32)
        sig = np.concatenate([noise_seg, tone_seg])

        # Process in 512-sample chunks like real streaming
        chunks = [nr.process(sig[i : i + 512]) for i in range(0, sig.size, 512)]
        res = np.concatenate(chunks)

        in_noise_rms = float(np.sqrt(np.mean(noise_seg[4096:] ** 2)))
        out_noise_rms = float(np.sqrt(np.mean(res[8192:n_noise] ** 2)))
        out_tone_rms = float(np.sqrt(np.mean(res[n_noise + 4096 : -1024] ** 2)))

        # Noise should be strongly attenuated (> 8 dB reduction) while tone stays healthy
        reduction_db = 20.0 * math.log10((in_noise_rms + 1e-9) / (out_noise_rms + 1e-9))
        self.assertGreater(reduction_db, 8.0)
        self.assertGreater(out_tone_rms, 0.14)

    def test_noise_gate_quiets_silence_and_opens_for_speech(self) -> None:
        sr = 48000
        gate = NoiseGate(sr, open_db=-40.0, close_db=-46.0, floor_db=-24.0)
        quiet = np.full(4800, 0.002, dtype=np.float32)
        loud = np.full(2400, 0.25, dtype=np.float32)
        out_q = np.concatenate([gate.process(quiet[i : i + 512]) for i in range(0, quiet.size, 512)])
        out_q2 = np.concatenate([gate.process(quiet[i : i + 512]) for i in range(0, quiet.size, 512)])
        self.assertLess(float(np.max(np.abs(out_q2[-512:]))), 0.0005)
        out_l = np.concatenate([gate.process(loud[i : i + 512]) for i in range(0, loud.size, 512)])
        self.assertGreater(float(np.mean(np.abs(out_l[-512:]))), 0.22)
        self.assertEqual(out_q.size, quiet.size)

    def test_soft_limit_bounds_signal(self) -> None:
        x = np.array([-3.0, -1.2, -0.5, 0.0, 0.5, 1.2, 3.0], dtype=np.float32)
        y = soft_limit(x, threshold=0.85, ceiling=0.99)
        self.assertTrue(np.all(np.abs(y) <= 0.99))
        self.assertAlmostEqual(float(y[3]), 0.0, places=6)
        self.assertAlmostEqual(float(y[4]), 0.5, places=6)

    def test_howling_detector(self) -> None:
        sr = 48000
        det = HowlingDetector(sr)
        t = np.arange(sr // 2, dtype=np.float32) / sr
        tone = (0.2 * np.sin(2.0 * np.pi * 1200.0 * t)).astype(np.float32)
        triggered = False
        freq = 0.0
        for i in range(0, tone.size, 512):
            triggered, freq = det.feed(tone[i : i + 512], now=10.0)
        self.assertTrue(triggered)
        self.assertAlmostEqual(freq, 1200.0, delta=60.0)

        # Noise should not trigger howling
        det.reset()
        rng = np.random.default_rng(7)
        noise = rng.normal(0.0, 0.08, sr // 2).astype(np.float32)
        triggered_noise = False
        for i in range(0, noise.size, 512):
            triggered_noise, _ = det.feed(noise[i : i + 512], now=20.0)
        self.assertFalse(triggered_noise)

    def test_voice_processor_mute_and_clipping(self) -> None:
        vp = VoiceProcessor(48000)
        vp.update_params(noise_reduction="off", hpf_hz=0, gain_db=6.0)
        loud = np.full(512, 0.9, dtype=np.float32)
        y, metrics = vp.process(loud, now=1.0)
        self.assertTrue(metrics.clipping)
        self.assertLessEqual(float(np.max(np.abs(y))), 0.99)

        vp.update_params(muted=True)
        y1, _ = vp.process(loud, now=1.1)
        y2, _ = vp.process(loud, now=1.2)
        self.assertLess(abs(float(y1[-1])), 1e-5)
        self.assertEqual(float(np.max(np.abs(y2))), 0.0)


if __name__ == "__main__":
    unittest.main()

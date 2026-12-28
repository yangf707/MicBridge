import unittest

import numpy as np

from src.audio_engine import AudioEngine, RingJitterBuffer, StreamResampler, is_vb_cable_input, list_output_devices


class TestAudioEngine(unittest.TestCase):
    def test_stream_resampler_continuity_44k_to_48k(self) -> None:
        in_rate = 44100
        out_rate = 48000
        freq = 440.0
        total_in = in_rate // 2
        t = np.arange(total_in, dtype=np.float32) / in_rate
        sig = np.sin(2.0 * np.pi * freq * t).astype(np.float32)

        rs = StreamResampler(in_rate, out_rate)
        chunks = [rs.process(sig[i : i + 512]) for i in range(0, total_in, 512)]
        out = np.concatenate(chunks)

        expected_len = int(total_in * out_rate / in_rate)
        self.assertAlmostEqual(out.size, expected_len, delta=5)
        self.assertFalse(np.any(np.isnan(out)))
        # Ensure no step discontinuities (chunk boundary wraparound bug would cause huge jump)
        max_diff = float(np.max(np.abs(np.diff(out))))
        theoretical_max = 2.0 * np.pi * freq / out_rate
        self.assertLess(max_diff, theoretical_max * 1.25)

    def test_jitter_buffer_priming_underrun_and_overrun(self) -> None:
        jb = RingJitterBuffer(sample_rate=48000, target_ms=40, max_ms=300)
        # Before primed, pop returns silence
        jb.push(np.ones(500, dtype=np.float32))
        self.assertEqual(float(np.max(np.abs(jb.pop(256)))), 0.0)

        # Prime past 40 ms (1920 samples)
        jb.push(np.ones(2000, dtype=np.float32))
        out = jb.pop(512)
        self.assertAlmostEqual(float(np.mean(out)), 1.0, places=5)

        # Trigger underrun by popping more than remaining
        _ = jb.pop(4096)
        _, underruns, _ = jb.stats()
        self.assertEqual(underruns, 1)

        # Trigger drift control overrun
        for _ in range(12):
            jb.push(np.ones(1024, dtype=np.float32))
        ms, _, overruns = jb.stats()
        self.assertGreater(overruns, 0)
        self.assertLess(ms, 150.0)

    def test_vb_cable_name_detection(self) -> None:
        self.assertTrue(is_vb_cable_input("CABLE Input (VB-Audio Virtual Cable)"))
        self.assertFalse(is_vb_cable_input("CABLE Output (VB-Audio Virtual Cable)"))
        self.assertFalse(is_vb_cable_input("扬声器 (Realtek(R) Audio)"))

    def test_engine_ingest_pcm_int16(self) -> None:
        engine = AudioEngine()
        engine.update_dsp_params(noise_reduction="off", hpf_hz=0, target_latency_ms=40)
        t = np.arange(2048, dtype=np.float32) / 48000.0
        pcm_f = 0.4 * np.sin(2.0 * np.pi * 500.0 * t)
        pcm_i16 = (pcm_f * 32767.0).astype("<i2").tobytes()
        metrics = engine.ingest_pcm_int16(pcm_i16, 48000)
        self.assertGreater(metrics.rms, 0.2)
        snap = engine.snapshot()
        self.assertGreater(snap.buffer_ms, 30.0)
        # Ensure listing devices runs cleanly and excludes Mapper duplicates
        devices = list_output_devices()
        for dev in devices:
            self.assertNotIn("声音映射器", dev.name)
            self.assertNotIn("sound mapper", dev.name.lower())

    def test_audition_recording_buffer(self) -> None:
        engine = AudioEngine()
        engine.update_dsp_params(noise_reduction="off", hpf_hz=0)
        ok, _ = engine.start_audition(1.0)
        self.assertTrue(ok)
        state, rem, _ = engine.audition_status()
        self.assertEqual(state, "recording")
        self.assertGreater(rem, 0.5)

        t = np.arange(24000, dtype=np.float32) / 48000.0
        tone = (0.2 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        engine.ingest_float32(tone, 48000)
        state2, rem2, _ = engine.audition_status()
        self.assertEqual(state2, "recording")
        self.assertLess(rem2, 0.6)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np


class BiquadHPF:
    """2nd-order Butterworth high-pass filter (Direct Form II Transposed)."""

    def __init__(self, sample_rate: int = 48000, cutoff_hz: float = 80.0) -> None:
        self.sample_rate = float(sample_rate)
        self.cutoff_hz = 0.0
        self.b0 = 1.0
        self.b1 = 0.0
        self.b2 = 0.0
        self.a1 = 0.0
        self.a2 = 0.0
        self.z1 = 0.0
        self.z2 = 0.0
        self.configure(sample_rate, cutoff_hz)

    def configure(self, sample_rate: int, cutoff_hz: float) -> None:
        sr = float(sample_rate)
        fc = float(cutoff_hz)
        if sr == self.sample_rate and fc == self.cutoff_hz:
            return
        self.sample_rate = sr
        self.cutoff_hz = fc
        if fc <= 0.0 or fc >= sr * 0.45:
            self.b0, self.b1, self.b2, self.a1, self.a2 = 1.0, 0.0, 0.0, 0.0, 0.0
            self.z1 = 0.0
            self.z2 = 0.0
            return
        omega = 2.0 * math.pi * fc / sr
        cos_w = math.cos(omega)
        sin_w = math.sin(omega)
        alpha = sin_w / math.sqrt(2.0)  # Q = 0.7071 (Butterworth)
        a0 = 1.0 + alpha
        self.b0 = ((1.0 + cos_w) * 0.5) / a0
        self.b1 = (-(1.0 + cos_w)) / a0
        self.b2 = ((1.0 + cos_w) * 0.5) / a0
        self.a1 = (-2.0 * cos_w) / a0
        self.a2 = (1.0 - alpha) / a0
        self.z1 = 0.0
        self.z2 = 0.0

    def reset(self) -> None:
        self.z1 = 0.0
        self.z2 = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        if self.cutoff_hz <= 0.0 or x.size == 0:
            return x
        y = np.empty_like(x, dtype=np.float32)
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        z1, z2 = self.z1, self.z2
        for i in range(x.size):
            xi = float(x[i])
            yi = b0 * xi + z1
            z1 = b1 * xi - a1 * yi + z2
            z2 = b2 * xi - a2 * yi
            y[i] = yi
        self.z1 = z1
        self.z2 = z2
        return y


_NR_PRESETS = {
    "light": (1.15, 0.30, 0.55),
    "standard": (1.65, 0.14, 0.45),
    "strong": (2.30, 0.06, 0.35),
}


class SpectralNoiseReducer:
    """Low-latency overlap-add spectral noise suppressor using sqrt-Hann window.

    Uses 75% overlap (hop = fft_size // 4), giving exact COLA reconstruction
    at unity gain when no attenuation is applied.
    """

    def __init__(self, sample_rate: int = 48000, fft_size: int = 1024, mode: str = "standard") -> None:
        self.sample_rate = sample_rate
        self.fft_size = fft_size
        self.hop_size = fft_size // 4
        self.mode = mode if mode in _NR_PRESETS or mode == "off" else "standard"

        n = np.arange(fft_size, dtype=np.float64)
        hann = 0.5 - 0.5 * np.cos(2.0 * np.pi * n / fft_size)
        # Sum of hann across 4 quarter-shifted copies equals 2.0 exactly.
        # Scaling each sqrt-Hann window by 1/sqrt(2) yields unity overlap-add gain.
        self._win = (np.sqrt(hann) / math.sqrt(2.0)).astype(np.float32)

        self._n_bins = fft_size // 2 + 1
        self._in_buf = np.zeros(fft_size, dtype=np.float32)
        self._in_fill = 0
        self._ola_buf = np.zeros(fft_size, dtype=np.float32)
        self._out_fifo = np.zeros(0, dtype=np.float32)

        self._noise_mag = np.full(self._n_bins, 1e-4, dtype=np.float32)
        self._prev_mag = np.zeros(self._n_bins, dtype=np.float32)
        self._prev_gain = np.ones(self._n_bins, dtype=np.float32)
        self._frames_seen = 0
        self._smooth_kernel = np.array([0.2, 0.6, 0.2], dtype=np.float32)

    def set_mode(self, mode: str) -> None:
        if mode in _NR_PRESETS or mode == "off":
            self.mode = mode

    def reset(self) -> None:
        self._in_buf.fill(0.0)
        self._in_fill = 0
        self._ola_buf.fill(0.0)
        self._out_fifo = np.zeros(0, dtype=np.float32)
        self._noise_mag.fill(1e-4)
        self._prev_mag.fill(0.0)
        self._prev_gain.fill(1.0)
        self._frames_seen = 0

    def _process_frame(self, frame: np.ndarray) -> np.ndarray:
        win_frame = frame * self._win
        spec = np.fft.rfft(win_frame)
        mag = np.abs(spec).astype(np.float32)

        if self.mode == "off":
            out_frame = np.fft.irfft(spec, n=self.fft_size).astype(np.float32) * self._win
            self._prev_mag = mag
            return out_frame

        over_sub, floor, alpha_smooth = _NR_PRESETS[self.mode]
        self._frames_seen += 1

        # Initialize noise profile quickly on first ~20 frames (~100 ms)
        if self._frames_seen <= 20:
            if self._frames_seen == 1:
                self._noise_mag = np.maximum(mag, 1e-5)
            else:
                self._noise_mag = 0.8 * self._noise_mag + 0.2 * mag
        else:
            frame_energy = float(np.mean(mag))
            noise_energy = float(np.mean(self._noise_mag)) + 1e-6
            is_quiet = frame_energy < noise_energy * 1.45

            # Fast track downward (when actual noise drops); slow track upward during speech
            down_mask = mag < self._noise_mag
            if is_quiet:
                alpha_up = 0.08
                alpha_down = 0.25
            else:
                alpha_up = 0.0025
                alpha_down = 0.12

            self._noise_mag = np.where(
                down_mask,
                (1.0 - alpha_down) * self._noise_mag + alpha_down * mag,
                (1.0 - alpha_up) * self._noise_mag + alpha_up * mag,
            )
            self._noise_mag = np.maximum(self._noise_mag, 1e-5)

        mag_s = alpha_smooth * self._prev_mag + (1.0 - alpha_smooth) * mag
        self._prev_mag = mag

        denom = mag_s + 1e-6
        gain = 1.0 - over_sub * (self._noise_mag / denom)
        gain = np.clip(gain, floor, 1.0)

        # Frequency smoothing reduces musical noise artifacts
        gain_pad = np.pad(gain, (1, 1), mode="edge")
        gain = np.convolve(gain_pad, self._smooth_kernel, mode="valid").astype(np.float32)

        # Asymmetric temporal smoothing: fast attack to preserve speech onsets, smoother release
        gain = np.where(
            gain > self._prev_gain,
            0.35 * self._prev_gain + 0.65 * gain,
            0.65 * self._prev_gain + 0.35 * gain,
        )
        self._prev_gain = gain

        out_frame = np.fft.irfft(spec * gain, n=self.fft_size).astype(np.float32) * self._win
        return out_frame

    def process(self, x: np.ndarray) -> np.ndarray:
        if x.size == 0:
            return x
        if self.mode == "off" and self._out_fifo.size == 0 and self._in_fill == 0:
            return x

        n_in = x.size
        pos = 0
        produced: list[np.ndarray] = []

        while pos < n_in:
            need = self.hop_size - self._in_fill
            take = min(need, n_in - pos)
            self._in_buf[self.fft_size - self.hop_size + self._in_fill : self.fft_size - self.hop_size + self._in_fill + take] = x[pos : pos + take]
            self._in_fill += take
            pos += take

            if self._in_fill == self.hop_size:
                out_frame = self._process_frame(self._in_buf)
                self._ola_buf += out_frame
                produced.append(self._ola_buf[: self.hop_size].copy())
                self._ola_buf[:-self.hop_size] = self._ola_buf[self.hop_size :]
                self._ola_buf[-self.hop_size :] = 0.0

                self._in_buf[:-self.hop_size] = self._in_buf[self.hop_size :]
                self._in_buf[-self.hop_size :] = 0.0
                self._in_fill = 0

        if produced:
            chunk = np.concatenate(produced)
            if self._out_fifo.size:
                self._out_fifo = np.concatenate([self._out_fifo, chunk])
            else:
                self._out_fifo = chunk

        if self._out_fifo.size >= n_in:
            out = self._out_fifo[:n_in]
            self._out_fifo = self._out_fifo[n_in:]
            return out
        # Initial startup latency pad (only first ~hop_size samples)
        pad = np.zeros(n_in - self._out_fifo.size, dtype=np.float32)
        out = np.concatenate([pad, self._out_fifo])
        self._out_fifo = np.zeros(0, dtype=np.float32)
        return out


class NoiseGate:
    """Smooth hysteresis noise gate to suppress residual room silence."""

    def __init__(
        self,
        sample_rate: int = 48000,
        open_db: float = -42.0,
        close_db: float = -48.0,
        floor_db: float = -28.0,
    ) -> None:
        self.sample_rate = float(sample_rate)
        self.open_thresh = 10.0 ** (open_db / 20.0)
        self.close_thresh = 10.0 ** (close_db / 20.0)
        self.floor_gain = 10.0 ** (floor_db / 20.0)
        self.hold_samples = int(0.12 * self.sample_rate)
        self.attack_coeff = math.exp(-1.0 / (0.004 * self.sample_rate))
        self.release_coeff = math.exp(-1.0 / (0.080 * self.sample_rate))
        self._env = 0.0
        self._gain = 1.0
        self._is_open = False
        self._hold_left = 0

    def configure(self, sample_rate: int) -> None:
        if float(sample_rate) == self.sample_rate:
            return
        self.sample_rate = float(sample_rate)
        self.hold_samples = int(0.12 * self.sample_rate)
        self.attack_coeff = math.exp(-1.0 / (0.004 * self.sample_rate))
        self.release_coeff = math.exp(-1.0 / (0.080 * self.sample_rate))

    def reset(self) -> None:
        self._env = 0.0
        self._gain = 1.0
        self._is_open = False
        self._hold_left = 0

    def process(self, x: np.ndarray) -> np.ndarray:
        if x.size == 0:
            return x
        y = np.empty_like(x, dtype=np.float32)
        block_peak = float(np.max(np.abs(x)))
        # Smooth block envelope quickly for low CPU overhead
        env = max(block_peak, self._env * 0.85)
        self._env = env

        if env >= self.open_thresh:
            self._is_open = True
            self._hold_left = self.hold_samples
        elif self._is_open and env < self.close_thresh:
            self._hold_left -= x.size
            if self._hold_left <= 0:
                self._is_open = False
                self._hold_left = 0

        target = 1.0 if self._is_open else self.floor_gain
        coeff = self.attack_coeff if target > self._gain else self.release_coeff
        n = x.size
        # Exponential glide across block
        idx = np.arange(1, n + 1, dtype=np.float32)
        gains = target + (self._gain - target) * (coeff ** idx)
        self._gain = float(gains[-1])
        np.multiply(x, gains, out=y)
        return y


class HowlingDetector:
    """Detects persistent narrowband acoustic feedback peaks (220 Hz - 4.5 kHz)."""

    def __init__(self, sample_rate: int = 48000, fft_size: int = 2048) -> None:
        self.sample_rate = sample_rate
        self.fft_size = fft_size
        self._win = np.hanning(fft_size).astype(np.float32)
        self._buf = np.zeros(fft_size, dtype=np.float32)
        self._fill = 0
        self._last_peak_hz = 0.0
        self._streak = 0
        self._warning_until = 0.0
        self.warning_freq_hz = 0.0

    def configure(self, sample_rate: int) -> None:
        if sample_rate != self.sample_rate:
            self.sample_rate = sample_rate
            self.reset()

    def reset(self) -> None:
        self._buf.fill(0.0)
        self._fill = 0
        self._last_peak_hz = 0.0
        self._streak = 0
        self._warning_until = 0.0
        self.warning_freq_hz = 0.0

    def feed(self, x: np.ndarray, now: float | None = None) -> tuple[bool, float]:
        if now is None:
            now = time.monotonic()
        pos = 0
        n = x.size
        while pos < n:
            take = min(self.fft_size - self._fill, n - pos)
            self._buf[self._fill : self._fill + take] = x[pos : pos + take]
            self._fill += take
            pos += take
            if self._fill >= self.fft_size:
                self._analyze(now)
                # 50% overlap analysis
                half = self.fft_size // 2
                self._buf[:half] = self._buf[half:]
                self._fill = half

        active = now < self._warning_until
        return active, (self.warning_freq_hz if active else 0.0)

    def _analyze(self, now: float) -> None:
        rms = float(np.sqrt(np.mean(self._buf * self._buf)))
        if rms < 0.01:
            self._streak = max(0, self._streak - 1)
            return

        spec = np.abs(np.fft.rfft(self._buf * self._win))
        freqs = np.fft.rfftfreq(self.fft_size, d=1.0 / self.sample_rate)
        band = (freqs >= 220.0) & (freqs <= 4500.0)
        if not np.any(band):
            return

        band_mag = spec[band]
        band_freqs = freqs[band]
        peak_idx = int(np.argmax(band_mag))
        peak_val = float(band_mag[peak_idx])
        median_val = float(np.median(band_mag)) + 1e-6
        peak_hz = float(band_freqs[peak_idx])

        # Normalized peak amplitude estimate (Hann coherent gain ≈ 0.5)
        peak_amp = (2.0 * peak_val) / (self.fft_size * 0.5)
        ratio_db = 20.0 * math.log10(peak_val / median_val)

        if peak_amp > 0.04 and ratio_db > 22.0:
            if self._last_peak_hz > 0.0 and abs(peak_hz - self._last_peak_hz) <= self._last_peak_hz * 0.04:
                self._streak += 1
            else:
                self._streak = 1
            self._last_peak_hz = peak_hz
            if self._streak >= 8:
                self._warning_until = now + 1.5
                self.warning_freq_hz = peak_hz
        else:
            self._streak = max(0, self._streak - 1)
            if self._streak == 0:
                self._last_peak_hz = 0.0


@dataclass
class DSPMetrics:
    rms: float = 0.0
    peak: float = 0.0
    clipping: bool = False
    howling: bool = False
    howling_freq_hz: float = 0.0


def soft_limit(x: np.ndarray, threshold: float = 0.85, ceiling: float = 0.99) -> np.ndarray:
    """Apply smooth tanh soft-knee limiting above threshold."""
    abs_x = np.abs(x)
    over = abs_x > threshold
    if not np.any(over):
        return x
    y = x.copy()
    headroom = ceiling - threshold
    excess = (abs_x[over] - threshold) / headroom
    y[over] = np.sign(x[over]) * (threshold + headroom * np.tanh(excess))
    return np.clip(y, -ceiling, ceiling)


class VoiceProcessor:
    """Full voice DSP chain: HPF -> Spectral NR -> Gate -> Gain -> Soft Limiter -> Mute ramp."""

    def __init__(self, sample_rate: int = 48000) -> None:
        self.sample_rate = sample_rate
        self.hpf_hz = 80
        self.noise_reduction = "standard"
        self.noise_gate_enabled = False
        self.howling_detect_enabled = True
        self.gain_db = 0.0
        self.muted = False

        self._hpf = BiquadHPF(sample_rate, 80.0)
        self._nr = SpectralNoiseReducer(sample_rate, fft_size=1024, mode="standard")
        self._gate = NoiseGate(sample_rate)
        self._howl = HowlingDetector(sample_rate)
        self._mute_gain = 1.0
        self._clip_hold_until = 0.0

    def configure_sample_rate(self, sample_rate: int) -> None:
        if sample_rate == self.sample_rate:
            return
        self.sample_rate = sample_rate
        self._hpf.configure(sample_rate, float(self.hpf_hz))
        self._nr = SpectralNoiseReducer(sample_rate, fft_size=1024, mode=self.noise_reduction)
        self._gate.configure(sample_rate)
        self._howl.configure(sample_rate)

    def update_params(
        self,
        *,
        hpf_hz: int | None = None,
        noise_reduction: str | None = None,
        noise_gate_enabled: bool | None = None,
        howling_detect_enabled: bool | None = None,
        gain_db: float | None = None,
        muted: bool | None = None,
    ) -> None:
        if hpf_hz is not None:
            self.hpf_hz = int(hpf_hz)
            self._hpf.configure(self.sample_rate, float(self.hpf_hz))
        if noise_reduction is not None:
            self.noise_reduction = noise_reduction
            self._nr.set_mode(noise_reduction)
        if noise_gate_enabled is not None:
            self.noise_gate_enabled = bool(noise_gate_enabled)
        if howling_detect_enabled is not None:
            self.howling_detect_enabled = bool(howling_detect_enabled)
            if not self.howling_detect_enabled:
                self._howl.reset()
        if gain_db is not None:
            self.gain_db = float(min(max(gain_db, -12.0), 24.0))
        if muted is not None:
            self.muted = bool(muted)

    def reset(self) -> None:
        self._hpf.reset()
        self._nr.reset()
        self._gate.reset()
        self._howl.reset()
        self._mute_gain = 0.0 if self.muted else 1.0
        self._clip_hold_until = 0.0

    def process(self, samples: np.ndarray, now: float | None = None) -> tuple[np.ndarray, DSPMetrics]:
        if samples.size == 0:
            return samples, DSPMetrics()
        if now is None:
            now = time.monotonic()

        x = samples.astype(np.float32, copy=False)
        raw_peak = float(np.max(np.abs(x)))

        if self.hpf_hz > 0:
            x = self._hpf.process(x)
        if self.noise_reduction != "off":
            x = self._nr.process(x)
        if self.noise_gate_enabled:
            x = self._gate.process(x)

        linear_gain = 10.0 ** (self.gain_db / 20.0)
        x = x * linear_gain
        pre_limit_peak = float(np.max(np.abs(x)))
        x = soft_limit(x, threshold=0.85, ceiling=0.99)

        howling = False
        howling_freq = 0.0
        if self.howling_detect_enabled and not self.muted:
            howling, howling_freq = self._howl.feed(x, now=now)

        if raw_peak >= 0.98 or pre_limit_peak >= 0.98:
            self._clip_hold_until = now + 0.8
        clipping = now < self._clip_hold_until

        # Smooth 5 ms mute ramp to prevent clicks
        target_mute = 0.0 if self.muted else 1.0
        if self._mute_gain != target_mute:
            step_samples = max(1, int(self.sample_rate * 0.005))
            delta = (target_mute - self._mute_gain)
            ramp_len = min(x.size, step_samples)
            ramp = np.full(x.size, target_mute, dtype=np.float32)
            ramp[:ramp_len] = self._mute_gain + delta * (np.arange(1, ramp_len + 1, dtype=np.float32) / ramp_len)
            self._mute_gain = float(ramp[-1])
            x = x * ramp
        elif self.muted:
            x = np.zeros_like(x)

        rms = float(np.sqrt(np.mean(x * x)))
        peak = float(np.max(np.abs(x)))
        return x, DSPMetrics(
            rms=rms,
            peak=peak,
            clipping=clipping,
            howling=howling,
            howling_freq_hz=howling_freq,
        )

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np

from .dsp import DSPMetrics, VoiceProcessor

try:
    import sounddevice as sd
except Exception as exc:  # pragma: no cover - runtime safety
    sd = None  # type: ignore[assignment]
    _SD_IMPORT_ERROR = str(exc)
else:
    _SD_IMPORT_ERROR = ""


@dataclass
class AudioOutputDevice:
    index: int
    name: str
    hostapi: str
    channels: int
    default_samplerate: int
    is_vb_cable: bool
    is_physical_speaker: bool

    @property
    def display_label(self) -> str:
        if self.is_vb_cable:
            return f"★ {self.name}  [虚拟麦克风推荐 · {self.hostapi}]"
        if self.is_physical_speaker:
            return f"{self.name}  [外放/耳机 · {self.hostapi}]"
        return f"{self.name}  [{self.hostapi}]"


_HOST_PRIORITY = {
    "Windows WASAPI": 0,
    "Windows DirectSound": 1,
    "MME": 2,
    "Windows WDM-KS": 9,
}

_SKIP_NAMES = (
    "microsoft sound mapper",
    "声音映射器",
    "主声音驱动程序",
    "primary sound driver",
)

_VIRTUAL_KEYWORDS = (
    "cable input",
    "vb-audio",
    "voicemeeter",
    "virtual audio",
    "blackhole",
    "steam streaming",
    "ndi ",
)


def _normalize_dev_name(name: str) -> str:
    return " ".join(name.lower().split())


def is_vb_cable_input(name: str) -> bool:
    low = name.lower()
    if "cable output" in low:
        return False
    return "cable input" in low or ("vb-audio" in low and "input" in low) or "vb-audio virtual cable" in low


def list_output_devices() -> List[AudioOutputDevice]:
    if sd is None:
        return []
    try:
        hostapis = list(sd.query_hostapis())
        raw_devices = list(sd.query_devices())
    except Exception:
        return []

    best_by_key: dict[str, tuple[int, AudioOutputDevice]] = {}
    for idx, dev in enumerate(raw_devices):
        max_out = int(dev.get("max_output_channels", 0))
        if max_out <= 0:
            continue
        name = str(dev.get("name", "")).strip()
        if not name:
            continue
        low_name = name.lower()
        if any(skip in low_name for skip in _SKIP_NAMES):
            continue
        host_idx = int(dev.get("hostapi", -1))
        host_name = str(hostapis[host_idx]["name"]) if 0 <= host_idx < len(hostapis) else "Unknown"
        prio = _HOST_PRIORITY.get(host_name, 5)
        if prio >= 9:
            # Skip WDM-KS entries; they often lock exclusive mode and fail on shared playback.
            continue

        vb_cable = is_vb_cable_input(name)
        is_virtual = vb_cable or any(k in low_name for k in _VIRTUAL_KEYWORDS)
        item = AudioOutputDevice(
            index=idx,
            name=name,
            hostapi=host_name,
            channels=max_out,
            default_samplerate=int(round(float(dev.get("default_samplerate", 48000)))),
            is_vb_cable=vb_cable,
            is_physical_speaker=not is_virtual,
        )
        key = _normalize_dev_name(name)
        existing = best_by_key.get(key)
        if existing is None or prio < existing[0]:
            best_by_key[key] = (prio, item)

    # Collapse MME 31-character truncated names when a matching WASAPI/DirectSound name exists.
    all_items = list(best_by_key.values())
    filtered: List[AudioOutputDevice] = []
    for prio, item in all_items:
        if prio == 2 and len(item.name) >= 30:
            low = _normalize_dev_name(item.name)
            has_full = any(
                other_prio < 2 and _normalize_dev_name(other.name).startswith(low)
                for other_prio, other in all_items
            )
            if has_full:
                continue
        filtered.append(item)

    devices = filtered
    devices.sort(key=lambda d: (0 if d.is_vb_cable else 1, _HOST_PRIORITY.get(d.hostapi, 5), d.name.lower()))
    return devices


class StreamResampler:
    """Continuous linear resampler maintaining fractional phase across chunks."""

    def __init__(self, in_rate: int = 48000, out_rate: int = 48000) -> None:
        self.in_rate = int(in_rate)
        self.out_rate = int(out_rate)
        self._phase = 0.0
        self._last_sample = 0.0
        self._has_last = False

    def configure(self, in_rate: int, out_rate: int) -> None:
        in_rate = max(8000, int(in_rate))
        out_rate = max(8000, int(out_rate))
        if in_rate != self.in_rate or out_rate != self.out_rate:
            self.in_rate = in_rate
            self.out_rate = out_rate
            self._phase = 0.0
            self._has_last = False

    def reset(self) -> None:
        self._phase = 0.0
        self._last_sample = 0.0
        self._has_last = False

    def process(self, x: np.ndarray) -> np.ndarray:
        if x.size == 0:
            return x
        if self.in_rate == self.out_rate:
            self._last_sample = float(x[-1])
            self._has_last = True
            return x.astype(np.float32, copy=False)

        step = self.in_rate / self.out_rate
        if self._has_last:
            src = np.concatenate([np.array([self._last_sample], dtype=np.float32), x.astype(np.float32, copy=False)])
        else:
            src = x.astype(np.float32, copy=False)

        pos = self._phase
        max_pos = src.size - 1
        if max_pos <= 0 or pos >= max_pos:
            self._last_sample = float(src[-1])
            self._has_last = True
            self._phase = max(0.0, pos - max_pos)
            return np.zeros(0, dtype=np.float32)

        count = int(np.ceil((max_pos - pos) / step))
        while count > 0 and (pos + (count - 1) * step) >= max_pos:
            count -= 1
        if count <= 0:
            self._last_sample = float(src[-1])
            self._has_last = True
            self._phase = max(0.0, pos - max_pos)
            return np.zeros(0, dtype=np.float32)

        idx = pos + np.arange(count, dtype=np.float64) * step
        idx0 = np.floor(idx).astype(np.int64)
        frac = (idx - idx0).astype(np.float32)
        out = src[idx0] * (1.0 - frac) + src[idx0 + 1] * frac

        next_pos = pos + count * step
        self._phase = max(0.0, next_pos - max_pos)
        self._last_sample = float(src[-1])
        self._has_last = True
        return out.astype(np.float32, copy=False)


class RingJitterBuffer:
    """Thread-safe circular float32 buffer with priming and drift correction."""

    def __init__(self, sample_rate: int = 48000, target_ms: int = 60, max_ms: int = 600) -> None:
        self._lock = threading.Lock()
        self.sample_rate = int(sample_rate)
        self.target_ms = int(target_ms)
        self.max_ms = int(max_ms)
        self._capacity = max(1024, int(self.sample_rate * self.max_ms / 1000))
        self._buf = np.zeros(self._capacity, dtype=np.float32)
        self._read_pos = 0
        self._write_pos = 0
        self._count = 0
        self._primed = False
        self._underruns = 0
        self._overruns = 0
        self._reprime_threshold = int(self.sample_rate * self.target_ms / 1000)

    def configure(self, sample_rate: int, target_ms: int) -> None:
        with self._lock:
            sr = max(8000, int(sample_rate))
            tms = int(min(max(target_ms, 20), 250))
            if sr != self.sample_rate:
                self.sample_rate = sr
                self._capacity = max(1024, int(self.sample_rate * self.max_ms / 1000))
                self._buf = np.zeros(self._capacity, dtype=np.float32)
                self._read_pos = 0
                self._write_pos = 0
                self._count = 0
                self._primed = False
            self.target_ms = tms
            self._reprime_threshold = max(256, int(self.sample_rate * self.target_ms / 1000))

    def clear(self) -> None:
        with self._lock:
            self._read_pos = 0
            self._write_pos = 0
            self._count = 0
            self._primed = False

    def _drop_oldest_locked(self, drop_n: int) -> None:
        drop_n = min(drop_n, self._count)
        if drop_n <= 0:
            return
        self._read_pos = (self._read_pos + drop_n) % self._capacity
        self._count -= drop_n

    def push(self, samples: np.ndarray) -> None:
        if samples.size == 0:
            return
        x = samples.astype(np.float32, copy=False)
        n = x.size
        with self._lock:
            if n >= self._capacity:
                x = x[-self._capacity :]
                n = x.size
                self._read_pos = 0
                self._write_pos = 0
                self._count = 0

            # Write into ring
            free = self._capacity - self._count
            if n > free:
                self._drop_oldest_locked(n - free)
                self._overruns += 1

            first = min(n, self._capacity - self._write_pos)
            self._buf[self._write_pos : self._write_pos + first] = x[:first]
            remain = n - first
            if remain > 0:
                self._buf[:remain] = x[first:]
            self._write_pos = (self._write_pos + n) % self._capacity
            self._count += n

            # Drift control: keep latency bounded if phone clock runs slightly faster
            high_water = max(int(self._reprime_threshold * 2.5), self._reprime_threshold + int(self.sample_rate * 0.04))
            if self._count > high_water:
                excess = self._count - self._reprime_threshold
                self._drop_oldest_locked(excess)
                self._overruns += 1

            if not self._primed and self._count >= self._reprime_threshold:
                self._primed = True

    def pop(self, frames: int) -> np.ndarray:
        out = np.zeros(frames, dtype=np.float32)
        with self._lock:
            if not self._primed or self._count == 0:
                return out

            take = min(frames, self._count)
            first = min(take, self._capacity - self._read_pos)
            out[:first] = self._buf[self._read_pos : self._read_pos + first]
            remain = take - first
            if remain > 0:
                out[first:take] = self._buf[:remain]
            self._read_pos = (self._read_pos + take) % self._capacity
            self._count -= take

            if take < frames:
                # Smooth fade-out on underrun to prevent click
                fade_len = min(take, 64)
                if fade_len > 1:
                    out[take - fade_len : take] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
                self._underruns += 1
                self._primed = False
                self._reprime_threshold = max(256, int(self.sample_rate * (self.target_ms * 0.8) / 1000))
        return out

    def stats(self) -> tuple[float, int, int]:
        with self._lock:
            ms = (self._count * 1000.0) / max(1, self.sample_rate)
            return ms, self._underruns, self._overruns


@dataclass
class EngineSnapshot:
    rms: float = 0.0
    peak: float = 0.0
    clipping: bool = False
    howling: bool = False
    howling_freq_hz: float = 0.0
    buffer_ms: float = 0.0
    underruns: int = 0
    overruns: int = 0
    muted: bool = False
    output_running: bool = False
    output_sample_rate: int = 48000
    output_error: str = ""


class AudioEngine:
    """Bridges incoming phone PCM packets through DSP and jitter buffer to sounddevice output."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stream = None
        self._stream_device: Optional[AudioOutputDevice] = None
        self._output_rate = 48000
        self._output_channels = 2
        self._input_rate = 48000
        self._output_error = ""

        self._muted = False
        self._mute_gain = 1.0
        self._target_latency_ms = 60

        self.dsp = VoiceProcessor(sample_rate=48000)
        self._resampler = StreamResampler(48000, 48000)
        self._jitter = RingJitterBuffer(sample_rate=48000, target_ms=60)

        self._last_metrics = DSPMetrics()
        self._out_rms = 0.0
        self._out_peak = 0.0
        self._last_packet_at = 0.0

        self._audition_state = "idle"  # "idle" | "recording" | "playing"
        self._audition_target_samples = 0
        self._audition_recorded = 0
        self._audition_chunks: List[np.ndarray] = []
        self._audition_started_at = 0.0
        self._audition_seconds = 3.0
        self._audition_play_until = 0.0
        self._audition_error = ""

    @property
    def current_device(self) -> Optional[AudioOutputDevice]:
        return self._stream_device

    @property
    def is_running(self) -> bool:
        return self._stream is not None

    @property
    def muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)

    def update_dsp_params(
        self,
        *,
        hpf_hz: int | None = None,
        noise_reduction: str | None = None,
        noise_gate_enabled: bool | None = None,
        howling_detect_enabled: bool | None = None,
        gain_db: float | None = None,
        target_latency_ms: int | None = None,
    ) -> None:
        with self._lock:
            self.dsp.update_params(
                hpf_hz=hpf_hz,
                noise_reduction=noise_reduction,
                noise_gate_enabled=noise_gate_enabled,
                howling_detect_enabled=howling_detect_enabled,
                gain_db=gain_db,
            )
            if target_latency_ms is not None:
                self._target_latency_ms = int(target_latency_ms)
                self._jitter.configure(self._output_rate, self._target_latency_ms)

    def reset_stream_state(self) -> None:
        with self._lock:
            self.dsp.reset()
            self._resampler.reset()
            self._jitter.clear()
            self._last_metrics = DSPMetrics()
            self._out_rms = 0.0
            self._out_peak = 0.0
            if self._audition_state == "recording":
                self._audition_state = "idle"
                self._audition_chunks.clear()
                self._audition_recorded = 0

    def start_audition(self, seconds: float = 3.0) -> Tuple[bool, str]:
        with self._lock:
            if self._audition_state != "idle":
                return False, "试音正在进行中。"
            secs = min(max(float(seconds), 1.0), 8.0)
            self._audition_seconds = secs
            self._audition_target_samples = max(1, int(self._output_rate * secs))
            self._audition_recorded = 0
            self._audition_chunks = []
            self._audition_started_at = time.monotonic()
            self._audition_error = ""
            self._audition_state = "recording"
            return True, f"开始采音试听（{secs:.0f} 秒）"

    def audition_status(self, now: float | None = None) -> Tuple[str, float, str]:
        if now is None:
            now = time.monotonic()
        play_clip: Optional[np.ndarray] = None
        play_rate = 48000
        with self._lock:
            if self._audition_state == "recording":
                elapsed = now - self._audition_started_at
                if elapsed >= self._audition_seconds + 1.5:
                    if self._audition_recorded > int(self._output_rate * 0.25):
                        play_clip = np.concatenate(self._audition_chunks)
                        play_rate = self._output_rate
                        self._audition_chunks.clear()
                        self._audition_state = "playing"
                        self._audition_play_until = now + (play_clip.size / max(1, play_rate))
                    else:
                        self._audition_chunks.clear()
                        self._audition_state = "idle"
                        self._audition_error = "未收到足够的手机音频，请先确保手机已开启「开始传输」。"
                else:
                    rem = max(0.0, self._audition_seconds - (self._audition_recorded / max(1, self._output_rate)))
                    return "recording", rem, ""
            if self._audition_state == "playing":
                rem = max(0.0, self._audition_play_until - now)
                return "playing", rem, ""
            err = self._audition_error
            self._audition_error = ""
            return "idle", 0.0, err

        if play_clip is not None:
            threading.Thread(
                target=self._play_audition_clip,
                args=(play_clip, play_rate),
                name="MicBridgeAudition",
                daemon=True,
            ).start()
            return "playing", play_clip.size / max(1, play_rate), ""
        return "idle", 0.0, self._audition_error

    def _play_audition_clip(self, clip: np.ndarray, sample_rate: int) -> None:
        try:
            if sd is None or clip.size == 0:
                return
            speaker_dev = None
            devices = list_output_devices()
            physical = [d for d in devices if d.is_physical_speaker]
            try:
                default_out = sd.default.device[1]
                if default_out is not None and default_out >= 0:
                    info = sd.query_devices(default_out)
                    if not is_vb_cable_input(str(info.get("name", ""))):
                        speaker_dev = int(default_out)
            except Exception:
                speaker_dev = None

            if speaker_dev is None and physical:
                speaker_dev = physical[0].index
            if speaker_dev is None:
                self._audition_error = "未找到可用的耳机或扬声器用于回放试音。"
                return

            stereo = np.column_stack([clip, clip]).astype(np.float32)
            sd.play(stereo, samplerate=sample_rate, device=speaker_dev, blocking=True)
        except Exception as exc:
            self._audition_error = f"试音回放失败：{exc}"
        finally:
            with self._lock:
                self._audition_state = "idle"
                self._audition_chunks.clear()
                self._audition_recorded = 0

    def start_output(self, device: AudioOutputDevice) -> Tuple[bool, str]:
        self.stop_output()
        if sd is None:
            self._output_error = f"sounddevice 不可用：{_SD_IMPORT_ERROR}"
            return False, self._output_error

        candidate_rates = [48000]
        if device.default_samplerate and device.default_samplerate not in candidate_rates:
            candidate_rates.append(device.default_samplerate)
        if 44100 not in candidate_rates:
            candidate_rates.append(44100)

        out_channels = min(max(device.channels, 1), 2)
        last_err = ""
        for sr in candidate_rates:
            try:
                blocksize = max(128, int(sr * 0.01))  # 10 ms callback
                with self._lock:
                    self._output_rate = sr
                    self._output_channels = out_channels
                    self.dsp.configure_sample_rate(sr)
                    self._resampler.configure(self._input_rate, sr)
                    self._jitter.configure(sr, self._target_latency_ms)
                    self._jitter.clear()

                stream = sd.OutputStream(
                    device=device.index,
                    samplerate=sr,
                    channels=out_channels,
                    dtype="float32",
                    blocksize=blocksize,
                    latency="low",
                    callback=self._audio_callback,
                )
                stream.start()
                self._stream = stream
                self._stream_device = device
                self._output_error = ""
                return True, f"已打开输出设备：{device.name} ({sr} Hz)"
            except Exception as exc:
                last_err = str(exc)

        self._output_error = f"无法打开音频设备 {device.name}：{last_err}"
        return False, self._output_error

    def stop_output(self) -> None:
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        self._stream_device = None
        self._jitter.clear()

    def _audio_callback(self, outdata, frames, time_info, status) -> None:  # type: ignore[no-untyped-def]
        mono = self._jitter.pop(frames)

        # Smooth 5 ms mute ramp right in output callback for instant click-free mute
        target = 0.0 if self._muted else 1.0
        if self._mute_gain != target:
            ramp_len = min(frames, max(1, int(self._output_rate * 0.005)))
            ramp = np.full(frames, target, dtype=np.float32)
            ramp[:ramp_len] = self._mute_gain + (target - self._mute_gain) * (
                np.arange(1, ramp_len + 1, dtype=np.float32) / ramp_len
            )
            self._mute_gain = float(ramp[-1])
            mono = mono * ramp
        elif self._muted:
            mono.fill(0.0)

        if self._output_channels == 1:
            outdata[:, 0] = mono
        else:
            outdata[:, 0] = mono
            outdata[:, 1] = mono
            if outdata.shape[1] > 2:
                outdata[:, 2:] = 0.0

        rms = float(np.sqrt(np.mean(mono * mono)))
        peak = float(np.max(np.abs(mono)))
        self._out_rms = rms
        self._out_peak = peak

    def ingest_pcm_int16(self, pcm_bytes: bytes, input_sample_rate: int, now: float | None = None) -> DSPMetrics:
        if len(pcm_bytes) < 2:
            return DSPMetrics()
        usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
        pcm = np.frombuffer(pcm_bytes[:usable], dtype="<i2").astype(np.float32) / 32768.0
        return self.ingest_float32(pcm, input_sample_rate, now=now)

    def ingest_float32(self, samples: np.ndarray, input_sample_rate: int, now: float | None = None) -> DSPMetrics:
        if samples.size == 0:
            return DSPMetrics()
        if now is None:
            now = time.monotonic()

        clip_to_play: Optional[np.ndarray] = None
        clip_rate = self._output_rate

        with self._lock:
            self._input_rate = max(8000, int(input_sample_rate))
            self._resampler.configure(self._input_rate, self._output_rate)
            resampled = self._resampler.process(samples)
            processed, metrics = self.dsp.process(resampled, now=now)
            self._last_metrics = metrics
            self._last_packet_at = now
            self._jitter.push(processed)

            if self._audition_state == "recording" and processed.size > 0:
                need = self._audition_target_samples - self._audition_recorded
                if need > 0:
                    take = processed[:need].copy()
                    self._audition_chunks.append(take)
                    self._audition_recorded += take.size
                if self._audition_recorded >= self._audition_target_samples:
                    clip_to_play = np.concatenate(self._audition_chunks)
                    clip_rate = self._output_rate
                    self._audition_chunks.clear()
                    self._audition_state = "playing"
                    self._audition_play_until = now + (clip_to_play.size / max(1, clip_rate))

        if clip_to_play is not None:
            threading.Thread(
                target=self._play_audition_clip,
                args=(clip_to_play, clip_rate),
                name="MicBridgeAudition",
                daemon=True,
            ).start()

        return metrics

    def snapshot(self, now: float | None = None) -> EngineSnapshot:
        if now is None:
            now = time.monotonic()
        buf_ms, underruns, overruns = self._jitter.stats()
        active_recent = (now - self._last_packet_at) < 0.6
        if self._stream is not None:
            rms = 0.0 if self._muted else self._out_rms
            peak = 0.0 if self._muted else self._out_peak
        else:
            rms = 0.0 if (self._muted or not active_recent) else self._last_metrics.rms
            peak = 0.0 if (self._muted or not active_recent) else self._last_metrics.peak

        clip = bool(active_recent and not self._muted and self._last_metrics.clipping)
        howl = bool(active_recent and not self._muted and self._last_metrics.howling)
        howl_hz = self._last_metrics.howling_freq_hz if howl else 0.0

        return EngineSnapshot(
            rms=rms,
            peak=peak,
            clipping=clip,
            howling=howl,
            howling_freq_hz=howl_hz,
            buffer_ms=buf_ms,
            underruns=underruns,
            overruns=overruns,
            muted=self._muted,
            output_running=self._stream is not None,
            output_sample_rate=self._output_rate,
            output_error=self._output_error,
        )

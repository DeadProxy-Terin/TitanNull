"""
TitanNull Audio Generator & Processor Node
Synthesizes clean PCM 16-bit WAV audio waveforms in pure Python (zero external
dependencies) or adjusts gain on upstream WAV audio envelopes.
"""

from typing import Any
import array
import asyncio
import io
import math
import random
import wave

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec


class AudioSynthNode(BaseNode):
    metadata = NodeMetadata(
        node_type="audio_synth",
        title="Audio Synth / DSP",
        category="Media & Streams",
        description="Generates PCM WAV waveforms or processes upstream WAV audio gain.",
        color="#c99a49",
        inputs=[
            PortSpec(
                name="audio_in",
                media_type="any",
                required=False,
                description="Optional upstream WAV audio for gain processing",
            ),
        ],
        outputs=[
            PortSpec(name="audio_out", media_type="audio", description="PCM 16-bit WAV audio bytes"),
            PortSpec(name="info", media_type="json", description="Audio parameters summary"),
        ],
        params=[
            ParamSpec(
                name="mode",
                label="Operation Mode",
                field_type="select",
                default="sine",
                options=["sine", "square", "sawtooth", "noise", "gain_upstream_wav"],
                group="value",
            ),
            ParamSpec(
                name="frequency",
                label="Frequency (Hz)",
                field_type="int",
                default=440,
                group="value",
            ),
            ParamSpec(
                name="duration_ms",
                label="Duration (ms)",
                field_type="int",
                default=1500,
                group="value",
            ),
            ParamSpec(
                name="volume_pct",
                label="Volume / Gain (%)",
                field_type="int",
                default=45,
                group="config",
            ),
            ParamSpec(
                name="sample_rate",
                label="Sample Rate (Hz)",
                field_type="select",
                default="44100",
                options=["22050", "44100", "48000"],
                group="config",
            ),
        ],
    )

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        mode = str(params.get("mode", "sine"))
        freq = max(20, min(int(params.get("frequency", 440)), 20000))
        duration_ms = max(100, min(int(params.get("duration_ms", 1500)), 30000))
        vol = max(0, min(int(params.get("volume_pct", 45)), 200)) / 100.0
        sr = int(params.get("sample_rate", 44100))

        if mode == "gain_upstream_wav":
            upstream = inputs.get("audio_in")
            if not upstream or not isinstance(upstream.payload, (bytes, bytearray)):
                raise ValueError("gain_upstream_wav requires WAV bytes connected to 'audio_in'.")
            wav_bytes, meta = await asyncio.to_thread(self._apply_wav_gain, bytes(upstream.payload), vol)
            fname = upstream.filename or "processed.wav"
        else:
            wav_bytes, meta = await asyncio.to_thread(
                self._synthesize_wav, mode, freq, duration_ms, sr, min(1.0, vol)
            )
            fname = f"{mode}_{freq}hz.wav"

        await ctx.log(f"Generated WAV audio ({fname}, {len(wav_bytes)} bytes)")
        return {
            "audio_out": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="audio_out",
                media_type="audio",
                payload=wav_bytes,
                filename=fname,
            ),
            "info": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="info",
                media_type="json",
                payload=meta,
            ),
        }

    @staticmethod
    def _synthesize_wav(
        waveform: str,
        freq: int,
        duration_ms: int,
        sample_rate: int,
        amp: float,
    ) -> tuple[bytes, dict[str, Any]]:
        total_samples = int(sample_rate * (duration_ms / 1000.0))
        max_val = int(32767 * amp)
        samples = array.array("h")

        for i in range(total_samples):
            phase = (i * freq) / sample_rate
            frac = phase - math.floor(phase)
            if waveform == "sine":
                val = math.sin(2.0 * math.pi * phase)
            elif waveform == "square":
                val = 1.0 if frac < 0.5 else -1.0
            elif waveform == "sawtooth":
                val = 2.0 * frac - 1.0
            else:
                val = random.uniform(-1.0, 1.0)
            samples.append(max(-32767, min(32767, int(val * max_val))))

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(samples.tobytes())

        return buf.getvalue(), {
            "waveform": waveform,
            "frequency_hz": freq,
            "duration_ms": duration_ms,
            "sample_rate": sample_rate,
            "channels": 1,
        }

    @staticmethod
    def _apply_wav_gain(raw_wav: bytes, gain: float) -> tuple[bytes, dict[str, Any]]:
        with wave.open(io.BytesIO(raw_wav), "rb") as src:
            params = src.getparams()
            if params.sampwidth != 2:
                raise ValueError("Only 16-bit PCM WAV streams are supported for pure-Python gain.")
            samples = array.array("h")
            samples.frombytes(src.readframes(params.nframes))

        for i, s in enumerate(samples):
            samples[i] = max(-32767, min(32767, int(s * gain)))

        out = io.BytesIO()
        with wave.open(out, "wb") as dst:
            dst.setparams(params)
            dst.writeframes(samples.tobytes())

        return out.getvalue(), {
            "gain_factor": gain,
            "channels": params.nchannels,
            "sample_rate": params.framerate,
            "frames": params.nframes,
        }
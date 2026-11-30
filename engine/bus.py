"""
TitanNull Shared Data Bus & Envelope Layer
Standardizes inter-node data transfer and materializes artifacts (JSON, text,
binary, audio, video, image, media-stream, and libpcap) inside _bus/.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import json
import struct
import time

from engine.config import settings

LIBPCAP_MAGIC = 0xA1B2C3D4
LIBPCAP_HEADER_BYTES = struct.pack("<IHHIIII", LIBPCAP_MAGIC, 2, 4, 0, 0, 65535, 1)


@dataclass
class DataEnvelope:
    """Typed message container passed along edges between TitanNull nodes."""

    run_id: str
    node_id: str
    port: str
    media_type: str  # "json", "text", "binary", "pcap-stream", "audio", "video", "image", "media-stream"
    payload: Any
    artifact_path: str | None = None
    filename: str | None = None
    timestamp: float = field(default_factory=time.time)

    def to_preview_dict(self, max_chars: int = 4096) -> dict[str, Any]:
        """Produce a size-bounded JSON-safe representation for the studio inspector."""
        preview: Any = self.payload
        if isinstance(self.payload, (bytes, bytearray)):
            raw = bytes(self.payload)
            preview = f"<{self.media_type} {len(raw)} bytes: {raw[:48].hex()}...>"
        elif isinstance(self.payload, str) and len(self.payload) > max_chars:
            preview = self.payload[:max_chars] + f"\n... [truncated {len(self.payload) - max_chars} chars]"
        elif isinstance(self.payload, (dict, list)):
            encoded = json.dumps(self.payload, indent=2, default=str)
            if len(encoded) > max_chars:
                preview = encoded[:max_chars] + "\n... [truncated]"

        artifact_name = Path(self.artifact_path).name if self.artifact_path else None
        return {
            "run_id": self.run_id,
            "node_id": self.node_id,
            "port": self.port,
            "media_type": self.media_type,
            "artifact_path": self.artifact_path,
            "artifact_name": artifact_name,
            "timestamp": self.timestamp,
            "preview": preview,
        }


class SharedBus:
    """Persists node output envelopes onto _bus/<run_id>/ for inspection & playback."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or settings.bus_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)

    def run_dir(self, run_id: str) -> Path:
        safe_run_id = "".join(c for c in run_id if c.isalnum() or c in ("-", "_")) or "default"
        path = self.base_dir / safe_run_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write_envelope(self, envelope: DataEnvelope) -> DataEnvelope:
        """Materialize envelope payload to disk preserving media extensions when given."""
        target_dir = self.run_dir(envelope.run_id)
        safe_node = "".join(c for c in envelope.node_id if c.isalnum() or c in ("-", "_"))
        safe_port = "".join(c for c in envelope.port if c.isalnum() or c in ("-", "_"))

        ext_map = {
            "json": "json",
            "text": "log",
            "binary": "bin",
            "pcap-stream": "pcap",
            "audio": "wav",
            "video": "mp4",
            "image": "png",
            "media-stream": "ts",
        }
        ext = ext_map.get(envelope.media_type, "dat")
        if envelope.filename and "." in envelope.filename:
            candidate_ext = Path(envelope.filename).suffix.lstrip(".").lower()
            if candidate_ext.isalnum():
                ext = candidate_ext

        out_path = target_dir / f"{safe_node}_{safe_port}.{ext}"

        if envelope.media_type == "json":
            out_path.write_text(
                json.dumps(envelope.payload, indent=2, default=str),
                encoding="utf-8",
            )
        elif envelope.media_type == "pcap-stream":
            raw_bytes = (
                bytes(envelope.payload)
                if isinstance(envelope.payload, (bytes, bytearray))
                else bytes(str(envelope.payload), "utf-8")
            )
            if len(raw_bytes) < 4 or raw_bytes[:4] not in (b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4"):
                raw_bytes = LIBPCAP_HEADER_BYTES + raw_bytes
            out_path.write_bytes(raw_bytes)
        elif isinstance(envelope.payload, (bytes, bytearray)):
            out_path.write_bytes(bytes(envelope.payload))
        else:
            out_path.write_text(str(envelope.payload), encoding="utf-8")

        envelope.artifact_path = str(out_path)
        return envelope
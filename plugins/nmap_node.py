"""
TitanNull Nmap Reconnaissance Node
Executes asynchronous Nmap scans without shell interpolation, enforces ScopeGuard,
and parses XML (-oX -) output into structured JSON DataEnvelopes.
"""

from typing import Any
import asyncio
import re
import shutil
import xml.etree.ElementTree as ET

from engine.bus import DataEnvelope
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

SAFE_PORTS_RE = re.compile(r"^[0-9,\-TU:]+$")


class NmapNode(BaseNode):
    metadata = NodeMetadata(
        node_type="nmap_scan",
        title="Nmap Scanner",
        category="Reconnaissance",
        description="Runs Nmap against an authorized target and emits parsed port/service JSON.",
        color="#38bdf8",
        inputs=[
            PortSpec(
                name="target_in",
                media_type="json",
                required=False,
                description="Optional target envelope from TargetScope",
            ),
        ],
        outputs=[
            PortSpec(name="scan_json", media_type="json", description="Parsed hosts and open ports"),
            PortSpec(name="raw_xml", media_type="text", description="Raw Nmap XML output"),
        ],
        params=[
            ParamSpec(
                name="target",
                label="Fallback Target",
                field_type="string",
                default="",
                placeholder="Used if target_in is unconnected",
            ),
            ParamSpec(
                name="ports",
                label="Ports Override",
                field_type="string",
                default="",
                placeholder="e.g. 22,80,443 or 1-1024",
            ),
            ParamSpec(
                name="profile",
                label="Scan Profile",
                field_type="select",
                default="tcp_connect",
                options=["tcp_connect", "service_version", "quick_top100", "ping_sweep"],
            ),
            ParamSpec(
                name="timing",
                label="Timing Template",
                field_type="select",
                default="T4",
                options=["T2", "T3", "T4"],
            ),
        ],
        requires_scope_check=True,
    )

    def _resolve_target_and_ports(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> tuple[str, str]:
        target = str(params.get("target", "")).strip()
        ports = str(params.get("ports", "")).strip()

        upstream = inputs.get("target_in")
        if upstream and isinstance(upstream.payload, dict):
            if not target and upstream.payload.get("target"):
                target = str(upstream.payload["target"]).strip()
            if not ports and upstream.payload.get("ports"):
                ports = str(upstream.payload["ports"]).strip()

        return target, ports

    def extract_targets(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> list[str]:
        target, _ = self._resolve_target_and_ports(inputs, params)
        return [target] if target else []

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        if shutil.which("nmap") is None:
            raise FileNotFoundError("nmap binary was not found in PATH. Install it via apt.")

        raw_target, ports = self._resolve_target_and_ports(inputs, params)
        if not raw_target:
            raise ValueError("NmapNode requires a target via 'target_in' or 'Fallback Target'.")

        target = ctx.scope_guard.validate_target(raw_target)
        profile = str(params.get("profile", "tcp_connect"))
        timing = str(params.get("timing", "T4"))
        if timing not in {"T2", "T3", "T4"}:
            timing = "T4"

        # Default to TCP connect (-sT) so unprivileged WSL/container sessions work reliably
        cmd = ["nmap", f"-{timing}", "-oX", "-"]
        if profile == "tcp_connect":
            cmd.append("-sT")
        elif profile == "service_version":
            cmd.extend(["-sT", "-sV"])
        elif profile == "quick_top100":
            cmd.extend(["-sT", "-F"])
        elif profile == "ping_sweep":
            cmd.append("-sn")

        if ports and profile != "ping_sweep":
            if not SAFE_PORTS_RE.fullmatch(ports):
                raise ValueError(f"Invalid port specification '{ports}'.")
            cmd.extend(["-p", ports])

        # Use '--' before target to prevent option-injection via leading hyphens
        cmd.extend(["--", target])
        await ctx.log(f"Executing: {' '.join(cmd)}")

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_bytes, stderr_bytes = await proc.communicate()
        xml_output = stdout_bytes.decode("utf-8", errors="replace")
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

        if stderr_text:
            for line in stderr_text.splitlines():
                await ctx.log(line, level="warn")

        if proc.returncode != 0:
            raise RuntimeError(f"nmap exited with code {proc.returncode}: {stderr_text}")

        parsed_hosts = self._parse_nmap_xml(xml_output)
        await ctx.log(f"Scan finished: {len(parsed_hosts)} host(s) parsed.")

        return {
            "scan_json": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="scan_json",
                media_type="json",
                payload={"target": target, "profile": profile, "hosts": parsed_hosts},
            ),
            "raw_xml": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="raw_xml",
                media_type="text",
                payload=xml_output,
            ),
        }

    @staticmethod
    def _parse_nmap_xml(xml_text: str) -> list[dict[str, Any]]:
        if not xml_text.strip():
            return []
        root = ET.fromstring(xml_text)
        hosts_out: list[dict[str, Any]] = []

        for host_el in root.findall("host"):
            status_el = host_el.find("status")
            addr_el = host_el.find("address")
            address = addr_el.attrib.get("addr", "") if addr_el is not None else ""
            state = status_el.attrib.get("state", "unknown") if status_el is not None else "unknown"

            ports_list: list[dict[str, Any]] = []
            ports_el = host_el.find("ports")
            if ports_el is not None:
                for port_el in ports_el.findall("port"):
                    p_state_el = port_el.find("state")
                    p_svc_el = port_el.find("service")
                    ports_list.append({
                        "port": int(port_el.attrib.get("portid", "0")),
                        "protocol": port_el.attrib.get("protocol", "tcp"),
                        "state": p_state_el.attrib.get("state", "unknown") if p_state_el is not None else "unknown",
                        "service": p_svc_el.attrib.get("name", "") if p_svc_el is not None else "",
                        "product": p_svc_el.attrib.get("product", "") if p_svc_el is not None else "",
                        "version": p_svc_el.attrib.get("version", "") if p_svc_el is not None else "",
                    })

            hosts_out.append({
                "address": address,
                "state": state,
                "ports": ports_list,
            })

        return hosts_out
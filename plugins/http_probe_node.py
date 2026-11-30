"""
Titan(0) HTTP Probe & Header Inspector Node
Probes discovered HTTP/HTTPS endpoints within authorized scope (including every
HTTP 3xx redirect hop), recording status codes, banners, titles, and headers.
"""

from typing import Any
from urllib.error import HTTPError, URLError
import asyncio
import re
import ssl
import urllib.request

from engine.bus import DataEnvelope
from engine.scope_guard import ScopeViolationError, build_scoped_opener
from plugins.base_node import BaseNode, ExecutionContext, NodeMetadata, ParamSpec, PortSpec

TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
SECURITY_HEADERS = (
    "strict-transport-security",
    "content-security-policy",
    "x-frame-options",
    "x-content-type-options",
)


class HttpProbeNode(BaseNode):
    metadata = NodeMetadata(
        node_type="http_probe",
        title="HTTP Probe",
        category="Web & Banner",
        description="Inspects HTTP status, Server headers, titles, and missing security headers.",
        color="#a855f7",
        inputs=[
            PortSpec(
                name="targets_in",
                media_type="json",
                required=False,
                description="Output from TargetScope, Nmap, or PythonBridge",
            ),
        ],
        outputs=[
            PortSpec(name="results", media_type="json", description="Probed HTTP endpoint summaries"),
        ],
        params=[
            ParamSpec(
                name="url",
                label="Fallback URL",
                field_type="string",
                default="",
                placeholder="e.g. http://127.0.0.1:8080",
                group="value",
            ),
            ParamSpec(
                name="timeout",
                label="Timeout (sec)",
                field_type="int",
                default=5,
                group="config",
            ),
            ParamSpec(
                name="verify_tls",
                label="Verify TLS Certificates",
                field_type="bool",
                default=False,
                group="config",
            ),
        ],
        requires_scope_check=True,
    )

    def _collect_urls(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> list[str]:
        explicit_url = str(params.get("url", "")).strip()
        if explicit_url:
            return [explicit_url]

        upstream = inputs.get("targets_in")
        if not upstream or not isinstance(upstream.payload, dict):
            return []

        urls: list[str] = []
        data = upstream.payload

        if isinstance(data.get("services"), list):
            for svc in data["services"]:
                addr = svc.get("address")
                port = int(svc.get("port", 80))
                if addr:
                    scheme = "https" if port in (443, 8443) or "https" in str(svc.get("service", "")) else "http"
                    urls.append(f"{scheme}://{addr}:{port}")

        elif isinstance(data.get("hosts"), list):
            for host in data["hosts"]:
                addr = host.get("address")
                for p in host.get("ports", []):
                    if p.get("state") == "open":
                        port = int(p.get("port", 80))
                        scheme = "https" if port in (443, 8443) else "http"
                        urls.append(f"{scheme}://{addr}:{port}")

        elif data.get("target"):
            host = str(data["target"]).strip()
            raw_ports = str(data.get("ports", "80")).split(",")
            for p_str in raw_ports:
                p_str = p_str.strip()
                if p_str.isdigit():
                    port = int(p_str)
                    scheme = "https" if port in (443, 8443) else "http"
                    urls.append(f"{scheme}://{host}:{port}")

        return list(dict.fromkeys(urls))

    def extract_targets(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
    ) -> list[str]:
        return self._collect_urls(inputs, params)

    async def execute(
        self,
        inputs: dict[str, DataEnvelope],
        params: dict[str, Any],
        ctx: ExecutionContext,
    ) -> dict[str, DataEnvelope]:
        urls = self._collect_urls(inputs, params)
        if not urls:
            raise ValueError("HttpProbeNode found no URLs to probe.")

        timeout = max(1, min(int(params.get("timeout", 5)), 30))
        verify_tls = bool(params.get("verify_tls", False))

        ssl_ctx = ssl.create_default_context()
        if not verify_tls:
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_NONE

        opener = build_scoped_opener(ctx.scope_guard, ssl_ctx)

        def _probe_one(url: str) -> dict[str, Any]:
            req = urllib.request.Request(url, headers={"User-Agent": "TitanNull-HttpProbe/1.0"})
            try:
                with opener.open(req, timeout=timeout) as resp:
                    body = resp.read(16384).decode("utf-8", errors="replace")
                    hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    return self._build_record(url, resp.status, hdrs, body, None)
            except ScopeViolationError:
                raise
            except HTTPError as err:
                body = err.read(8192).decode("utf-8", errors="replace") if err.fp else ""
                hdrs = {k.lower(): v for k, v in err.headers.items()} if err.headers else {}
                return self._build_record(url, err.code, hdrs, body, None)
            except (URLError, TimeoutError, OSError) as err:
                return self._build_record(url, None, {}, "", str(err))

        probed: list[dict[str, Any]] = []
        for url in urls:
            ctx.scope_guard.validate_target(url)
            await ctx.log(f"Probing {url} ...")
            record = await asyncio.to_thread(_probe_one, url)
            probed.append(record)
            status_label = record["status"] if record["status"] is not None else f"ERR ({record['error']})"
            await ctx.log(f"{url} -> {status_label}")

        return {
            "results": DataEnvelope(
                run_id=ctx.run_id,
                node_id=ctx.node_id,
                port="results",
                media_type="json",
                payload={"count": len(probed), "endpoints": probed},
            )
        }

    @staticmethod
    def _build_record(
        url: str,
        status: int | None,
        headers: dict[str, str],
        body: str,
        error: str | None,
    ) -> dict[str, Any]:
        title_match = TITLE_RE.search(body) if body else None
        title = re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else ""
        missing_sec = [h for h in SECURITY_HEADERS if h not in headers]
        return {
            "url": url,
            "status": status,
            "server": headers.get("server", ""),
            "content_type": headers.get("content-type", ""),
            "title": title,
            "missing_security_headers": missing_sec,
            "error": error,
        }
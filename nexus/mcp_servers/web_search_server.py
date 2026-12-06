"""Web Search MCP server (stdio): DuckDuckGo search + safe page fetching.

fetch_page blocks SSRF: only http(s), and every hop (including redirects) must
resolve to a public IP address.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

mcp = MCPServer("nexus-web-search")
READ = ToolAnnotations(readOnlyHint=True, openWorldHint=True)

MAX_BYTES = 2_000_000
USER_AGENT = "Mozilla/5.0 (compatible; NexusAI/1.0; +research-agent)"


def _assert_public(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Only http(s) URLs are allowed")
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as e:
        raise ValueError(f"DNS lookup failed: {e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError(f"Blocked non-public address: {ip}")


def _ddg(query: str, max_results: int, kind: str) -> list[dict]:
    from ddgs import DDGS  # imported lazily so the server starts even if the package is absent

    with DDGS() as d:
        return list(d.news(query, max_results=max_results) if kind == "news" else d.text(query, max_results=max_results))


@mcp.tool(annotations=READ)
async def web_search(query: str, max_results: int = 8, kind: str = "text") -> str:
    """Search the web. kind is 'text' (default) or 'news'. Returns title, URL and snippet per result."""
    max_results = max(1, min(max_results, 20))
    try:
        results = await asyncio.wait_for(asyncio.to_thread(_ddg, query, max_results, kind), timeout=25)
    except Exception as e:  # network/provider errors are returned as text so the agent can retry
        return f"Search failed: {type(e).__name__}: {e}"
    if not results:
        return "No results."
    lines = []
    for i, r in enumerate(results, 1):
        url = r.get("href") or r.get("url") or ""
        body = r.get("body") or r.get("excerpt") or ""
        lines.append(f"[{i}] {r.get('title', '')}\n    URL: {url}\n    {body[:300]}")
    return "\n".join(lines)


@mcp.tool(annotations=READ)
async def fetch_page(url: str, max_chars: int = 12000) -> str:
    """Fetch a public web page and return its readable text (scripts/styles stripped)."""
    max_chars = max(500, min(max_chars, 50000))
    try:
        async with httpx.AsyncClient(follow_redirects=False, timeout=20, headers={"User-Agent": USER_AGENT}) as client:
            current = url
            for _ in range(5):
                _assert_public(current)
                async with client.stream("GET", current) as resp:
                    if resp.is_redirect:
                        current = urljoin(current, resp.headers.get("location", ""))
                        continue
                    resp.raise_for_status()
                    ctype = resp.headers.get("content-type", "")
                    if not any(t in ctype for t in ("text", "json", "xml")):
                        return f"Unsupported content type: {ctype}"
                    body = b""
                    async for chunk in resp.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            break
                    break
            else:
                return "Error: too many redirects"
    except Exception as e:
        return f"Fetch failed: {type(e).__name__}: {e}"

    text = body.decode("utf-8", errors="replace")
    if "html" in ctype:
        soup = BeautifulSoup(text, "html.parser")
        for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "form", "svg"]):
            tag.decompose()
        title = soup.title.get_text(strip=True) if soup.title else ""
        text = (f"Title: {title}\n" if title else "") + "\n".join(
            line.strip() for line in soup.get_text("\n").splitlines() if line.strip()
        )
    return text[:max_chars] + ("\n...[truncated]" if len(text) > max_chars else "")


if __name__ == "__main__":
    mcp.run(transport="stdio")

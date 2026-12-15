"""Singleton MCPServer instance shared by every tool module. All
@mcp.tool() definitions across the package register on this same instance,
so server.py can simply import every tool module and call mcp.run().

Tools are registered through two thin wrappers around ``mcp.tool`` that
attach MCP 2025-06-18 ``ToolAnnotations`` so clients can tell reads from
writes without calling them:

  * ``@read_tool()``  — pure query, no state mutation (``readOnlyHint=True``).
  * ``@write_tool()`` — mutates state (``readOnlyHint=False``); pass
    ``destructive=True`` for delete/overwrite/kill tools and
    ``idempotent=True`` where a repeat call is a no-op.

This static metadata layer is what a confirmation/elicitation client reads
to decide which calls warrant a prompt (roadmap #67; substrate for #26).
"""
from contextvars import ContextVar
from functools import wraps
from inspect import iscoroutinefunction
import secrets

import anyio

from mcp.server.caching import CacheHint
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceNotFoundError
from mcp.server.request_state import RequestStateSecurity
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import AnyUrl
from pydantic import BaseModel

from .mcp_skills import (
    MAX_SKILL_RESOURCE_BYTES,
    SKILL_URI_ORIGIN,
    SkillsExtension,
    read_skill_resource,
    resource_catalog,
)
from .mcp_tasks import MCPTasksExtension
from .protocol import HostTraceContext, ReplaySafeWrites, caller_principal
from .read_context import read_only_call
from .tool_profiles import environment_selection
from .instructions import SERVER_INSTRUCTIONS


class ThreadKeeperMCPServer(MCPServer):
    """MCPServer with a live, read-only view of canonical skill files.

    The SDK resource manager owns the static memory resources.  Skills change
    while this server is running, so their resource metadata is rebuilt for
    each list/read request instead of registering stale copies at startup.

    Building that view reads and hashes every file of every skill. It runs in
    a worker thread: on the event loop it would hold back every other request
    of the session, so a host that asks for resources and tools together
    would time out listing tools while the skill files were being read.
    """

    async def list_resources(self):
        static_resources = await super().list_resources()
        skill_resources = await anyio.to_thread.run_sync(resource_catalog)
        return [*static_resources, *skill_resources]

    async def read_resource(self, uri: AnyUrl | str, context=None):
        value = str(uri)
        if value.startswith("memory://evidence/"):
            from .evidence import read_evidence

            with read_only_call():
                text = read_evidence(value, context)
            return [ReadResourceContents(
                content=text, mime_type="application/json",
                meta={"cacheScope": "private", "ttl": 0},
            )]
        if value.startswith(f"skill://{SKILL_URI_ORIGIN}/"):
            def _read() -> tuple[bytes, str]:
                # Admission and the file itself are always read fresh.
                item = read_skill_resource(value)
                try:
                    return item.path.read_bytes(), item.mime_type
                except OSError as exc:
                    raise ResourceNotFoundError(f"Unknown resource: {value}") from exc

            data, mime_type = await anyio.to_thread.run_sync(_read)
            if len(data) > MAX_SKILL_RESOURCE_BYTES:
                raise ResourceNotFoundError(f"Unknown resource: {value}")
            # The client checks the catalog digest.  This read is delivery only;
            # it does not activate the skill or record any usage telemetry.
            return [ReadResourceContents(content=data, mime_type=mime_type)]
        return await super().read_resource(uri, context)


# Discovery is static for one server process: decorators register the complete
# catalog before ``mcp.run()`` begins. These public hints let 2026 clients cache
# it without promising that user-owned resource *contents* are static.
_CATALOG_CACHE_HINTS = {
    "tools/list": CacheHint(ttl_ms=3_600_000, scope="public"),
    "resources/list": CacheHint(ttl_ms=3_600_000, scope="public"),
    "resources/templates/list": CacheHint(ttl_ms=3_600_000, scope="public"),
    "prompts/list": CacheHint(ttl_ms=3_600_000, scope="public"),
    "server/discover": CacheHint(ttl_ms=3_600_000, scope="public"),
}

# The set is populated by ``write_tool`` as modules register their tools. The
# replay guard retains this object, so it sees the finished catalog once
# stdio serving starts without duplicating business-tool metadata.
WRITE_TOOL_NAMES: set[str] = set()

mcp = ThreadKeeperMCPServer(
    "thread-keeper",
    version="0.19.0",
    instructions=SERVER_INSTRUCTIONS,
    extensions=[SkillsExtension(), MCPTasksExtension()],
    cache_hints=_CATALOG_CACHE_HINTS,
    request_state_security=RequestStateSecurity(
        keys=[secrets.token_bytes(32)],
        ttl=300,
        bind_principal=caller_principal,
    ),
    middleware=[HostTraceContext(), ReplaySafeWrites(WRITE_TOOL_NAMES)],
)

_active_tool_names: frozenset[str] = frozenset()


def active_tool_names() -> frozenset[str]:
    """Return the tools exposed by this server instance."""
    return _active_tool_names or frozenset(mcp._tool_manager._tools)


def configure_tool_profile() -> frozenset[str]:
    """Remove tools outside the configured profile before ``tools/list`` runs."""
    global _active_tool_names
    from .config import settings

    registered = frozenset(mcp._tool_manager._tools)
    selected = environment_selection(
        registered,
        profile=settings.tool_profile,
        include=settings.tool_include,
        exclude=settings.tool_exclude,
        parent_allowlist=settings.tool_parent_allowlist or None,
    )
    remove_tool = getattr(mcp, "remove_tool", mcp._tool_manager.remove_tool)
    for name in registered - selected:
        remove_tool(name)
    _active_tool_names = selected
    return selected


def _traced_tool(fn):
    """Add a payload-free span around an MCP handler when tracing is enabled."""

    if iscoroutinefunction(fn):
        @wraps(fn)
        async def wrapped(*args, **kwargs):
            from .tracing import mcp_span

            with mcp_span(fn.__name__):
                return await fn(*args, **kwargs)

        return wrapped

    @wraps(fn)
    def wrapped(*args, **kwargs):
        from .tracing import mcp_span

        with mcp_span(fn.__name__):
            return fn(*args, **kwargs)

    return wrapped


_CLIENT_TOOL: ContextVar[str] = ContextVar("mcp_client_tool", default="")


def client_tool() -> str:
    """Name of the tool the MCP client called, or "" for an in-process call.

    A tool that calls another tool's function directly keeps its own name
    here, so the callee can tell a client's request from a server-owned one.
    """
    return _CLIENT_TOOL.get()


def _client_entry(tool, tool_name: str):
    """The callable registered with MCP: `tool`, marked as client-invoked."""
    if iscoroutinefunction(tool):
        @wraps(tool)
        async def entry(*args, **kwargs):
            token = _CLIENT_TOOL.set(tool_name)
            try:
                return await tool(*args, **kwargs)
            finally:
                _CLIENT_TOOL.reset(token)
        return entry

    @wraps(tool)
    def entry(*args, **kwargs):
        token = _CLIENT_TOOL.set(tool_name)
        try:
            return tool(*args, **kwargs)
        finally:
            _CLIENT_TOOL.reset(token)
    return entry


def _register_tool(register, tool, tool_name: str):
    """Register the client entry point; return `tool` for in-process callers."""
    register(_client_entry(tool, tool_name))
    return tool


def read_tool(**kwargs):
    """Register a read-only MCP tool (``readOnlyHint=True``).

    Use for pure queries that do not modify thread-keeper state — briefs,
    searches, status snapshots, listings. Extra kwargs pass through to
    ``mcp.tool`` (e.g. ``name=``)."""
    register = mcp.tool(
        annotations=ToolAnnotations(read_only_hint=True),
        **kwargs,
    )

    def decorate(fn):
        if iscoroutinefunction(fn):
            @wraps(fn)
            async def observational_read(*args, **call_kwargs):
                with read_only_call():
                    return await fn(*args, **call_kwargs)
        else:
            @wraps(fn)
            def observational_read(*args, **call_kwargs):
                with read_only_call():
                    return fn(*args, **call_kwargs)

        tool_name = kwargs.get("name") or fn.__name__
        return _register_tool(register, _traced_tool(observational_read), tool_name)

    return decorate


def write_tool(*, destructive: bool = False, idempotent: bool = False, **kwargs):
    """Register a state-mutating MCP tool (``readOnlyHint=False``).

    ``destructive=True`` sets ``destructiveHint=True`` for tools that delete,
    overwrite, archive, or kill (``compost`` excluded — it only reads).
    ``idempotent=True`` sets ``idempotentHint=True`` where repeating the call
    is a no-op (closing an already-closed thread, deleting a missing key)."""
    register = mcp.tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=destructive,
            idempotent_hint=idempotent,
        ),
        **kwargs,
    )

    def decorate(fn):
        tool_name = kwargs.get("name") or fn.__name__
        WRITE_TOOL_NAMES.add(tool_name)
        from .memory_access import guard_tool
        tool = _traced_tool(guard_tool(fn, tool_name=tool_name))
        return _register_tool(register, tool, tool_name)

    return decorate


def structured_result(text: str, model: BaseModel) -> CallToolResult:
    """Build a CallToolResult that carries BOTH the legacy human-readable
    ``text`` block AND ``model`` as machine-readable ``structuredContent``.

    The tool's return annotation (a pydantic model) supplies the advertised
    ``outputSchema`` in ``tools/list``; this helper keeps the serialized text
    block for backward compatibility, as the MCP 2025-06-18 spec recommends
    for tools that emit structured content."""
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structured_content=model.model_dump(mode="json", by_alias=True),
    )

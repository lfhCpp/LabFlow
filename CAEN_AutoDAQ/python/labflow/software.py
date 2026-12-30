"""A graph contains logical software nodes only. Process commands stay on this machine."""

import asyncio
import json
import shlex
from contextlib import AsyncExitStack
from urllib.parse import urlsplit

from .topology import Instrument, read_json
from .workspace import root, save, settings


def definition(key, name, adapter, inputs="输入", outputs="输出"):
    ports = [
        dict(name=port.strip(), direction=d, signal="data")
        for d, value in [("in", inputs), ("out", outputs)]
        for port in value.replace("，", ",").split(",")
        if port.strip()
    ]
    return Instrument(
        id=key,
        name=name,
        adapter=adapter,
        ports=ports,
        sources=["LabFlow 软件节点"],
        note="数据线描述流向，不会自动执行。",
    )


BUILTINS = {
    "app_wavedaq": definition("app_wavedaq", "WaveDAQ", "software", "采集设备", "波形"),
    "app_studio": definition("app_studio", "Analysis Studio", "software", "波形", "分析结果"),
}


def endpoint(kind, value=None):
    path = settings().with_name("Software.json")
    data = read_json(path) if path.exists() else {}
    local = data.setdefault(str(root()), {})
    if value is not None:
        parse(value)
        local[kind] = value
        save(path, data)
    return local.get(kind, "")


def parse(value):
    if not value or any(ord(c) < 32 for c in value):
        raise ValueError("请填写完整的 MCP 地址或本机命令")
    if "://" in value and value.split(":", 1)[0] in ("http", "https"):
        u = urlsplit(value)
        if not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError("请勿在地址中放入凭证、查询串或片段")
        return "http", value
    args = shlex.split(value)
    if not args or not args[0]:
        raise ValueError("缺少命令")
    return "stdio", args


async def exchange(value, name="", arguments=None):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.client.streamable_http import streamable_http_client

    transport, address = parse(value)
    async with asyncio.timeout(60), AsyncExitStack() as stack:
        if transport == "http":
            streams = await stack.enter_async_context(streamable_http_client(address))
        else:
            streams = await stack.enter_async_context(
                stdio_client(StdioServerParameters(command=address[0], args=address[1:]))
            )
        session = await stack.enter_async_context(ClientSession(*streams[:2]))
        await session.initialize()
        tools = {}
        cursor = None
        for _ in range(16):
            page = await session.list_tools(cursor=cursor)
            for t in page.tools:
                tools[t.name] = dict(description=(t.description or "")[:1200], schema=t.inputSchema)
            cursor = page.nextCursor
            if not cursor:
                break
        if not name:
            return dict(tools=tools)
        if name not in tools:
            raise ValueError("工具未声明")
        import jsonschema

        schema = tools[name]["schema"]
        if '"$ref"' not in json.dumps(schema):
            jsonschema.validate(arguments, schema)
        response = await session.call_tool(name, arguments)
        return dict(
            tool=name,
            error=response.isError,
            text="\n".join(c.text for c in response.content if c.type == "text")[:50000],
            structured=response.structuredContent,
        )


def run(value, name="", arguments=None):
    try:
        result = asyncio.run(exchange(value, name, arguments))
        if len(json.dumps(result, ensure_ascii=False).encode()) > 900000:
            raise ValueError("服务响应过大，请在原软件中查看")
        return result
    except ExceptionGroup as group:
        exc = group
        while isinstance(exc, ExceptionGroup):
            exc = exc.exceptions[0]
        raise RuntimeError(str(exc) or type(exc).__name__) from group

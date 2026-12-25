import itertools
import json
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:29292/mcp"
PROTOCOL_VERSION = "2025-06-18"
CLIENT_NAME = "lhr-beamng-drive"


class McpError(RuntimeError):
    pass


class McpToolError(McpError):
    def __init__(self, tool, text):
        super().__init__(f"BeamNG tool {tool} failed: {text}")
        self.tool = tool
        self.text = text


class HttpTransport:
    def __init__(self, url=DEFAULT_URL, timeout_s=30.0):
        self.url = url
        self.timeout_s = timeout_s
        # Ignore system proxies: the game listens on loopback only.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def send(self, body, headers):
        request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        try:
            with self._opener.open(request, timeout=self.timeout_s) as response:
                return response.status, dict(response.headers.items()), response.read()
        except urllib.error.HTTPError as err:
            return err.code, dict(err.headers.items()), err.read()
        except urllib.error.URLError as err:
            raise McpError(
                f"Cannot reach the BeamNG MCP server at {self.url}: {err.reason}. "
                "Start BeamNG.drive with the enableMcp setting on."
            ) from err


def _decode_body(content_type, data):
    text = data.decode("utf-8")
    if content_type.split(";")[0].strip().lower() == "text/event-stream":
        messages, lines = [], []
        for line in text.splitlines() + [""]:
            if line.startswith("data:"):
                lines.append(line[5:].lstrip(" "))
            elif line == "" and lines:
                messages.append(json.loads("\n".join(lines)))
                lines = []
        return messages
    decoded = json.loads(text)
    return decoded if isinstance(decoded, list) else [decoded]


class McpClient:
    def __init__(self, transport, client_name=CLIENT_NAME):
        self.transport = transport
        self.client_name = client_name
        self.session_id = None
        self.protocol_version = None
        self._ids = itertools.count(1)

    def _headers(self):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if self.protocol_version:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    def _post(self, message):
        body = json.dumps(message).encode("utf-8")
        status, headers, data = self.transport.send(body, self._headers())
        headers = {key.lower(): value for key, value in headers.items()}
        if headers.get("mcp-session-id"):
            self.session_id = headers["mcp-session-id"]
        return status, headers, data

    def request(self, method, params=None):
        request_id = next(self._ids)
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        status, headers, data = self._post(message)
        if status != 200:
            raise McpError(f"{method}: the server answered HTTP {status}: {data[:200]!r}")
        replies = [m for m in _decode_body(headers.get("content-type", ""), data) if m.get("id") == request_id]
        if not replies:
            raise McpError(f"{method}: the server sent no reply with id {request_id}.")
        reply = replies[0]
        if "error" in reply:
            error = reply["error"]
            raise McpError(f"{method}: JSON-RPC error {error.get('code')}: {error.get('message')}")
        return reply.get("result", {})

    def notify(self, method, params=None):
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        status, _, data = self._post(message)
        if status not in (200, 202):
            raise McpError(f"{method}: the server answered HTTP {status}: {data[:200]!r}")

    def initialize(self):
        result = self.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": self.client_name, "version": "1"},
        })
        self.protocol_version = result.get("protocolVersion", PROTOCOL_VERSION)
        self.notify("notifications/initialized")
        return result

    def list_tools(self):  # unused-ok: pre-existing when the slop gate went on
        return [tool["name"] for tool in self.request("tools/list").get("tools", [])]

    def call(self, tool, **arguments):
        result = self.request("tools/call", {"name": tool, "arguments": arguments})
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        if result.get("isError"):
            raise McpToolError(tool, text)
        return text


def lua_string(text):
    level = 0
    while "]" + "=" * level + "]" in text + "]":
        level += 1
    eq = "=" * level
    # Lua drops a newline that directly follows the opening bracket.
    lead = "\n" if text.startswith(("\n", "\r")) else ""
    return f"[{eq}[{lead}{text}]{eq}]"

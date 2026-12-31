"""Local echo service used as a subprocess and an HTTP peer by extension tests."""
import json
from http.server import BaseHTTPRequestHandler
import sys


def respond(request):
    method = request["method"]
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        result = dict(protocolVersion="2025-06-18", capabilities={"tools": {}},
                      serverInfo={"name": "fixture", "version": "1.0"})
    elif method == "tools/list":
        second = request["params"].get("cursor") == "second"
        schema = dict(type="object", properties={"text": {"type": "string"}}, required=["text"])
        result = dict(tools=[dict(name="length" if second else "echo", inputSchema=schema,
                                  description="Верни текст" if not second else "Посчитай символы")])
        if not second:
            result["nextCursor"] = "second"
    elif method == "tools/call":
        params = request["params"]
        text = params["arguments"]["text"]
        if params["name"] == "echo":
            result = dict(content=[dict(type="text", text="echo: " + text)])
        else:
            result = dict(structuredContent={"length": len(text)})
    else:
        raise ValueError(method)
    return dict(jsonrpc="2.0", id=request["id"], result=result)


class Peer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.events.append(request["method"])
        first = request["method"] == "initialize"
        if (self.headers.get("Authorization") != "Bearer local-test" or
                (not first and (self.headers.get("Mcp-Session-Id") != "demo" or
                                self.headers.get("MCP-Protocol-Version") != "2025-06-18"))):
            self.send_error(401)
            return
        response = respond(request)
        if not response:
            self.send_response(202)
            self.end_headers()
            return
        self.send_response(200)
        payload = json.dumps(response).encode()
        if first:
            self.send_header("Mcp-Session-Id", "demo")
            self.send_header("Content-Type", "application/json")
        else:
            self.send_header("Content-Type", "text/event-stream")
            payload = b': ping\n\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\n\ndata: ' + payload + b"\n\n"
        self.end_headers()
        self.wfile.write(payload)

    def do_DELETE(self):
        self.server.events.append("delete")
        self.send_response(204)
        self.end_headers()


if __name__ == "__main__":
    for line in sys.stdin.buffer:
        value = respond(json.loads(line))
        if value:
            print(json.dumps(value), flush=True)

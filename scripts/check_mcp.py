"""Call Microsoft Learn MCP using Streamable HTTP and print one documentation hit."""
import argparse
import json
from urllib.request import Request, urlopen

SERVER = "https://learn.microsoft.com/api/mcp"
QUERY = "Microsoft Edge DevTools IndexedDB Application tool view and refresh object store"


def rpc(method, params, headers, request_id=None):
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if request_id is not None:
        message["id"] = request_id
    request = Request(SERVER, json.dumps(message).encode(), headers, method="POST")
    with urlopen(request, timeout=30) as response:
        if request_id is None:
            return {}, response.headers.get("Mcp-Session-Id")
        if response.headers.get_content_type() == "text/event-stream":
            for line in response:
                if line.startswith(b"data:"):
                    reply = json.loads(line[5:])
                    if reply.get("id") == request_id:
                        break
            else:
                raise RuntimeError("MCP response did not contain the request ID")
        else:
            reply = json.load(response)
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["result"], response.headers.get("Mcp-Session-Id")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="print the full tools/call result")
    args = parser.parse_args()
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    init, session = rpc("initialize", {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "MusicMAI verification", "version": "1.0"}
    }, headers, 1)
    headers["MCP-Protocol-Version"] = init["protocolVersion"]
    if session:
        headers["Mcp-Session-Id"] = session
    rpc("notifications/initialized", {}, headers)
    tools, _ = rpc("tools/list", {}, headers, 2)
    tool = "microsoft_docs_search"
    if not any(item["name"] == tool for item in tools["tools"]):
        raise RuntimeError(f"MCP server did not advertise {tool}")
    result, _ = rpc("tools/call", {"name": tool, "arguments": {"query": QUERY}}, headers, 3)
    if result.get("isError") or not result.get("content"):
        raise RuntimeError(result)
    print(f"Server: {init['serverInfo']['name']} | {SERVER}")
    print(f"Protocol: {init['protocolVersion']}")
    print(f"tools/call: {tool}")
    print(f"query: {QUERY}")
    print("Result:")
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    structured = result.get("structuredContent", {}).get("results", [])
    if not structured:
        structured = json.loads(result["content"][0]["text"])
        if isinstance(structured, dict):
            structured = structured["results"]
    item = structured[0]
    print(item.get("title", ""))
    print(item.get("url") or item.get("contentUrl", ""))
    excerpt = " ".join((item.get("content") or item.get("excerpt") or "").split())
    print(" ".join(excerpt.split()[:24]))


if __name__ == "__main__":
    main()

# MCP Streamable HTTP – Python Example

This repository provides a server implementation of MCP (Model Context Protocol) **Streamable HTTP client and server** in Python, based on the specification:  📄 [MCP Streamable HTTP Spec](https://modelcontextprotocol.io/specification/2025-03-26/basic/transports#streamable-http).

Based on the following source: https://github.com/invariantlabs-ai/mcp-streamable-http/

## 🚀 Getting Started

### 1. Clone the Repository

### 2. Create virtual environment

```bash
python -m venv .venv
source .venv/bin/activate
pip install .
```

### 3. Set Up the Server

```bash
python mcp-server.py
```

By default, the server will start at `http://localhost:8123`.  
If you'd like to specify a different port, use the `--port` flag:

```bash
python mcp-server.py --port=9000
```

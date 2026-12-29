"""The Model Context Protocol endpoint, for chat assistants such as Claude.

``POST /mcp`` offers four read-only tools over the same read functions as the
REST API, under the same guard. ``protocol`` holds the rules of the protocol
versions served, ``tools`` the tools, ``projection`` how an answer is
shortened for a chat, and ``views`` the endpoint.
"""

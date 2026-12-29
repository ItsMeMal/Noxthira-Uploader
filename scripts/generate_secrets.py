#!/usr/bin/env python3
"""Print fresh secrets for a new Noxthira Uploader deployment."""

import base64
import secrets


if __name__ == "__main__":
    encryption_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    print("MCP_PATH_SECRET=" + secrets.token_urlsafe(48))
    print("TOKEN_ENCRYPTION_KEY=" + encryption_key)

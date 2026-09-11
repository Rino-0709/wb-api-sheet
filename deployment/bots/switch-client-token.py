"""Validate a replacement Telegram identity before updating runtime configuration.

Read the token from stdin, never from command-line arguments. Stop the old
polling service before applying changes; restart services after both hosts agree.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import urllib.request

from dotenv import set_key


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected", required=True)
    parser.add_argument("--env", type=Path)
    parser.add_argument("--group")
    parser.add_argument("--recovery-json", type=Path)
    args = parser.parse_args()
    token = sys.stdin.read().strip().lstrip("\ufeff").strip()
    if not token or any(c.isspace() for c in token):
        raise ValueError("Invalid token format")
    results = {}
    for method in ("getMe", "getWebhookInfo"):
        with urllib.request.urlopen(
            f"https://api.telegram.org/bot{token}/{method}", timeout=20,
        ) as response:
            result = json.load(response)
        if not result.get("ok"):
            raise ValueError("Telegram validation failed")
        results[method] = result["result"]
    username = results["getMe"]["username"]
    if username.lower() != args.expected.lstrip("@").lower():
        raise ValueError("Unexpected Telegram identity")
    if results["getWebhookInfo"].get("url"):
        raise ValueError("Active webhook; refusing to switch polling")
    if args.env:
        if not args.env.is_file():
            raise ValueError("Existing runtime configuration required")
        set_key(str(args.env), "BOT_TOKEN", token)
        if args.group:
            import grp
            os.chown(args.env, 0, grp.getgrnam(args.group).gr_gid)
            os.chmod(args.env, 0o640)
    if args.recovery_json:
        data = json.loads(args.recovery_json.read_text())
        data["client_token"] = token
        # The local recovery directory must already have restricted ACLs.
        temporary = args.recovery_json.with_suffix(".tmp")
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream)
        os.replace(temporary, args.recovery_json)
    print(f"Validated @{username}; webhook absent; configured={bool(args.env)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # HTTP exceptions can include the token-bearing URL.
        raise SystemExit("Token switch failed: " + type(error).__name__) from None

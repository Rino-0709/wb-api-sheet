"""Local deployment helper. Validate Telegram tokens and write selected secrets.

The output MUST be a protected path outside the repository, never a release file.
"""
import argparse
import json
import os
from pathlib import Path
import urllib.request
from dotenv import dotenv_values


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("recovery_directory", type=Path)
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[2]
    output = args.recovery_directory.resolve() / "bots-provision.json"
    if output.is_relative_to(repo):
        raise SystemExit("Secrets must remain outside the repository")
    client = dotenv_values(repo / "telegramBot/.env")
    admin = dotenv_values(repo / "adminTelegramBot/.env")
    data = dict(dotenv_values(args.recovery_directory / "worker-77.91.115.226.txt"))
    data.pop("ROOT_PASSWORD", None)
    for label, env in (("client", client), ("admin", admin)):
        token = env.get("BOT_TOKEN")
        if not token:
            raise SystemExit("Missing Telegram token for " + label)
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getMe", timeout=20) as response:
                result = json.load(response)
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getWebhookInfo", timeout=20) as response:
                webhook = json.load(response)
        except Exception:
            raise SystemExit("Telegram credential/network check failed for " + label) from None
        if not result.get("ok") or webhook.get("result", {}).get("url"):
            raise SystemExit("Invalid token or active webhook for " + label)
        print(label + ": @" + result["result"]["username"])
        data[label + "_token"] = token
    data.update(admin_ids=admin.get("ADMIN_TELEGRAM_IDS", ""),
                admin_usernames=admin.get("ADMIN_TELEGRAM_USERNAMES", "rino0709"),
                support=client.get("SUPPORT_USERNAME", "rino0709"))
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(data, stream)
    print("Selected secrets saved outside Git; historical server settings were not copied")


if __name__ == "__main__":
    main()

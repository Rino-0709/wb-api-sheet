"""Rotate the original two pilot grants into one non-expiring BrandMart grant.

Run once as root on the confirmed host AFTER deploying nullable grant expiry.
Only reads business DB; generated credentials never enter stdout or source.
"""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import tempfile
from datetime import datetime, timezone
import urllib.error
import urllib.request

import asyncpg

CONFIG = Path("/etc/primeseller-web")
ACCESS = Path("/root/primeseller-web-pilot-access.json")


def atomic_json(path, data, uid, gid, mode):
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=".pilot-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            os.fchmod(file.fileno(), mode)
            os.fchown(file.fileno(), uid, gid)
            json.dump(data, file, indent=2)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def api(path, token):
    request = urllib.request.Request("http://127.0.0.1:8011/api/web/v1" + path,
                                     headers={"Authorization": "Bearer " + token})
    try:
        response = urllib.request.urlopen(request, timeout=15)
    except urllib.error.HTTPError as error:
        response = error
    return response.status, json.loads(response.read())


async def main():
    if os.geteuid() != 0 or socket.gethostname() != "31562.example.ru":
        raise SystemExit("Unexpected host/user")
    path = CONFIG / "grants.json"
    original = json.loads(path.read_text())
    access = json.loads(ACCESS.read_text())
    if len(original["grants"]) != 2 or len(access["accounts"]) != 2:
        raise SystemExit("Expected original two grants; refusing implicit re-rotation")
    env = dict(line.split("=", 1) for line in (CONFIG / "web-api.env").read_text().splitlines() if line)
    connection = await asyncpg.connect(env["WEB_API_DATABASE_URL"], command_timeout=10)
    try:
        cabinet = await connection.fetchrow("SELECT id,cabinet_name,telegram_id FROM public.user_sheets WHERE id=2")
    finally:
        await connection.close()
    if not cabinet or cabinet["cabinet_name"].strip().casefold() != "brandmart":
        raise SystemExit("Cabinet 2 is not BrandMart; no access changes made")
    candidates = [g for g in original["grants"] if 2 in g["cabinet_ids"] and g["owner_telegram_id"] == cabinet["telegram_id"]]
    if len(candidates) != 1:
        raise SystemExit("Unexpected BrandMart owner scope")
    if {hashlib.sha256(a["token"].encode()).hexdigest() for a in access["accounts"]} != {g["token_sha256"] for g in original["grants"]}:
        raise SystemExit("Access recovery file does not match current grants")
    token = secrets.token_urlsafe(48)
    grant = {**candidates[0], "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
             "organization_name": "BrandMart pilot", "cabinet_ids": [2], "expires_at": None}
    issued = {"base_url": access["base_url"], "accounts": [{
        "organization_id": grant["organization_id"], "cabinet_ids": ["cab_2"], "token": token, "expires_at": None,
    }]}
    backup = Path("/root/primeseller-web-before-brandmart-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    backup.mkdir(mode=0o700)
    shutil.copy2(path, backup / "grants.json")
    shutil.copy2(ACCESS, backup / "access.json")
    permissions = path.stat()
    atomic_json(ACCESS, issued, 0, 0, 0o600)
    atomic_json(path, {"grants": [grant]}, permissions.st_uid, permissions.st_gid, 0o640)
    for old in access["accounts"]:
        assert api("/auth/me", old["token"])[0] == 401, "An old token is still accepted"
    status, me = api("/auth/me", token)
    assert status == 200 and me["data"]["expires_at"] is None, "New non-expiring access failed"
    root = "/organizations/" + grant["organization_id"]
    status, cabinets = api(root + "/cabinets", token)
    assert status == 200 and [c["id"] for c in cabinets["data"]["items"]] == ["cab_2"]
    for forbidden in [1, 3, 4, 5, 6]:
        assert api(root + f"/cabinets/cab_{forbidden}", token)[0] == 404
    print("One non-expiring BrandMart-only grant active; both previous tokens revoked; other cabinets denied.")
    print("Revoked credential backup:", backup)


if __name__ == "__main__":
    asyncio.run(main())

"""Keep one encrypted off-server dump, replacing only after successful transfer.

The bot host has no decryption key. Source metadata prevents repeated downloads.
"""
import fcntl
import json
import os
from pathlib import Path
import resource
import shutil
import subprocess

DIRECTORY = Path("/var/backups/wbstatistic")
TARGET = DIRECTORY / "wbstatistic_latest.dump.age"
META = DIRECTORY / "source.json"
SSH = ["ssh", "-T", "-i", "/root/wb-backup/pull_key",
       "-o", "UserKnownHostsFile=/etc/wbstatistic/known_hosts",
       "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
       "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=20",
       "-o", "ServerAliveCountMax=3", "root@77.91.115.226"]


def source_info():
    return json.loads(subprocess.check_output(SSH + ["info"], timeout=60))


def pull():
    DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (DIRECTORY / ".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = source_info()
        if TARGET.exists() and META.exists() and json.loads(META.read_text()) == info:
            print("Source unchanged; existing encrypted copy retained")
            return
        size = info["size"]
        limit = size + max(1024 * 1024, size // 50)
        if size <= 0 or shutil.disk_usage(DIRECTORY).free < limit + 2 * 1024**3:
            raise RuntimeError("Empty source or insufficient space; previous copy retained")
        temporary = DIRECTORY / ".download.tmp"
        try:
            def bound_output():
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
            with temporary.open("wb") as output:
                os.chmod(temporary, 0o600)
                subprocess.run(SSH + ["download"], stdout=output, check=True,
                               timeout=1800, preexec_fn=bound_output)
                output.flush()
                os.fsync(output.fileno())
            with temporary.open("rb") as stream:
                if stream.read(22) != b"age-encryption.org/v1\n"[:22]:
                    raise RuntimeError("Invalid encrypted backup header")
            if temporary.stat().st_size <= size or source_info() != info:
                raise RuntimeError("Source changed or transfer incomplete; retry later")
            os.replace(temporary, TARGET)
            metadata_tmp = DIRECTORY / ".source.tmp"
            metadata_tmp.write_text(json.dumps(info))
            os.chmod(metadata_tmp, 0o600)
            os.replace(metadata_tmp, META)
            directory_fd = os.open(DIRECTORY, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
            print("Encrypted off-server copy updated successfully")
        finally:
            temporary.unlink(missing_ok=True)


if __name__ == "__main__":
    pull()

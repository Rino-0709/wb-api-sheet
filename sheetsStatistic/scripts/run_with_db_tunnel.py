import argparse
import os
import select
import shlex
import socket
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import paramiko
except ModuleNotFoundError:
    base_site = Path(sys.base_prefix) / "Lib" / "site-packages"
    if base_site.exists() and str(base_site) not in sys.path:
        sys.path.append(str(base_site))
    import paramiko


ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


class _TunnelHandler(socketserver.BaseRequestHandler):
    chain_host = "127.0.0.1"
    chain_port = 5432
    transport = None

    def handle(self) -> None:
        channel = None
        try:
            channel = self.transport.open_channel(
                "direct-tcpip",
                (self.chain_host, self.chain_port),
                self.request.getpeername(),
            )
        except Exception:
            return

        if channel is None:
            return

        try:
            while True:
                readers, _, _ = select.select([self.request, channel], [], [])
                if self.request in readers:
                    data = self.request.recv(1024)
                    if not data:
                        break
                    channel.sendall(data)
                if channel in readers:
                    data = channel.recv(1024)
                    if not data:
                        break
                    self.request.sendall(data)
        finally:
            channel.close()
            self.request.close()


class _ReusableTCPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def _start_tunnel(
    ssh_host: str,
    ssh_port: int,
    ssh_user: str,
    ssh_password: str,
    local_host: str,
    local_port: int,
    remote_host: str,
    remote_port: int,
):
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        ssh_host,
        port=ssh_port,
        username=ssh_user,
        password=ssh_password,
        timeout=20,
    )

    handler = type(
        "ForwardHandler",
        (_TunnelHandler,),
        {
            "chain_host": remote_host,
            "chain_port": remote_port,
            "transport": client.get_transport(),
        },
    )
    server = _ReusableTCPServer((local_host, local_port), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return client, server


def _wait_for_port(host: str, port: int, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return
        except OSError as exc:
            last_error = exc
            time.sleep(0.1)
    if last_error is not None:
        raise last_error
    raise TimeoutError(f"Timed out waiting for {host}:{port}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ssh-host", required=True)
    parser.add_argument("--ssh-port", type=int, default=22)
    parser.add_argument("--ssh-user", required=True)
    parser.add_argument("--ssh-password", required=True)
    parser.add_argument("--local-host", default="127.0.0.1")
    parser.add_argument("--local-port", type=int, default=5433)
    parser.add_argument("--remote-host", default="127.0.0.1")
    parser.add_argument("--remote-port", type=int, default=5432)
    parser.add_argument(
        "--workdir",
        default=str(ROOT_DIR),
        help="Working directory for the wrapped command.",
    )
    parser.add_argument(
        "command",
        nargs=argparse.REMAINDER,
        help="Command to run after '--'.",
    )
    args = parser.parse_args()

    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise SystemExit("No wrapped command provided.")

    print(
        f"Opening DB tunnel {args.local_host}:{args.local_port} -> "
        f"{args.remote_host}:{args.remote_port} via {args.ssh_host}:{args.ssh_port}"
    )
    client, server = _start_tunnel(
        ssh_host=args.ssh_host,
        ssh_port=args.ssh_port,
        ssh_user=args.ssh_user,
        ssh_password=args.ssh_password,
        local_host=args.local_host,
        local_port=args.local_port,
        remote_host=args.remote_host,
        remote_port=args.remote_port,
    )
    try:
        _wait_for_port(args.local_host, args.local_port)
        env = os.environ.copy()
        env["DB_HOST"] = args.local_host
        env["DB_PORT"] = str(args.local_port)
        print(f"Running wrapped command: {shlex.join(command)}")
        result = subprocess.run(command, cwd=args.workdir, env=env)
        return result.returncode
    finally:
        server.shutdown()
        server.server_close()
        client.close()
        print("DB tunnel closed.")


if __name__ == "__main__":
    raise SystemExit(main())

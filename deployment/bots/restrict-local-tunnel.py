"""Persistently restrict the bot host's loopback tunnel ports by Linux UID."""
import pwd
import subprocess


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


if __name__ == "__main__":
    chain = "WB_BOT_TUNNEL"
    allowed = [0, pwd.getpwnam("wbclient").pw_uid, pwd.getpwnam("wbadmin").pw_uid]
    exists = subprocess.run(["iptables", "-w", "-S", chain], capture_output=True).returncode == 0
    if not exists:
        run("iptables", "-w", "-N", chain)
    # iptables-restore updates this chain atomically without touching UFW rules.
    rules = ["*filter", f"-F {chain}"]
    rules.extend(f"-A {chain} -m owner --uid-owner {uid} -j RETURN" for uid in allowed)
    rules.extend([f"-A {chain} -p tcp -j REJECT --reject-with tcp-reset", "COMMIT", ""])
    run("iptables-restore", "--wait", "--noflush", input="\n".join(rules), text=True)
    match = ["OUTPUT", "-d", "127.0.0.1/32", "-p", "tcp", "-m", "multiport",
             "--dports", "15432,18000", "-j", chain]
    if subprocess.run(["iptables", "-w", "-C", *match], capture_output=True).returncode:
        run("iptables", "-w", "-I", "OUTPUT", "1", *match[1:])
    print("Tunnel ports restricted to bot UIDs and root")

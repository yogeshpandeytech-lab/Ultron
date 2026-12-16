#!/usr/bin/env python3
"""
Redis Controller Script
======================
Controls the local Redis server running inside WSL.
Enforces privacy and zero-leak requirements:
- Binds strictly to 127.0.0.1
- Working directory set to /tmp (zero dump files inside repository)
- Persistence completely disabled (--save "" --appendonly no)
- Requires password from .env
"""
import os
import re
import subprocess
import sys

def get_redis_password(env_path: str) -> str:
    pwd = ""
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("REDIS_URL="):
                    m = re.search(r"redis://:([^@]+)@", line)
                    if m:
                        pwd = m.group(1)
    return pwd

def main():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env_path = os.path.join(repo_root, "BotBackend", ".env")
    pwd = get_redis_password(env_path)

    # Shutdown existing redis instance if running
    subprocess.run(["wsl", "redis-cli", "-a", pwd, "shutdown"], capture_output=True, text=True)

    # Start redis in WSL with --dir /tmp and zero persistence
    cmd = [
        "wsl",
        "redis-server",
        "--daemonize", "yes",
        "--bind", "127.0.0.1",
        "--dir", "/tmp",
        "--save", "",
        "--appendonly", "no",
        "--requirepass", pwd,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        print("Failed to start Redis:", res.stderr)
        return 1

    print("Redis daemonized in WSL with --dir /tmp and persistence disabled.")
    # Verify config
    for param in ["save", "appendonly", "bind", "protected-mode", "dir"]:
        r = subprocess.run(["wsl", "redis-cli", "-a", pwd, "config", "get", param], capture_output=True, text=True)
        lines = [l.strip() for l in r.stdout.splitlines() if not l.startswith("Warning:")]
        print(f"CONFIG GET {param}: {lines}")
    return 0

if __name__ == "__main__":
    sys.exit(main())

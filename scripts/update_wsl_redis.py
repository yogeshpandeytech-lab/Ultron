import re
import os
import subprocess

env_path = "/mnt/c/Users/hp/Desktop/jarvesh/BotBackend/.env"
if not os.path.exists(env_path):
    env_path = "C:/Users/hp/Desktop/jarvesh/BotBackend/.env"

with open(env_path, "r", encoding="utf-8") as f:
    env_content = f.read()

m = re.search(r"^REDIS_PASSWORD=(.+)$", env_content, re.M)
if not m:
    raise RuntimeError("REDIS_PASSWORD not found in .env")
password = m.group(1).strip()

conf_path = "/etc/redis/redis.conf"
with open(conf_path, "r", encoding="utf-8") as f:
    conf = f.read()

lines = []
for line in conf.splitlines():
    stripped = line.strip()
    if stripped.startswith("save ") or stripped == 'save ""':
        lines.append("# " + line)
    elif stripped.startswith("bind "):
        lines.append("bind 127.0.0.1")
    elif stripped.startswith("appendonly "):
        lines.append("appendonly no")
    elif stripped.startswith("requirepass "):
        continue
    else:
        lines.append(line)

lines.append('save ""')
lines.append(f"requirepass {password}")

with open(conf_path, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")

# Remove any dump.rdb
dump_path = "/var/lib/redis/dump.rdb"
if os.path.exists(dump_path):
    os.remove(dump_path)

print("SUCCESS: /etc/redis/redis.conf updated and dump.rdb cleaned.")


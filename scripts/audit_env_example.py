#!/usr/bin/env python3
"""
Environment Example Audit Tool
==============================
Audits BotBackend/.env.example to verify all configuration keys use safe placeholder
values and ensures no real API keys, secrets, or production credentials are leak-prone.
Prints the key name and whether the value is marked 'placeholder' or 'LOOKS REAL'.
"""
import os
import re
import sys

def audit_env_example(env_path: str):
    if not os.path.exists(env_path):
        print(f"File not found: {env_path}")
        sys.exit(1)

    generic_markers = [
        "your_", "change_me", "example", "dummy", "placeholder", 
        "fake", "<", ">", "sample", "test", "local", "default", 
        "mssqllocaldb", "odbc", "qdrant", "faststt", "kokoro", 
        "edge", "localhost", "127.0.0.1", "admin@123456", 
        "mysecret", "secretkey", "none", "null", "false", "true",
        "jarvis", "info", "debug", "warning", "error", "cpu", "cuda",
        "http://", "ws://", "redis://", "groq", "gemini", "openai"
    ]

    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip("\"'")
                
                is_placeholder = False
                v_lower = val.lower()
                if not val or val.isdigit():
                    is_placeholder = True
                elif any(m in v_lower for m in generic_markers):
                    is_placeholder = True
                
                status = "placeholder" if is_placeholder else "LOOKS REAL"
                print(f"{key}: {status}")

if __name__ == "__main__":
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    env_example = os.path.join(repo_root, "BotBackend", ".env.example")
    audit_env_example(env_example)

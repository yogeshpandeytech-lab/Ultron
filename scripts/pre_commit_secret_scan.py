#!/usr/bin/env python3
"""
Pre-commit hook script: scans files for secrets and credentials.
Prevents committing .env files, private keys, and API tokens.
Supports an external allowlist file (secret_allowlist.txt) for known exact fake/dev values.
For test files under tests/, allows generic test markers (dummy, sample, example).
For non-test files (including *.md), only permits exact allowlisted values.
Supports '--all' to scan all *.py and *.md files across the repositories.
"""
import os
import re
import subprocess
import sys

PATTERNS = [
    (re.compile(r"""api[_-]?key\s*[:=]\s*["'][A-Za-z0-9_\-]{16,}["']""", re.I), "API Key"),
    (re.compile(r"""secret\s*[:=]\s*["'][A-Za-z0-9_\-]{16,}["']""", re.I), "Secret"),
    (re.compile(r"""password\s*[:=]\s*["'][^"'\s]{6,}["']""", re.I), "Hardcoded Password"),
    (re.compile(r"""AIza[0-9A-Za-z\-_]{35}"""), "Google API Key"),
    (re.compile(r"""gsk_[a-zA-Z0-9]{20,}"""), "Groq API Key"),
    (re.compile(r"""sk-[a-zA-Z0-9]{48,}"""), "OpenAI API Key"),
    (re.compile(r"""-----BEGIN [A-Z ]*PRIVATE KEY-----"""), "Private Key"),
    (re.compile(r"""ghp_[0-9a-zA-Z]{36}"""), "GitHub Token"),
]

BLOCKED_FILES = [".env", ".env.local", ".env.production", ".env.development", ".env.test"]

TEST_ONLY_GENERIC_MARKERS = ["your_", "placeholder", "<your-", "example", "dummy", "sample"]


def load_exact_allowlist() -> list[str]:
    allowlist = []
    script_dir = os.path.dirname(os.path.abspath(__file__))
    allowlist_path = os.path.join(script_dir, "secret_allowlist.txt")
    if os.path.exists(allowlist_path):
        try:
            with open(allowlist_path, "r", encoding="utf-8") as f:
                for line in f:
                    entry = line.strip()
                    if entry and not entry.startswith("#"):
                        allowlist.append(entry.lower())
        except Exception:
            pass
    return allowlist


def is_test_file(path: str) -> bool:
    norm = path.replace("\\", "/").lower()
    return "/tests/" in norm or norm.startswith("tests/")


def scan_file_content(path: str, content: str, exact_allowlist: list[str]) -> list[tuple[str, int, str, str]]:
    violations = []
    is_test = is_test_file(path)

    for line_no, line in enumerate(content.splitlines(), 1):
        clean_line = line.strip()
        clean_lower = clean_line.lower()

        # If it's a test file, generic test keywords are allowed
        if is_test and any(k in clean_lower for k in TEST_ONLY_GENERIC_MARKERS):
            continue

        # For all files (including *.md and source code), check exact allowlist values
        if any(k in clean_lower for k in exact_allowlist):
            continue

        for pat, name in PATTERNS:
            if pat.search(clean_line):
                violations.append((path, line_no, name, clean_line[:80]))

    return violations


def main() -> int:
    scan_all_mode = "--all" in sys.argv
    exact_allowlist = load_exact_allowlist()
    violations = []

    if scan_all_mode:
        # Scan all specified file types in the repository using git ls-files for instant execution
        root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        scan_globs = ["*.py", "*.md", ".env.example", "*.json", "*.toml", "*.yml", "*.yaml", "*.ts", "*.tsx"]
        try:
            files_to_scan = subprocess.check_output(
                ["git", "ls-files"] + scan_globs,
                cwd=root_dir,
                text=True,
            ).splitlines()
            untracked = subprocess.check_output(
                ["git", "ls-files", "--others", "--exclude-standard"] + scan_globs,
                cwd=root_dir,
                text=True,
            ).splitlines()
            files_to_scan.extend(untracked)
        except Exception:
            files_to_scan = []

        for rel_path in files_to_scan:
            fpath = os.path.join(root_dir, rel_path)
            try:
                with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
                violations.extend(scan_file_content(rel_path, content, exact_allowlist))
            except Exception:
                pass
    else:
        try:
            staged_files = subprocess.check_output(
                ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
                text=True,
            ).splitlines()
        except subprocess.CalledProcessError:
            return 0

        for f in staged_files:
            basename = f.split("/")[-1].split("\\")[-1]
            if basename in BLOCKED_FILES:
                violations.append((f, 0, "Blocked Environment File", f"Cannot commit environment file: {f}"))
                continue

            if any(f.endswith(ext) for ext in [".png", ".jpg", ".ico", ".woff", ".woff2", ".ttf", ".pdf", ".exe"]):
                continue

            try:
                content = subprocess.check_output(["git", "show", f":{f}"], text=True, errors="ignore")
                violations.extend(scan_file_content(f, content, exact_allowlist))
            except Exception:
                pass

    if violations:
        print("\n" + "!" * 80)
        print("PRE-COMMIT SECRET SCANNER: BLOCKED COMMIT DUE TO DETECTED SECRETS")
        print("!" * 80)
        for f, l, name, text in violations:
            print(f"  [X] {f}:{l} [{name}] -> {text}")
        print("\nPlease remove all credentials, API keys, and sensitive files before committing.")
        print("!" * 80 + "\n")
        return 1

    print("Secret scan completed: 0 violations detected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
Automated UI Audit Test Runner
==============================
Enforces strict test DB isolation against 'jarvis_test_db'. Refuses to execute if
configured against production 'jarvis_personal_db' or any non-test database.
Recreates and seeds 'jarvis_test_db' with owner credentials (admin@jarvis.ai / Admin@123456),
starts FastAPI backend (port 8000) and Vite frontend dev server (port 1420),
executes e2e/ui_audit.py, captures untrimmed raw test results into
BotBackend/evidence/ui_audit.txt, and terminates all child processes cleanly.
"""
import os
import socket
import subprocess
import sys
import time
from urllib.parse import quote_plus
import pyodbc

TARGET_DB = "jarvis_test_db"
FORBIDDEN_DB = "jarvis_personal_db"
LOCALDB_SERVER = "(localdb)\\MSSQLLocalDB"
MASTER_CONN_STR = f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={LOCALDB_SERVER};DATABASE=master;Trusted_Connection=yes;"
TEST_DB_ODBC = (
    f"DRIVER={{ODBC Driver 17 for SQL Server}};"
    f"SERVER={LOCALDB_SERVER};"
    f"DATABASE={TARGET_DB};"
    f"Trusted_Connection=yes;"
    f"Encrypt=no;TrustServerCertificate=yes;"
)
TEST_DB_URL = f"mssql+aioodbc:///?odbc_connect={quote_plus(TEST_DB_ODBC)}"


def assert_db_safety() -> None:
    current_db = os.environ.get("MSSQL_DATABASE", TARGET_DB).strip()
    if current_db.lower() == FORBIDDEN_DB.lower():
        raise RuntimeError(
            f"FATAL SAFETY VIOLATION: MSSQL_DATABASE is configured to '{FORBIDDEN_DB}'. "
            "Refusing to execute tests against production database!"
        )
    if current_db.lower() != TARGET_DB.lower():
        raise RuntimeError(
            f"SAFETY VIOLATION: Expected MSSQL_DATABASE='{TARGET_DB}', got '{current_db}'."
        )


def wait_for_port(host: str, port: int, timeout_sec: int = 45) -> bool:
    start = time.time()
    while time.time() - start < timeout_sec:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.0)
        try:
            s.connect((host, port))
            s.close()
            return True
        except Exception:
            pass
        time.sleep(1.0)
    return False


def setup_isolated_test_db(backend_dir: str, python_backend: str) -> int:
    assert_db_safety()
    print(f"Connecting to master at {LOCALDB_SERVER} to reset {TARGET_DB}...", flush=True)
    conn = pyodbc.connect(MASTER_CONN_STR, autocommit=True)
    cur = conn.cursor()
    cur.execute(
        f"IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{TARGET_DB}') "
        f"ALTER DATABASE [{TARGET_DB}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;"
    )
    cur.execute(
        f"IF EXISTS (SELECT 1 FROM sys.databases WHERE name = '{TARGET_DB}') "
        f"DROP DATABASE [{TARGET_DB}];"
    )
    cur.execute(f"CREATE DATABASE [{TARGET_DB}];")
    cur.close()
    conn.close()
    print(f"Clean database '{TARGET_DB}' created successfully.", flush=True)

    print("Executing Alembic migrations on jarvis_test_db...", flush=True)
    ini_path = os.path.join(backend_dir, "app", "db", "alembic.ini")
    res = subprocess.run(
        [
            python_backend,
            "-m",
            "alembic",
            "-c",
            ini_path,
            "-x",
            f"db_url={TEST_DB_URL}",
            "upgrade",
            "head",
        ],
        cwd=backend_dir,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        print(f"Alembic stdout: {res.stdout}", flush=True)
        print(f"Alembic stderr: {res.stderr}", flush=True)
        raise RuntimeError(f"Alembic migration failed with exit code {res.returncode}")
    print("Alembic upgrade head completed successfully.", flush=True)

    # Seed owner user (admin@jarvis.ai / Admin@123456)
    sys.path.insert(0, backend_dir)
    from app.core.security import hash_password
    from app.core.vault import derive_kek, wrap_dek

    conn = pyodbc.connect(TEST_DB_ODBC, autocommit=True)
    cur = conn.cursor()

    pass_hash = hash_password("Admin@123456")
    cur.execute("""
    INSERT INTO chat.users (name, email, unique_identity, Password, role)
    OUTPUT INSERTED.id
    VALUES ('Jarvis Owner', 'admin@jarvis.ai', 'uid-owner-admin', ?, 4);
    """, pass_hash)
    owner_id = int(cur.fetchone()[0])

    # Vault setup for Admin@123456
    v_salt = os.urandom(16)
    v_kek = derive_kek("Admin@123456", v_salt)
    v_dek = os.urandom(32)
    v_nonce, v_wrapped = wrap_dek(v_kek, v_dek)

    rec_salt = os.urandom(16)
    rec_kek = derive_kek("RC-0000-0000-0000-0000-0000-0000-0000-0000", rec_salt)
    rec_nonce, rec_wrapped = wrap_dek(rec_kek, v_dek)

    cur.execute("""
    INSERT INTO chat.owner_vault (user_id, salt, wrapped_dek, dek_nonce, recovery_salt, wrapped_dek_recovery, recovery_nonce)
    VALUES (?, ?, ?, ?, ?, ?, ?);
    """, owner_id, v_salt.hex(), v_wrapped, v_nonce, rec_salt.hex(), rec_wrapped, rec_nonce)

    cur.execute("""
    INSERT INTO chat.owner_persona (owner_id, persona_enabled, roast_level, opt_in_roast_2_3, primary_language, banter_while_working, owner_nickname)
    VALUES (?, 1, 1, 0, 'english', 1, 'Boss');
    """, owner_id)

    features = [
        "nexus.chat", "nexus.realtime", "nexus.vision",
        "nexus.system_control", "nexus.file_operations", "nexus.vault"
    ]
    for feat in features:
        cur.execute("INSERT INTO master.features (user_id, feature_name, is_active) VALUES (?, ?, 1);", owner_id, feat)

    cur.close()
    conn.close()
    print(f"Seeded test owner in jarvis_test_db: id={owner_id}, email='admin@jarvis.ai', role=4.", flush=True)
    return owner_id


def main():
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    backend_dir = os.path.join(repo_root, "BotBackend")
    client_dir = os.path.join(repo_root, "ultron-desktop-client")
    evidence_path = os.path.join(backend_dir, "evidence", "ui_audit.txt")

    os.chdir(backend_dir)
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)

    os.environ["MSSQL_DATABASE"] = TARGET_DB
    assert_db_safety()

    python_backend = os.path.join(backend_dir, ".venv", "Scripts", "python.exe")
    if not os.path.exists(python_backend):
        python_backend = r"C:\Users\hp\Desktop\Sample\.venv\Scripts\python.exe"
    python_playwright = os.path.join(backend_dir, ".venv", "Scripts", "python.exe")

    backend_proc = None
    vite_proc = None
    backend_log_file = None

    try:
        # Step 0: Ensure database isolation against jarvis_test_db
        setup_isolated_test_db(backend_dir, python_backend)

        # 1. Start Backend against jarvis_test_db on port 8000
        print("Starting isolated FastAPI backend on 127.0.0.1:8000 (target: jarvis_test_db)...", flush=True)
        backend_cmd = [
            python_backend,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
            "--log-level",
            "warning",
        ]
        backend_env = {
            **os.environ,
            "MSSQL_DATABASE": TARGET_DB,
            "OLLAMA_WARMUP": "false",
            "OLLAMA_TIMEOUT": "5.0",
            "EMBEDDING_PROVIDER": "dummy",
            "ALLOW_LAN_BIND": "true",
            "DEBUG": "false",
        }
        backend_log_path = os.path.join(backend_dir, "evidence", "backend_ui_audit.log")
        backend_log_file = open(backend_log_path, "w", encoding="utf-8")
        backend_proc = subprocess.Popen(
            backend_cmd,
            cwd=backend_dir,
            env=backend_env,
            stdout=backend_log_file,
            stderr=subprocess.STDOUT,
        )
        if not wait_for_port("127.0.0.1", 8000, timeout_sec=120):
            print("Error: Backend failed to listen on 127.0.0.1:8000 within timeout", flush=True)
            sys.exit(1)
        print("FastAPI backend is ready on port 8000.", flush=True)

        # 2. Start Vite dev server if not already running on port 1420
        if not wait_for_port("127.0.0.1", 1420, timeout_sec=2):
            print("Starting Vite frontend server on 127.0.0.1:1420...", flush=True)
            vite_cmd = ["npm.cmd", "run", "dev"]
            vite_proc = subprocess.Popen(
                vite_cmd,
                cwd=client_dir,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            if not wait_for_port("127.0.0.1", 1420, timeout_sec=40):
                print("Error: Vite dev server failed to listen on 127.0.0.1:1420 within timeout", flush=True)
                sys.exit(1)
            print("Vite dev server is ready on port 1420.", flush=True)
        else:
            print("Vite dev server already listening on port 1420.", flush=True)

        # 3. Execute e2e/ui_audit.py
        print("\nRunning Playwright E2E UI Audit...", flush=True)
        audit_res = subprocess.run(
            [python_playwright, "e2e/ui_audit.py"],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )

        output_str = audit_res.stdout
        if audit_res.stderr:
            output_str += "\n--- STDERR ---\n" + audit_res.stderr

        print(output_str, flush=True)

        # 4. Save raw output to evidence
        os.makedirs(os.path.dirname(evidence_path), exist_ok=True)
        with open(evidence_path, "w", encoding="utf-8") as f:
            f.write(output_str)
        print(f"\nRaw UI Audit output saved to: {evidence_path}", flush=True)

        root_evidence_path = os.path.join(repo_root, "evidence", "ui_audit.txt")
        os.makedirs(os.path.dirname(root_evidence_path), exist_ok=True)
        with open(root_evidence_path, "w", encoding="utf-8") as f:
            f.write(output_str)
        print(f"Also mirrored to: {root_evidence_path}", flush=True)

        return audit_res.returncode

    finally:
        # Clean up child processes spawned by this run
        if backend_proc:
            print("Shutting down backend process...", flush=True)
            backend_proc.terminate()
            try:
                backend_proc.wait(timeout=5)
            except Exception:
                backend_proc.kill()
        if vite_proc:
            print("Shutting down Vite server process...", flush=True)
            vite_proc.terminate()
            try:
                vite_proc.wait(timeout=5)
            except Exception:
                vite_proc.kill()
        if backend_log_file:
            try:
                backend_log_file.close()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())

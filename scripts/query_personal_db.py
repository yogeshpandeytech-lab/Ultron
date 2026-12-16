#!/usr/bin/env python3
"""
Read-only diagnostic script to inspect chat.user_bot_chat rows written to
production 'jarvis_personal_db' during earlier unisolated UI audits.

Guarantees:
- Strictly read-only: executes SELECT COUNT(*), MIN(sended_at), MAX(sended_at) only.
- Zero data modification, zero deletion, and never prints private message content.
"""
import pyodbc

conn_str = (
    "DRIVER={ODBC Driver 17 for SQL Server};"
    "SERVER=(localdb)\\MSSQLLocalDB;"
    "DATABASE=jarvis_personal_db;"
    "Trusted_Connection=yes;"
)

conn = pyodbc.connect(conn_str)
cur = conn.cursor()
query = (
    "SELECT COUNT(*), "
    "CONVERT(VARCHAR(35), MIN(sended_at), 120), "
    "CONVERT(VARCHAR(35), MAX(sended_at), 120) "
    "FROM chat.user_bot_chat "
    "WHERE msg LIKE '%automated UI audit%' OR msg LIKE '%Hello Jarvis%';"
)
cur.execute(query)
row = cur.fetchone()
print(f"Personal DB chat.user_bot_chat audit rows count: {row[0]}")
print(f"Min sended_at date: {row[1]}")
print(f"Max sended_at date: {row[2]}")
cur.close()
conn.close()

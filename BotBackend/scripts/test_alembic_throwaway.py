import pyodbc
from alembic import command
from alembic.config import Config

DB_NAME = "jarvis_throwaway_alembic_fresh"
MASTER_CONN = "DRIVER={ODBC Driver 17 for SQL Server};SERVER=(localdb)\\MSSQLLocalDB;DATABASE=master;Trusted_Connection=yes;"

# 1. Drop and recreate throwaway DB
cn = pyodbc.connect(MASTER_CONN, autocommit=True)
cur = cn.cursor()
cur.execute(f"""
IF EXISTS (SELECT name FROM sys.databases WHERE name = '{DB_NAME}')
    ALTER DATABASE {DB_NAME} SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
IF EXISTS (SELECT name FROM sys.databases WHERE name = '{DB_NAME}')
    DROP DATABASE {DB_NAME};
CREATE DATABASE {DB_NAME};
""")
cn.close()
print(f"Created brand-new empty database: {DB_NAME}")

# 2. Configure Alembic pointing to throwaway DB
db_url = f"mssql+aioodbc:///?odbc_connect=DRIVER={{ODBC Driver 17 for SQL Server}};SERVER=(localdb)\\MSSQLLocalDB;DATABASE={DB_NAME};Trusted_Connection=yes;"
alembic_cfg = Config("app/db/alembic.ini")
alembic_cfg.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))
alembic_cfg.set_main_option("script_location", "app/db/alembic")

# 3. Run alembic upgrade head
print("\nRunning alembic upgrade head on brand-new empty database:")
command.upgrade(alembic_cfg, "head")
print("Alembic upgrade head completed successfully!")

# 4. Show all tables created
cn_t = pyodbc.connect(f"DRIVER={{ODBC Driver 17 for SQL Server}};SERVER=(localdb)\\MSSQLLocalDB;DATABASE={DB_NAME};Trusted_Connection=yes;")
cur_t = cn_t.cursor()
tables = cur_t.execute("""
SELECT TABLE_SCHEMA, TABLE_NAME
FROM INFORMATION_SCHEMA.TABLES
WHERE TABLE_TYPE = 'BASE TABLE'
ORDER BY TABLE_SCHEMA, TABLE_NAME
""").fetchall()

print("\nAll database tables created across all 4 revisions:")
for t in tables:
    print(f"  [{t[0]}].[{t[1]}]")

cols = cur_t.execute("""
SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, IS_NULLABLE
FROM INFORMATION_SCHEMA.COLUMNS
WHERE TABLE_SCHEMA = 'chat' AND TABLE_NAME = 'owner_persona'
ORDER BY ORDINAL_POSITION
""").fetchall()

print("\nColumns of [chat].[owner_persona]:")
for col in cols:
    print(f"  {col[0]:<22} {col[1]:<15} max_len={str(col[2]):<6} nullable={col[3]}")
cn_t.close()

# 5. Teardown
cn = pyodbc.connect(MASTER_CONN, autocommit=True)
cur = cn.cursor()
cur.execute(f"""
ALTER DATABASE {DB_NAME} SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
DROP DATABASE {DB_NAME};
""")
cn.close()
print(f"\nBrand-new throwaway database '{DB_NAME}' dropped cleanly.")

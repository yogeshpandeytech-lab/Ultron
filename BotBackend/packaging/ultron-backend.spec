# PyInstaller recipe for the ULTRON backend as one program: ultron-backend.exe (a folder build, not one file,
# so it starts fast and torch is not unpacked on every start).
#
# Build (from BotBackend, output on E: because the build is several GB):
#   .venv\Scripts\python.exe -m PyInstaller packaging\ultron-backend.spec --noconfirm ^
#       --workpath E:\ULTRON_build\work --distpath E:\ULTRON_build\dist
#
# Run: set ULTRON_HOME to the folder holding .env, data\ and app\models (for now the BotBackend folder), then start
#   E:\ULTRON_build\dist\ultron-backend\ultron-backend.exe
# Models and data are not copied into the build on purpose: they are large and are shared with the dev backend.

from PyInstaller.utils.hooks import collect_all, collect_submodules

backend = SPECPATH + "\\.."

hidden = collect_submodules("app") + collect_submodules("uvicorn")
# Database drivers and plugins that SQLAlchemy, passlib etc. load by name from a URL or setting.
for package in ("aioodbc", "pyodbc", "sqlalchemy.dialects", "sqlalchemy.connectors", "passlib.handlers", "redis", "aiosqlite"):
    try:
        hidden += collect_submodules(package)
    except Exception:
        pass
hidden += ["aioodbc", "pyodbc"]
datas, binaries = [], []
# Packages that load files or plugins by name at run time; PyInstaller cannot see those imports by itself.
for package in (
    "FlagEmbedding", "sentence_transformers", "transformers", "qdrant_client", "supertonic", "kokoro", "misaki",
    "faster_whisper", "ctranslate2", "spacy", "en_core_web_sm", "fasttext", "edge_tts", "groq", "tiktoken",
):
    try:
        d, b, h = collect_all(package)
    except Exception:
        continue  # a package this PC does not have
    datas += d
    binaries += b
    hidden += h

a = Analysis(
    [backend + "\\run_backend.py"],
    pathex=[backend],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["pytest", "tkinter", "matplotlib", "IPython", "notebook"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ultron-backend", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="ultron-backend")

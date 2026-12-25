import os
import tempfile

# Aislar los tests: nada de /app/data
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="torbox-test-"))
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "123:TEST")
os.environ.setdefault("OWNER_ID", "1")

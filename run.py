from pathlib import Path
import sys

# The Windows embeddable Python distribution uses an isolated module path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from chat_archive.server import main

if __name__ == "__main__":
    raise SystemExit(main())

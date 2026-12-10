import sys
from pathlib import Path

# The guard modules are mitmproxy scripts, imported by bare name from their folder.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mitm"))

"""Sole public entry point for a separate Passenger web application on Linux."""
import os
import sys
from pathlib import Path

# Adjust this path if your host uses another Python 3.10+ interpreter.
python = Path("/opt/python/python-3.10.1/bin/python")
if python.is_file() and Path(sys.executable).resolve() != python.resolve():
    os.execl(str(python), str(python), *sys.argv)

os.umask(0o077)
sys.path.insert(0, str(Path.home() / "grelka" / "app"))
from host import application

"""PyInstaller entry point: `emsolver serve` (the package's __main__ uses a relative import, which a script cannot)."""
import multiprocessing
import sys

from emsolver.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())

"""Module entrypoint for `python3 -m linux_sidecar`."""

import sys

from linux_sidecar.cli import main

if __name__ == "__main__":
    sys.exit(main())

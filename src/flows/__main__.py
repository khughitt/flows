"""Run the review command as `python -m flows`."""

import sys

from flows.cli import main

sys.exit(main(sys.argv[1:]))

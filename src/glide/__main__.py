# Copyright 2026 Agent Memoir Developers (https://agentmemoir.com/)
# SPDX-License-Identifier: Apache-2.0
"""Entry point for ``python -m glide``.

Both this and the installed ``glide`` console script call the same
:func:`glide.cli.main`, so there is one code path.
"""

import sys

from glide.cli import main

if __name__ == "__main__":
    sys.exit(main())

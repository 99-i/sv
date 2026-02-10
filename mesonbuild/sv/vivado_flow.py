# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from .backends.synth.vivado_flow import main

if __name__ == '__main__':
    raise SystemExit(main())

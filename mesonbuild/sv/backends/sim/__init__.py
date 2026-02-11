# SPDX-License-Identifier: Apache-2.0
from .verilator import simulate
from .icarus import simulate as simulate_icarus

__all__ = ['simulate', 'simulate_icarus']

# SPDX-License-Identifier: Apache-2.0
from .vivado import synthesize as synthesize_vivado
from .yosys import synthesize as synthesize_yosys

__all__ = ['synthesize_yosys', 'synthesize_vivado']

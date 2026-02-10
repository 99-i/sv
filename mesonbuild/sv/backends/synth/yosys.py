# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import typing as T

from .... import build, mesonlib
from ....interpreterbase import InvalidArguments

if T.TYPE_CHECKING:
    from ....modules import ModuleReturnValue, ModuleState


def synthesize(
    state: 'ModuleState',
    tgt_name: str,
    top: str,
    sv_src: T.List[mesonlib.File],
    dep_v_src: T.List[str],
    dep_generated: T.List[build.CustomTarget],
    def_args: T.List[str],
    inc_args: T.List[str],
    output: str,
    extra_args: T.List[str],
    required: bool,
    install: bool,
    install_dir: T.Optional[str],
    abs_src,
) -> 'ModuleReturnValue':
    yosys = state.find_program('yosys', required=required)
    if not yosys.found():
        raise mesonlib.MesonException('yosys not found and required=false is not yet supported here')

    sv_abs = [abs_src(state, source) for source in sv_src]

    script_steps: T.List[str] = []
    if sv_abs:
        script_steps.append('read_verilog -sv ' + ' '.join(def_args + inc_args) + ' ' + ' '.join([f'"{path}"' for path in sv_abs]))
    if dep_v_src:
        script_steps.append('read_verilog ' + ' '.join([f'"{path}"' for path in dep_v_src]))
    if not script_steps:
        raise InvalidArguments('sv.synthesize() requires at least one RTL source file (SV or Verilog).')

    script_steps += [
        f'synth -top {top}',
        f'write_verilog {output}',
    ]
    script = '; '.join(script_steps)
    script += ''.join(['; ' + arg for arg in extra_args])

    ct = build.CustomTarget(
        name=tgt_name,
        subdir=state.subdir,
        subproject=state.subproject,
        environment=state.environment,
        command=yosys.get_command() + ['-p', script],
        sources=sv_src + dep_generated,
        outputs=[output],
        build_by_default=True,
        install=install,
        install_dir=install_dir,
    )

    from ....modules import ModuleReturnValue

    return ModuleReturnValue(ct, [ct])

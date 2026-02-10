# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
import typing as T

from ... import build, mesonlib
from ...modules import ModuleReturnValue
from ..dependency import SvDependency, VerilogDependency

if T.TYPE_CHECKING:
    from ...modules import ModuleState
    from ..module import SvModule


def create_sv2v_target(
    module: 'SvModule',
    state: 'ModuleState',
    tgt_name: str,
    dep: SvDependency,
    outname: str,
    extra_args: T.List[str],
    required: bool,
) -> ModuleReturnValue:
    sv2v_prog = state.find_program('sv2v', required=required)
    if not sv2v_prog.found():
        raise mesonlib.MesonException('sv2v not found and required=false is not yet supported here')

    inc_args = module._incdir_args(state, dep._include_dirs)
    def_args = [f'-D{value}' for value in dep._defines]

    cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
    cmd += sv2v_prog.get_command()
    cmd += def_args + inc_args + list(extra_args)
    cmd += ['-w', '@OUTPUT@', '@INPUT@']

    ct = build.CustomTarget(
        name=tgt_name,
        subdir=state.subdir,
        subproject=state.subproject,
        environment=state.environment,
        command=cmd,
        sources=dep._sources,
        outputs=[outname],
        build_by_default=True,
    )

    out_rel = os.path.join(state.subdir, outname) if state.subdir else outname
    rtl_dep = VerilogDependency([out_rel], [ct])
    return ModuleReturnValue(rtl_dep, [ct])

# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
import typing as T

from .... import build, mesonlib
from ....interpreterbase import InvalidArguments

if T.TYPE_CHECKING:
    from ....modules import ModuleReturnValue, ModuleState
    from ...module import SvModule


def simulate(
    module: 'SvModule',
    state: 'ModuleState',
    tgt_name: str,
    top: str,
    mode: str,
    src_files: T.List[mesonlib.File],
    cpp_files: T.List[mesonlib.File],
    inc_args: T.List[str],
    def_args: T.List[str],
    cpp_inc_args: T.List[str],
    cpp_dep_cflags: T.List[str],
    cpp_dep_ldflags: T.List[str],
    extra_args: T.List[str],
    cpp_args: T.List[str],
    required: bool,
    run_target_name: str,
) -> 'ModuleReturnValue':
    iverilog = state.find_program('iverilog', required=required)
    if not iverilog.found():
        raise mesonlib.MesonException('iverilog not found and required=false is not yet supported here')

    if cpp_files or cpp_inc_args or cpp_dep_cflags or cpp_dep_ldflags or cpp_args:
        raise InvalidArguments("sv.simulate(backend: 'icarus') does not support C/C++ simulation sources or arguments.")

    if mode == 'lint':
        cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
        cmd += iverilog.get_command()
        cmd += ['-g2012', '-t', 'null', '-s', top]
        cmd += inc_args + def_args + list(extra_args)
        cmd += src_files

        run = build.RunTarget(
            run_target_name,
            cmd,
            [],
            state.subdir,
            state.subproject,
            state.environment,
            default_env=True,
        )

        from ....modules import ModuleReturnValue

        return ModuleReturnValue(run, [run])

    if not src_files:
        raise InvalidArguments("sv.simulate(backend: 'icarus') requires at least one SystemVerilog source file.")

    out_name = f'{tgt_name}.vvp'
    out_rel = os.path.join(state.subdir, out_name) if state.subdir else out_name

    sv_abs = [module._abs_src(state, source) for source in src_files]

    compile_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
    compile_cmd += iverilog.get_command()
    compile_cmd += ['-g2012', '-s', top, '-o', '@OUTPUT@']
    compile_cmd += inc_args + def_args + list(extra_args)
    compile_cmd += sv_abs

    compile_target = build.CustomTarget(
        name=tgt_name,
        subdir=state.subdir,
        subproject=state.subproject,
        environment=state.environment,
        command=compile_cmd,
        sources=src_files,
        outputs=[out_name],
        build_by_default=True,
    )

    vvp = state.find_program('vvp', required=required)
    if not vvp.found():
        raise mesonlib.MesonException('vvp not found and required=false is not yet supported here')

    run_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
    run_cmd += vvp.get_command()
    run_cmd += [out_rel]

    run = build.RunTarget(
        run_target_name,
        run_cmd,
        [compile_target],
        state.subdir,
        state.subproject,
        state.environment,
        default_env=True,
    )

    from ....modules import ModuleReturnValue

    return ModuleReturnValue(run, [compile_target, run])

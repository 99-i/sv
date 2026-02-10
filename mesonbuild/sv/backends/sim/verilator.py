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
    verilator = state.find_program('verilator', required=required)
    if not verilator.found():
        raise mesonlib.MesonException('verilator not found and required=false is not yet supported here')

    if mode == 'lint':
        cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
        cmd += verilator.get_command()
        cmd += ['--sv', '--lint-only', '--top-module', top]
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

    if not cpp_files:
        raise InvalidArguments(
            "sv.simulate(mode: 'binary') requires at least one C++ source file "
            '(C++ sources from deps).'
        )

    obj_dir = f'{tgt_name}'
    exe_name = f'{tgt_name}.exe' if mesonlib.is_windows() else f'{tgt_name}'
    exe_rel = os.path.join(state.subdir, obj_dir, exe_name)

    sv_abs = [module._abs_src(state, source) for source in src_files]
    cpp_abs = [module._abs_src(state, source) for source in cpp_files]

    cflags = cpp_dep_cflags + cpp_inc_args
    ldflags = cpp_dep_ldflags
    cflag_args = ['-CFLAGS', ' '.join(cflags)] if cflags else []
    ldflag_args = ['-LDFLAGS', ' '.join(ldflags)] if ldflags else []

    verilator_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
    verilator_cmd += verilator.get_command()
    verilator_cmd += [
        '--sv',
        '--cc',
        '--exe',
        '--top-module', top,
        '--Mdir', os.path.join(state.subdir, obj_dir),
        '-o', exe_name,
    ] + inc_args + def_args + cflag_args + ldflag_args + list(extra_args) + list(cpp_args) + sv_abs + cpp_abs

    verilated_mk = f'V{top}.mk'
    gen_ct = build.CustomTarget(
        name=f'{tgt_name}_verilate',
        subdir=state.subdir,
        subproject=state.subproject,
        environment=state.environment,
        command=verilator_cmd,
        sources=src_files + cpp_files,
        outputs=[os.path.join(obj_dir, verilated_mk)],
        build_by_default=True,
    )

    make = state.find_program('make', required=required)
    if not make.found():
        raise mesonlib.MesonException('make not found and required=false is not yet supported here')

    make_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
    make_cmd += make.get_command()
    make_cmd += ['-C', os.path.join(state.subdir, obj_dir), '-f', verilated_mk]

    bear = state.find_program('bear', required=False)
    if bear.found():
        build_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
        build_cmd += bear.get_command()
        build_cmd += ['--append', '--output', 'compile_commands.json', '--']
        build_cmd += make_cmd
    else:
        build_cmd = make_cmd

    build_ct = build.CustomTarget(
        name=tgt_name,
        subdir=state.subdir,
        subproject=state.subproject,
        environment=state.environment,
        command=build_cmd,
        sources=[gen_ct] + src_files + cpp_files,
        outputs=[os.path.join(obj_dir, exe_name)],
        build_by_default=True,
    )

    run = build.RunTarget(
        run_target_name,
        [exe_rel],
        [build_ct],
        state.subdir,
        state.subproject,
        state.environment,
        default_env=True,
    )

    from ....modules import ModuleReturnValue

    return ModuleReturnValue(run, [gen_ct, build_ct, run])

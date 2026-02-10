# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
import sys
import typing as T

from .... import build, mesonlib
from ....interpreterbase import InvalidArguments
from ...dependency import Bitstream

if T.TYPE_CHECKING:
    from ....modules import ModuleReturnValue, ModuleState


def synthesize(
    state: 'ModuleState',
    tgt_name: str,
    top: str,
    sv_src: T.List[mesonlib.File],
    dep_v_src: T.List[str],
    dep_generated: T.List[build.CustomTarget],
    constraints: T.List[mesonlib.File],
    output: str,
    part: T.Optional[str],
    project_name: T.Optional[str],
    project_dir: T.Optional[str],
    extra_args: T.List[str],
    required: bool,
    install: bool,
    install_dir: T.Optional[str],
    abs_src,
) -> 'ModuleReturnValue':
    vivado = state.find_program('vivado', required=required)
    if not vivado.found():
        raise mesonlib.MesonException('vivado not found and required=false is not yet supported here')
    if dep_v_src:
        raise InvalidArguments("sv.synthesize(backend: 'vivado') currently supports only SystemVerilog input sources.")
    if not sv_src:
        raise InvalidArguments("sv.synthesize(backend: 'vivado') requires at least one SystemVerilog source file.")
    if not part:
        raise InvalidArguments("sv.synthesize(backend: 'vivado') requires the 'part' keyword argument.")

    outname = output
    if outname == 'netlist.v':
        outname = f'{tgt_name}.bit'
    if not outname.endswith('.bit'):
        raise InvalidArguments("sv.synthesize(backend: 'vivado') output must end with '.bit'.")

    source_abs = [abs_src(state, source) for source in sv_src]
    xdc_abs = [abs_src(state, path) for path in constraints]

    project_name = project_name or tgt_name
    project_dir = project_dir or os.path.join(state.environment.build_dir, state.subdir, f'{tgt_name}_vivado')

    command: T.List[T.Union[str, build.Executable, mesonlib.File]] = [
        sys.executable,
        '-c',
        'from mesonbuild.sv.backends.synth.vivado_flow import main; raise SystemExit(main())',
        '--vivado',
    ] + vivado.get_command() + [
        '--project-name',
        project_name,
        '--project-dir',
        project_dir,
        '--part',
        part,
        '--top',
        top,
        '--out-bit',
        '@OUTPUT@',
        '--sources',
    ] + source_abs

    if xdc_abs:
        command += ['--xdc'] + xdc_abs

    for arg in extra_args:
        command += ['--extra-arg', arg]

    ct = build.CustomTarget(
        name=tgt_name,
        subdir=state.subdir,
        subproject=state.subproject,
        environment=state.environment,
        command=command,
        sources=sv_src + constraints + dep_generated,
        outputs=[outname],
        build_by_default=True,
        install=install,
        install_dir=install_dir,
    )
    bit_rel = os.path.join(state.subdir, outname) if state.subdir else outname
    bitstream = Bitstream(bit_rel, ct)

    from ....modules import ModuleReturnValue

    return ModuleReturnValue(bitstream, [ct])

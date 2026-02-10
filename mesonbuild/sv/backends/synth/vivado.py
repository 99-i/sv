# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import typing as T
from pathlib import Path

from .... import build, mesonlib
from ....interpreterbase import InvalidArguments
from ...dependency import Bitstream

if T.TYPE_CHECKING:
    from ....modules import ModuleReturnValue, ModuleState


def _tcl_brace(value: str) -> str:
    return '{' + value.replace('}', '\\}') + '}'


def _tcl_list(paths: T.List[str]) -> str:
    return ' '.join(_tcl_brace(path) for path in paths)


def _build_script(
    project_name: str,
    project_dir: str,
    part: str,
    top: str,
    sources: T.List[str],
    xdc_files: T.List[str],
    out_bit: str,
) -> str:
    lines = [
        f'create_project {_tcl_brace(project_name)} {_tcl_brace(project_dir)} -part {_tcl_brace(part)} -force',
        '',
        f'add_files [list {_tcl_list(sources)}]',
    ]

    if xdc_files:
        lines += [
            '',
            f'add_files -fileset constrs_1 [list {_tcl_list(xdc_files)}]',
        ]

    lines += [
        '',
        f'set_property top {_tcl_brace(top)} [current_fileset]',
        '',
        'launch_runs synth_1',
        'wait_on_runs synth_1',
        '',
        'launch_runs impl_1',
        'wait_on_runs impl_1',
        '',
        'launch_runs impl_1 -to_step write_bitstream',
        'wait_on_runs impl_1',
        '',
        f'set bitfile [glob -directory {_tcl_brace(os.path.join(project_dir, project_name + ".runs", "impl_1"))} *.bit]',
        f'file copy -force $bitfile {_tcl_brace(out_bit)}',
        '',
        'exit',
    ]

    return '\n'.join(lines) + '\n'


def run_vivado_flow_cli(argv: T.Optional[T.List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='Vivado batch flow helper for Meson sv module.')
    parser.add_argument('--vivado', required=True)
    parser.add_argument('--project-name', required=True)
    parser.add_argument('--project-dir', required=True)
    parser.add_argument('--part', required=True)
    parser.add_argument('--top', required=True)
    parser.add_argument('--out-bit', required=True)
    parser.add_argument('--sources', nargs='+', required=True)
    parser.add_argument('--xdc', nargs='*', default=[])
    parser.add_argument('--extra-arg', action='append', default=[])
    args = parser.parse_args(argv)

    out_bit = os.path.abspath(args.out_bit)
    os.makedirs(os.path.dirname(out_bit), exist_ok=True)
    os.makedirs(args.project_dir, exist_ok=True)

    script = _build_script(
        project_name=args.project_name,
        project_dir=os.path.abspath(args.project_dir),
        part=args.part,
        top=args.top,
        sources=[os.path.abspath(source) for source in args.sources],
        xdc_files=[os.path.abspath(path) for path in args.xdc],
        out_bit=out_bit,
    )

    with tempfile.TemporaryDirectory(prefix='meson-vivado-') as temp_dir:
        script_path = Path(temp_dir, 'run_vivado.tcl')
        script_path.write_text(script, encoding='utf-8')

        cmd = [
            args.vivado,
            '-mode', 'batch',
            '-source', str(script_path),
            '-nolog',
            '-nojournal',
        ] + args.extra_arg
        subprocess.run(cmd, check=True)

    if not os.path.exists(out_bit):
        raise RuntimeError(f'Vivado completed, but output bitstream was not produced: {out_bit}')

    return 0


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
        'from mesonbuild.sv.backends.synth.vivado import run_vivado_flow_cli; raise SystemExit(run_vivado_flow_cli())',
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

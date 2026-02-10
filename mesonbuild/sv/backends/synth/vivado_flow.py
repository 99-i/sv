# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import argparse
import os
import subprocess
import tempfile
from pathlib import Path
from typing import List


def _tcl_brace(value: str) -> str:
    return '{' + value.replace('}', '\\}') + '}'


def _tcl_list(paths: List[str]) -> str:
    return ' '.join(_tcl_brace(path) for path in paths)


def _build_script(
    project_name: str,
    project_dir: str,
    part: str,
    top: str,
    sources: List[str],
    xdc_files: List[str],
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


def main() -> int:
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
    args = parser.parse_args()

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


if __name__ == '__main__':
    raise SystemExit(main())

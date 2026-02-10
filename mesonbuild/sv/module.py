# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
import sys
import typing as T

from .. import build, mesonlib
from ..dependencies import Dependency
from ..interpreter.type_checking import INSTALL_DIR_KW, NoneType, REQUIRED_KW, in_set_validator
from ..interpreterbase import (
    ContainerTypeInfo,
    InvalidArguments,
    KwargInfo,
    noPosargs,
    typed_kwargs,
    typed_pos_args,
)
from ..modules import ExtensionModule, ModuleInfo, ModuleReturnValue
from .dependency import Bitstream, SvDependency, VerilatorCppDependency, VerilogDependency

if T.TYPE_CHECKING:
    from typing_extensions import TypedDict

    from ..interpreter import Interpreter
    from ..interpreterbase import TYPE_var
    from ..modules import ModuleState

_SIM_BACKENDS = {'verilator'}
_SYNTH_BACKENDS = {'yosys', 'vivado'}


class SvModule(ExtensionModule):
    """Basic SystemVerilog toolkit module."""

    INFO = ModuleInfo('sv', '1.0.0')

    def __init__(self, interpreter: 'Interpreter') -> None:
        super().__init__(interpreter)
        self.methods.update({
            'dependency': self.dependency,
            'sv2v': self.sv2v,
            'verilate': self.verilate,
            'simulate': self.simulate,
            'synthesize': self.synthesize,
        })

    def _verilator_root(self, verilator: mesonlib.ExternalProgram) -> str:
        try:
            proc, stdout, _ = mesonlib.Popen_safe(verilator.get_command() + ['-V'])
        except OSError as exc:
            raise mesonlib.MesonException(f'Failed to query verilator metadata: {exc}')
        if proc.returncode != 0:
            raise mesonlib.MesonException('Failed to query verilator metadata (`verilator -V`).')
        for line in stdout.splitlines():
            if line.startswith('VERILATOR_ROOT '):
                return line.split(' ', 1)[1].strip()
        raise mesonlib.MesonException('Unable to determine VERILATOR_ROOT from `verilator -V`.')

    def _as_files(self, state: 'ModuleState', srcs: T.Sequence[T.Union[str, mesonlib.File]]) -> T.List[mesonlib.File]:
        out: T.List[mesonlib.File] = []
        for source in srcs:
            if isinstance(source, mesonlib.File):
                out.append(source)
            else:
                out.append(mesonlib.File.from_source_file(state.environment.source_dir, state.subdir, source))
        return out

    def _flatten_dep(
        self,
        deps: T.Sequence[T.Union[SvDependency, VerilogDependency]],
    ) -> T.Tuple[T.List[mesonlib.File], T.List[str], T.List[build.CustomTarget], T.List[build.IncludeDirs], T.List[str]]:
        sv_src: T.List[mesonlib.File] = []
        v_src: T.List[str] = []
        generated: T.List[build.CustomTarget] = []
        inc: T.List[build.IncludeDirs] = []
        defs: T.List[str] = []
        for dep in deps:
            if isinstance(dep, SvDependency):
                sv_src += dep._sources
                inc += dep._include_dirs
                defs += dep._defines
                continue
            v_src += dep._sources
            generated += dep._generated
        return sv_src, v_src, generated, inc, defs

    def _flatten_sim_deps(
        self,
        state: 'ModuleState',
        deps: T.Sequence[T.Union[SvDependency, Dependency]],
    ) -> T.Tuple[
        T.List[mesonlib.File],
        T.List[build.IncludeDirs],
        T.List[str],
        T.List[mesonlib.File],
        T.List[build.IncludeDirs],
        T.List[str],
        T.List[str],
    ]:
        sv_src: T.List[mesonlib.File] = []
        sv_inc: T.List[build.IncludeDirs] = []
        sv_defs: T.List[str] = []
        cpp_src: T.List[mesonlib.File] = []
        cpp_inc: T.List[build.IncludeDirs] = []
        cpp_cflags: T.List[str] = []
        cpp_ldflags: T.List[str] = []

        for dep in deps:
            if isinstance(dep, SvDependency):
                sv_src += dep._sources
                sv_inc += dep._include_dirs
                sv_defs += dep._defines
                continue

            dep_src, dep_inc, dep_cflags, dep_ldflags = self._flatten_cpp_deps(state, [dep])
            cpp_src += dep_src
            cpp_inc += dep_inc
            cpp_cflags += dep_cflags
            cpp_ldflags += dep_ldflags

        return sv_src, sv_inc, sv_defs, cpp_src, cpp_inc, cpp_cflags, cpp_ldflags

    def _flatten_cpp_deps(
        self,
        state: 'ModuleState',
        deps: T.Sequence[Dependency],
    ) -> T.Tuple[T.List[mesonlib.File], T.List[build.IncludeDirs], T.List[str], T.List[str]]:
        src: T.List[mesonlib.File] = []
        inc: T.List[build.IncludeDirs] = []
        cflags: T.List[str] = []
        ldflags: T.List[str] = []

        for dep in deps:
            dep_sources = dep.get_sources()
            for source in dep_sources:
                if isinstance(source, mesonlib.File):
                    src.append(source)
                elif isinstance(source, str):
                    src.append(mesonlib.File.from_source_file(state.environment.source_dir, state.subdir, source))
                else:
                    raise InvalidArguments('cpp_dependencies sources must be files or strings; ')
            inc.extend(dep.get_include_dirs())
            cflags.extend(dep.get_compile_args())
            ldflags.extend(dep.get_link_args())

        return src, inc, cflags, ldflags

    def _incdir_args(self, state: 'ModuleState', incs: T.Sequence[build.IncludeDirs]) -> T.List[str]:
        out: T.List[str] = []
        for inc in incs:
            if hasattr(inc, 'to_string_list'):
                for path in inc.to_string_list(state.environment.source_dir, state.environment.build_dir):
                    out.append(f'-I{path}')
            else:
                for path in inc.get_incdirs():
                    out.append(f'-I{path}')
        return out

    def _abs_src(self, state: 'ModuleState', source: mesonlib.File) -> str:
        return source.absolute_path(state.environment.source_dir, state.environment.build_dir)

    class _DepKw(T.TypedDict):
        sources: T.List[T.Union[str, mesonlib.File]]
        include_directories: T.List[build.IncludeDirs]
        defines: T.List[str]

    @noPosargs
    @typed_kwargs(
        'sv.dependency',
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('include_directories', ContainerTypeInfo(list, build.IncludeDirs), default=[], listify=True),
        KwargInfo('defines', ContainerTypeInfo(list, str), default=[], listify=True),
    )
    def dependency(self, state: 'ModuleState', args: 'TYPE_var', kwargs: _DepKw) -> SvDependency:
        src_files = self._as_files(state, kwargs['sources'])
        return SvDependency(src_files, list(kwargs['include_directories']), list(kwargs['defines']))

    class _Sv2vKw(T.TypedDict):
        dep: SvDependency
        output: str
        extra_args: T.List[str]
        required: bool

    @typed_pos_args('sv.sv2v', str)
    @typed_kwargs(
        'sv.sv2v',
        KwargInfo('dep', SvDependency, required=True),
        KwargInfo('output', str, default='converted.v'),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        REQUIRED_KW,
    )
    def sv2v(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _Sv2vKw) -> ModuleReturnValue:
        tgt_name = args[0]
        dep = kwargs['dep']
        outname = kwargs['output']

        sv2v_prog = state.find_program('sv2v', required=kwargs['required'])
        if not sv2v_prog.found():
            raise mesonlib.MesonException('sv2v not found and required=false is not yet supported here')

        inc_args = self._incdir_args(state, dep._include_dirs)
        def_args = [f'-D{value}' for value in dep._defines]

        cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
        cmd += sv2v_prog.get_command()
        cmd += def_args + inc_args + list(kwargs['extra_args'])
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

    class _SimKw(T.TypedDict):
        backend: str
        mode: str
        top: str
        sources: T.List[T.Union[str, mesonlib.File]]
        cpp_args: T.List[str]
        deps: T.List[T.Union[SvDependency, Dependency]]
        extra_args: T.List[str]
        workdir: T.Optional[str]
        required: bool
        name: T.Optional[str]

    class _VerilateKw(T.TypedDict):
        top: str
        sources: T.List[T.Union[str, mesonlib.File]]
        deps: T.List[SvDependency]
        extra_args: T.List[str]
        required: bool

    @typed_pos_args('sv.verilate', str)
    @typed_kwargs(
        'sv.verilate',
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, SvDependency), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        REQUIRED_KW,
    )
    def verilate(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _VerilateKw) -> ModuleReturnValue:
        tgt_name = args[0]
        top = kwargs['top']

        src_files = self._as_files(state, kwargs['sources'])
        dep_src, dep_v_src, dep_generated, dep_inc, dep_defs = self._flatten_dep(kwargs['deps'])
        if dep_v_src:
            raise InvalidArguments('sv.verilate() supports SystemVerilog dependencies only.')
        src_files += dep_src
        if not src_files:
            raise InvalidArguments('sv.verilate() requires at least one SystemVerilog source file.')

        inc_args = self._incdir_args(state, dep_inc)
        def_args = [f'-D{value}' for value in dep_defs]

        verilator = state.find_program('verilator', required=kwargs['required'])
        if not verilator.found():
            raise mesonlib.MesonException('verilator not found and required=false is not yet supported here')

        obj_dir = f'{tgt_name}'
        mdir = os.path.join(state.subdir, obj_dir)
        sv_abs = [self._abs_src(state, source) for source in src_files]

        verilator_cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
        verilator_cmd += verilator.get_command()
        verilator_cmd += [
            '--sv',
            '--cc',
            '--top-module',
            top,
            '--Mdir',
            mdir,
        ] + inc_args + def_args + list(kwargs['extra_args']) + sv_abs

        all_cpp = os.path.join(obj_dir, f'V{top}__ALL.cpp')
        top_header = os.path.join(obj_dir, f'V{top}.h')
        gen_ct = build.CustomTarget(
            name=f'{tgt_name}_verilate',
            subdir=state.subdir,
            subproject=state.subproject,
            environment=state.environment,
            command=verilator_cmd,
            sources=src_files + dep_generated,
            outputs=[all_cpp, top_header],
            build_by_default=True,
        )

        verilator_root = self._verilator_root(verilator)
        build_mdir = os.path.join(state.environment.build_dir, mdir)
        include_dirs = [
            build_mdir,
            os.path.join(verilator_root, 'include'),
            os.path.join(verilator_root, 'include', 'vltstd'),
        ]

        sources: T.List[T.Union[str, mesonlib.File, build.CustomTarget]] = [gen_ct]
        sources.extend([
            os.path.join(verilator_root, 'include', 'verilated.cpp'),
            os.path.join(verilator_root, 'include', 'verilated_dpi.cpp'),
            os.path.join(verilator_root, 'include', 'verilated_threads.cpp'),
        ])

        dep = VerilatorCppDependency(
            sources=sources,
            include_dirs=include_dirs,
            compile_args=['-DVERILATOR=1'] + [f'-I{path}' for path in include_dirs],
            link_args=['-pthread', '-latomic'],
            target=gen_ct,
        )
        return ModuleReturnValue(dep, [gen_ct])

    @typed_pos_args('sv.simulate', str)
    @typed_kwargs(
        'sv.simulate',
        KwargInfo('backend', str, default='verilator', validator=in_set_validator(_SIM_BACKENDS)),
        KwargInfo('mode', str, default='binary', validator=in_set_validator({'lint', 'binary'})),
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('cpp_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, (SvDependency, Dependency)), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('workdir', (str, NoneType), default=None),
        REQUIRED_KW,
        KwargInfo('name', (str, NoneType), default=None),
    )
    def simulate(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _SimKw) -> ModuleReturnValue:
        tgt_name = args[0]
        backend = kwargs['backend']
        top = kwargs['top']

        src_files = self._as_files(state, kwargs['sources'])
        cpp_files: T.List[mesonlib.File] = []
        dep_src, dep_inc, dep_defs, cpp_dep_src, cpp_dep_inc, cpp_dep_cflags, cpp_dep_ldflags = self._flatten_sim_deps(
            state,
            kwargs['deps'],
        )
        src_files += dep_src
        cpp_files += cpp_dep_src

        inc_args = self._incdir_args(state, dep_inc)
        cpp_inc_args = self._incdir_args(state, cpp_dep_inc)

        def_args = [f'-D{value}' for value in dep_defs]

        if backend == 'verilator':
            verilator = state.find_program('verilator', required=kwargs['required'])
            if not verilator.found():
                raise mesonlib.MesonException('verilator not found and required=false is not yet supported here')

            mode = kwargs['mode']
            if mode == 'lint':
                cmd: T.List[T.Union[str, build.Executable, mesonlib.File]] = []
                cmd += verilator.get_command()
                cmd += ['--sv', '--lint-only', '--top-module', top]
                cmd += inc_args + def_args + list(kwargs['extra_args'])
                cmd += src_files

                rt_name = kwargs['name'] or tgt_name
                run = build.RunTarget(
                    rt_name,
                    cmd,
                    [],
                    state.subdir,
                    state.subproject,
                    state.environment,
                    default_env=True,
                )
                return ModuleReturnValue(run, [run])

            if not cpp_files:
                raise InvalidArguments(
                    "sv.simulate(mode: 'binary') requires at least one C++ source file "
                    '(C++ sources from deps).'
                )

            rt_name = kwargs['name'] or tgt_name
            obj_dir = f'{tgt_name}'
            exe_name = f'{tgt_name}.exe' if mesonlib.is_windows() else f'{tgt_name}'
            exe_rel = os.path.join(state.subdir, obj_dir, exe_name)

            sv_abs = [self._abs_src(state, source) for source in src_files]
            cpp_abs = [self._abs_src(state, source) for source in cpp_files]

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
            ] + inc_args + def_args + cflag_args + ldflag_args + list(kwargs['extra_args']) + list(kwargs['cpp_args']) + sv_abs + cpp_abs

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

            make = state.find_program('make', required=kwargs['required'])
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
                rt_name,
                [exe_rel],
                [build_ct],
                state.subdir,
                state.subproject,
                state.environment,
                default_env=True,
            )

            return ModuleReturnValue(run, [gen_ct, build_ct, run])

        raise InvalidArguments(f'Unknown simulation backend: {backend}')

    class _SynthKw(T.TypedDict):
        backend: str
        top: str
        sources: T.List[T.Union[str, mesonlib.File]]
        deps: T.List[T.Union[SvDependency, VerilogDependency]]
        constraints: T.List[T.Union[str, mesonlib.File]]
        extra_args: T.List[str]
        output: str
        part: T.Optional[str]
        project_name: T.Optional[str]
        project_dir: T.Optional[str]
        required: bool
        install: bool
        install_dir: T.Optional[str]

    @typed_pos_args('sv.synthesize', str)
    @typed_kwargs(
        'sv.synthesize',
        KwargInfo('backend', str, default='yosys', validator=in_set_validator(_SYNTH_BACKENDS)),
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, (SvDependency, VerilogDependency)), default=[], listify=True),
        KwargInfo('constraints', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('output', str, default='netlist.v'),
        KwargInfo('part', (str, NoneType), default=None),
        KwargInfo('project_name', (str, NoneType), default=None),
        KwargInfo('project_dir', (str, NoneType), default=None),
        REQUIRED_KW,
        KwargInfo('install', bool, default=False),
        INSTALL_DIR_KW,
    )
    def synthesize(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _SynthKw) -> ModuleReturnValue:
        tgt_name = args[0]
        backend = kwargs['backend']
        top = kwargs['top']

        explicit_src = self._as_files(state, kwargs['sources'])
        dep_sv_src, dep_v_src, dep_generated, dep_inc, dep_defs = self._flatten_dep(kwargs['deps'])
        sv_src = explicit_src + dep_sv_src

        inc_args = self._incdir_args(state, dep_inc)
        def_args = [f'-D{value}' for value in dep_defs]

        if backend == 'yosys':
            yosys = state.find_program('yosys', required=kwargs['required'])
            if not yosys.found():
                raise mesonlib.MesonException('yosys not found and required=false is not yet supported here')

            outname = kwargs['output']
            sv_abs = [self._abs_src(state, source) for source in sv_src]

            script_steps: T.List[str] = []
            if sv_abs:
                script_steps.append('read_verilog -sv ' + ' '.join(def_args + inc_args) + ' ' + ' '.join([f'"{path}"' for path in sv_abs]))
            if dep_v_src:
                script_steps.append('read_verilog ' + ' '.join([f'"{path}"' for path in dep_v_src]))
            if not script_steps:
                raise InvalidArguments('sv.synthesize() requires at least one RTL source file (SV or Verilog).')

            script_steps += [
                f'synth -top {top}',
                f'write_verilog {outname}',
            ]
            script = '; '.join(script_steps)
            script += ''.join(['; ' + arg for arg in kwargs['extra_args']])

            ct = build.CustomTarget(
                name=tgt_name,
                subdir=state.subdir,
                subproject=state.subproject,
                environment=state.environment,
                command=yosys.get_command() + ['-p', script],
                sources=sv_src + dep_generated,
                outputs=[outname],
                build_by_default=True,
                install=kwargs['install'],
                install_dir=kwargs['install_dir'],
            )
            return ModuleReturnValue(ct, [ct])

        if backend == 'vivado':
            vivado = state.find_program('vivado', required=kwargs['required'])
            if not vivado.found():
                raise mesonlib.MesonException('vivado not found and required=false is not yet supported here')
            if dep_v_src:
                raise InvalidArguments("sv.synthesize(backend: 'vivado') currently supports only SystemVerilog input sources.")
            if not sv_src:
                raise InvalidArguments("sv.synthesize(backend: 'vivado') requires at least one SystemVerilog source file.")
            part = kwargs['part']
            if not part:
                raise InvalidArguments("sv.synthesize(backend: 'vivado') requires the 'part' keyword argument.")

            outname = kwargs['output']
            if outname == 'netlist.v':
                outname = f'{tgt_name}.bit'
            if not outname.endswith('.bit'):
                raise InvalidArguments("sv.synthesize(backend: 'vivado') output must end with '.bit'.")

            source_abs = [self._abs_src(state, source) for source in sv_src]
            constraints = self._as_files(state, kwargs['constraints'])
            xdc_abs = [self._abs_src(state, path) for path in constraints]

            project_name = kwargs['project_name'] or tgt_name
            project_dir = kwargs['project_dir'] or os.path.join(state.environment.build_dir, state.subdir, f'{tgt_name}_vivado')

            command: T.List[T.Union[str, build.Executable, mesonlib.File]] = [
                sys.executable,
                '-m',
                'mesonbuild.sv.vivado_flow',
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

            for arg in kwargs['extra_args']:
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
                install=kwargs['install'],
                install_dir=kwargs['install_dir'],
            )
            bit_rel = os.path.join(state.subdir, outname) if state.subdir else outname
            bitstream = Bitstream(bit_rel, ct)
            return ModuleReturnValue(bitstream, [ct])

        raise InvalidArguments(f'Unknown synthesis backend: {backend}')


def initialize(interp: 'Interpreter') -> SvModule:
    return SvModule(interp)

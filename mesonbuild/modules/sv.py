# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import os
import typing as T

from . import ExtensionModule, ModuleInfo, ModuleObject, ModuleReturnValue
from .. import build, mesonlib
from ..dependencies import Dependency
from ..interpreter.type_checking import INSTALL_DIR_KW, NoneType, REQUIRED_KW, in_set_validator
from ..interpreterbase import (
    ContainerTypeInfo,
    InvalidArguments,
    KwargInfo,
    noKwargs,
    noPosargs,
    typed_kwargs,
    typed_pos_args,
)

if T.TYPE_CHECKING:
    from typing_extensions import TypedDict

    from ..interpreter import Interpreter
    from ..interpreterbase import TYPE_kwargs, TYPE_var
    from . import ModuleState

_SIM_BACKENDS = {'verilator'}
_SYNTH_BACKENDS = {'yosys'}


class SvDependency(ModuleObject):
    """A lightweight RTL bundle for SV/Verilog sources + include dirs + defines."""

    def __init__(
        self,
        sources: T.List[T.Union[mesonlib.File, str]],
        include_dirs: T.List[build.IncludeDirs],
        defines: T.List[str],
        *,
        is_systemverilog: bool = True,
        generated: T.Optional[T.List[build.CustomTarget]] = None,
    ) -> None:
        super().__init__()
        self._sources = sources
        self._include_dirs = include_dirs
        self._defines = defines
        self._is_systemverilog = is_systemverilog
        self._generated = generated or []

        self.methods.update({
            'sources': self.sources_method,
            'include_directories': self.include_directories_method,
            'defines': self.defines_method,
            'merge': self.merge_method,
        })

    @noPosargs
    @noKwargs
    def sources_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[T.Union[mesonlib.File, str]]:
        return list(self._sources)

    @noPosargs
    @noKwargs
    def include_directories_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[build.IncludeDirs]:
        return list(self._include_dirs)

    @noPosargs
    @noKwargs
    def defines_method(self, state: 'ModuleState', args: 'TYPE_var', kwargs: 'TYPE_kwargs') -> T.List[str]:
        return list(self._defines)

    @typed_pos_args('sv_dependency.merge', 'SvDependency', varargs='SvDependency', min_varargs=0)
    @noKwargs
    def merge_method(
        self,
        state: 'ModuleState',
        args: T.Tuple['SvDependency', T.List['SvDependency']],
        kwargs: 'TYPE_kwargs',
    ) -> 'SvDependency':
        base = args[0]
        others = args[1]

        src: T.List[T.Union[mesonlib.File, str]] = []
        inc: T.List[build.IncludeDirs] = []
        defs: T.List[str] = []
        generated: T.List[build.CustomTarget] = []

        def _add(dep: 'SvDependency') -> None:
            src.extend(dep._sources)
            inc.extend(dep._include_dirs)
            defs.extend(dep._defines)
            generated.extend(dep._generated)

        _add(base)
        for dep in others:
            _add(dep)

        def _dedup(seq: T.List[T.Any]) -> T.List[T.Any]:
            seen: set = set()
            out: T.List[T.Any] = []
            for item in seq:
                key = item
                if isinstance(item, mesonlib.File):
                    key = item.relative_name()
                if key in seen:
                    continue
                seen.add(key)
                out.append(item)
            return out

        return SvDependency(
            _dedup(src),
            _dedup(inc),
            _dedup(defs),
            is_systemverilog=all([base._is_systemverilog] + [dep._is_systemverilog for dep in others]),
            generated=_dedup(generated),
        )


class SvModule(ExtensionModule):
    INFO = ModuleInfo('sv', '1.0.0')

    def __init__(self, interpreter: 'Interpreter') -> None:
        super().__init__(interpreter)
        self.methods.update({
            'dependency': self.dependency,
            'sv2v': self.sv2v,
            'simulate': self.simulate,
            'synthesize': self.synthesize,
        })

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
        state: 'ModuleState',
        deps: T.Sequence[SvDependency],
    ) -> T.Tuple[T.List[mesonlib.File], T.List[str], T.List[build.CustomTarget], T.List[build.IncludeDirs], T.List[str]]:
        sv_src: T.List[mesonlib.File] = []
        v_src: T.List[str] = []
        generated: T.List[build.CustomTarget] = []
        inc: T.List[build.IncludeDirs] = []
        defs: T.List[str] = []
        for dep in deps:
            if dep._is_systemverilog:
                for source in dep._sources:
                    if isinstance(source, mesonlib.File):
                        sv_src.append(source)
                    else:
                        sv_src.append(mesonlib.File.from_source_file(state.environment.source_dir, state.subdir, source))
                inc += dep._include_dirs
                defs += dep._defines
            else:
                for source in dep._sources:
                    if isinstance(source, mesonlib.File):
                        v_src.append(source.relative_name())
                    else:
                        v_src.append(source)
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
                if not dep._is_systemverilog:
                    raise InvalidArguments('sv.simulate() only accepts SystemVerilog dependencies.')
                for source in dep._sources:
                    if isinstance(source, mesonlib.File):
                        sv_src.append(source)
                    else:
                        sv_src.append(mesonlib.File.from_source_file(state.environment.source_dir, state.subdir, source))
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
            sources=[s for s in dep._sources if isinstance(s, mesonlib.File)],
            outputs=[outname],
            build_by_default=True,
        )

        out_rel = os.path.join(state.subdir, outname) if state.subdir else outname
        rtl_dep = SvDependency([out_rel], [], [], is_systemverilog=False, generated=[ct])
        return ModuleReturnValue(rtl_dep, [ct, rtl_dep])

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
                sources=[gen_ct],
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
        deps: T.List[SvDependency]
        extra_args: T.List[str]
        output: str
        required: bool
        install: bool
        install_dir: T.Optional[str]

    @typed_pos_args('sv.synthesize', str)
    @typed_kwargs(
        'sv.synthesize',
        KwargInfo('backend', str, default='yosys', validator=in_set_validator(_SYNTH_BACKENDS)),
        KwargInfo('top', str, required=True),
        KwargInfo('sources', ContainerTypeInfo(list, (str, mesonlib.File)), default=[], listify=True),
        KwargInfo('deps', ContainerTypeInfo(list, SvDependency), default=[], listify=True),
        KwargInfo('extra_args', ContainerTypeInfo(list, str), default=[], listify=True),
        KwargInfo('output', str, default='netlist.v'),
        REQUIRED_KW,
        KwargInfo('install', bool, default=False),
        INSTALL_DIR_KW,
    )
    def synthesize(self, state: 'ModuleState', args: T.Tuple[str], kwargs: _SynthKw) -> ModuleReturnValue:
        tgt_name = args[0]
        backend = kwargs['backend']
        top = kwargs['top']

        explicit_src = self._as_files(state, kwargs['sources'])
        dep_sv_src, dep_v_src, dep_generated, dep_inc, dep_defs = self._flatten_dep(state, kwargs['deps'])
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

        raise InvalidArguments(f'Unknown synthesis backend: {backend}')


def initialize(interp: 'Interpreter') -> SvModule:
    return SvModule(interp)


__all__ = ['SvDependency', 'SvModule', 'initialize']

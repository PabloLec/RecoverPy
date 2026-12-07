"""Static v3 architecture tripwire (dev-only, no dependencies).

Normative package boundaries: socle section 32. Not a security sandbox,
not a semantic call graph. Does not execute/import inspected source.
Usage: python architecture_guard_v3.py --selftest
       python architecture_guard_v3.py CHECKOUT
"""
import argparse
import ast
import importlib.util
from pathlib import Path
import tempfile

ROOT = 'recoverpy'
LIB = ROOT + '.lib'
LEGACY = (ROOT + '.models', LIB + '.env_check', LIB + '.saver',
          LIB + '.storage.backends', LIB + '.storage.block_device_inventory',
          LIB + '.storage.block_device_metadata', LIB + '.storage.byte_range_reader')
NATIVE = {'fcntl', 'ctypes', 'winreg', 'msvcrt', 'termios', 'resource'}
ZONES = ('storage', 'search', 'export', 'application', 'text', 'platforms')
STORAGE_TYPES = ('models', 'errors', 'contracts', 'geometry', 'topology')
UI_TYPES = ('storage.models', 'storage.errors', 'search.models', 'export.models')
DYNAMIC = {'importlib.import_module', '__import__', 'builtins.__import__'}
BLOCKED = {'os.open', 'os.read', 'os.pread', 'os.preadv', 'os.write', 'os.pwrite',
           'os.lseek', 'os.fstat', 'os.stat', 'os.lstat', 'os.close', 'os.fsync',
           'os.geteuid', 'os.getuid', 'os.scandir', 'os.listdir',
           'builtins.open', 'open', 'io.open', 'Path.open', 'pathlib.Path.open',
           'Path.read_bytes', 'Path.write_bytes', 'Path.stat', 'Path.lstat',
           'pathlib.Path.read_bytes', 'pathlib.Path.write_bytes', 'pathlib.Path.stat',
           'pathlib.Path.lstat'}

def under(name, prefix):
    return name == prefix or name.startswith(prefix + '.')

def zone(name):
    for p in (ROOT + '.bootstrap', ROOT + '.cli', ROOT + '.__main__',
              ROOT + '.ui', ROOT + '.log'):
        if under(name, p):
            return p.split('.')[1]
    for part in ZONES:
        if under(name, LIB + '.' + part):
            return part
    if name in (ROOT, LIB):
        return 'shell'
    return 'unknown'

def platform_group(name):
    p = LIB + '.platforms'
    return name[len(p)+1:].partition('.')[0] if name.startswith(p+'.') else ''

def permit_platform_dependency(source, target):
    a, b = platform_group(source), platform_group(target)
    if not b:
        return True  # empty package initializers checked separately
    if a == b:
        if a in {'linux','windows','darwin'}:
            prefix=LIB+'.platforms.'+a+'.'
            sa=source[len(prefix):].partition('.')[0] if source.startswith(prefix) else ''
            sb=target[len(prefix):].partition('.')[0] if target.startswith(prefix) else ''
            if sa == 'destination' and sb in {'device','backend'}:return False
            if sa in {'device','backend','inventory'} and sb == 'destination':return False
        return True
    common = {'image', 'regular', 'terminal'}
    if a in {'linux', 'darwin'}:
        return b in common | {'posix'}
    if a == 'windows':
        return b in common
    if a == 'image':
        return b == 'regular'
    if a == 'posix':
        return b in {'regular', 'terminal'}
    return False

def permitted(source, target):
    a,b = zone(source),zone(target)
    if a == 'unknown' or b == 'unknown':
        return False
    if b == 'shell':
        return True
    if a == 'bootstrap':
        return b not in {'cli','__main__'}
    if a == '__main__':
        return b == 'cli'
    if a == 'cli':
        return b in {'bootstrap','log'}
    if a == 'shell':
        return False
    if a == 'platforms' and b == 'platforms':
        return permit_platform_dependency(source,target)
    if a == b:
        return True
    if a == 'ui':
        return b in {'text','log'} or any(
            under(target,LIB+'.'+m) for m in UI_TYPES+('application.controller','application.models','application.events'))
    if a == 'application':
        return b in {'storage','search','export','text','log'}
    if a == 'search':
        return b == 'log' or any(under(target,LIB+'.storage.'+m)
                                 for m in ('contracts','models','errors','geometry'))
    if a == 'export':
        return b in {'log','text'} or any(under(target,LIB+'.storage.'+m)
                                 for m in ('models','errors','topology'))
    if a == 'platforms':
        return b == 'log' or any(under(target,LIB+'.storage.'+m) for m in STORAGE_TYPES) or any(
            under(target,LIB+'.export.'+m) for m in ('models','contracts'))
    if a == 'storage':
        return b == 'log'
    return False

def module_name(path):
    parts = list(Path(path).with_suffix('').parts)
    if parts[-1] == '__init__':
        parts.pop()
    return '.'.join(parts)

def inspect(sources):
    """sources: relative filename -> Python source. Return diagnostics+graph."""
    index = {module_name(p): p for p in sources}
    if len(index) != len(sources):
        raise ValueError('duplicate module names')
    edges = {m:set() for m in index}
    problems = set()
    for mod,rel in index.items():
        a = zone(mod)
        package = mod if Path(rel).name == '__init__.py' else mod.rpartition('.')[0]
        is_init = Path(rel).name == '__init__.py'
        def report(node, reason):
            problems.add((str(rel),getattr(node,'lineno',1),reason))
        tree = ast.parse(sources[rel],filename=str(rel))
        if a == 'unknown':
            report(tree,'unclassified module')
        group = platform_group(mod) if a == 'platforms' else ''
        if a == 'platforms' and group not in {'','linux','windows','darwin','image','regular','posix','terminal'}:
            report(tree,'unknown platform adapter group')
        if any(under(mod,p) for p in LEGACY):
            report(tree,'legacy module remains')
        aliases = {}
        def check(node, name, local_base=False):
            top = name.partition('.')[0]
            if top == 'subprocess':
                report(node,'runtime subprocess')
            if top in NATIVE:
                permitted_native = ({'ctypes','winreg','msvcrt'} if group == 'windows' else
                                    {'ctypes','fcntl','termios','resource'} if group in {'linux','darwin','posix'} else set())
                if is_init or top not in permitted_native:
                    report(node,'native import outside matching adapter: '+name)
            if top in {'textual','rich'} and a != 'ui' and a != 'bootstrap':
                report(node,'UI import outside presentation: '+name)
            if not under(name,ROOT):
                return
            if any(under(name,p) for p in LEGACY):
                report(node,'legacy import: '+name)
            if name in index:
                # A relative import from own package is not itself a cycle.
                if name != mod:
                    edges[mod].add(name)
                    if not permitted(mod,name):
                        # A from-import of actual submodule also names its
                        # empty namespace package; judge the concrete module.
                        if not (local_base and index[name].endswith('__init__.py')):
                            report(node,'forbidden dependency: '+name)
                if is_init and name != mod:
                    report(node,'local import in package initializer: '+name)
            elif local_base:
                report(node,'missing local import: '+name)
        for node in ast.walk(tree):
            if isinstance(node,ast.Import):
                for i in node.names:
                    check(node,i.name,True)
                    aliases[i.asname or i.name.partition('.')[0]] = (
                        i.name if i.asname else i.name.partition('.')[0])
            elif isinstance(node,ast.ImportFrom):
                if node.level:
                    try:
                        base = importlib.util.resolve_name('.'*node.level+(node.module or ''),package)
                    except (ImportError,ValueError):
                        report(node,'invalid relative import');continue
                else:
                    base = node.module or ''
                # For "from package import actual_submodule", do not give
                # package shell a privileged semantic edge. For symbol imports
                # the base is the dependency (even if it is an initializer).
                children = [base+'.'+i.name for i in node.names]
                if not all(child in index for child in children):
                    check(node,base,True)
                    if base in index and not permitted(mod,base):
                        report(node,'forbidden dependency: '+base)
                elif base not in index and under(base,ROOT):
                    report(node,'missing local import: '+base)
                for i,c in zip(node.names,children):
                    check(node,c,False)
                    aliases[i.asname or i.name] = c
                    if i.name == '*' and under(base,ROOT):
                        report(node,'wildcard local import')
        def resolve(node):
            if isinstance(node,ast.Name):
                return aliases.get(node.id,node.id)
            if isinstance(node,ast.Attribute):
                parent = resolve(node.value)
                return parent+'.'+node.attr if parent else ''
            return ''
        for node in ast.walk(tree):
            if not isinstance(node,ast.Call):
                continue
            name = resolve(node.func)
            if name in ('os.system','os.popen') or name.startswith('subprocess.'):
                report(node,'runtime command execution: '+name)
            if name in DYNAMIC and a != 'bootstrap':
                report(node,'dynamic import outside composition: '+name)
            if a != 'platforms' and name in BLOCKED:
                report(node,'direct I/O outside adapters: '+name)
    # Detect actual module cycles, not layer self-edges between independent modules.
    visiting,done=set(),set()
    def visit(m,trail):
        if m in visiting:
            i=trail.index(m)
            problems.add((str(index[m]),1,'import cycle: '+' -> '.join(trail[i:]+[m])))
            return
        if m in done:return
        visiting.add(m)
        for n in sorted(edges[m]):visit(n,trail+[m])
        visiting.remove(m);done.add(m)
    for m in sorted(index):visit(m,[])
    return sorted(problems),edges

def collect(root):
    root = Path(root)
    package = root/'recoverpy'
    if not (package/'__init__.py').is_file():
        raise ValueError('expected flat recoverpy package in checkout')
    files = sorted(package.rglob('*.py'))
    if not files:raise ValueError('no product Python files')
    return {p.relative_to(root).as_posix():p.read_text(encoding='utf-8') for p in files}

def require(condition,context):
    if not condition:raise AssertionError(context)

def selftest():
    # Minimal graph made of actual package namespaces and allowed dependencies,
    # not a copy of the proposed product or a proof of runtime behavior.
    modules = {
        'recoverpy/__init__.py':'',
        'recoverpy/__main__.py':'from .cli import main',
        'recoverpy/cli.py':'def main():\n from .bootstrap import launch',
        'recoverpy/bootstrap.py':'from .lib.application import controller\ndef launch():\n from .lib.platforms.linux import backend\n from .ui import app',
        'recoverpy/lib/__init__.py':'',
        'recoverpy/lib/storage/models.py':'class Source: pass',
        'recoverpy/lib/storage/contracts.py':'from .models import Source',
        'recoverpy/lib/storage/geometry.py':'',
        'recoverpy/lib/storage/topology.py':'from .models import Source',
        'recoverpy/lib/storage/errors.py':'',
        'recoverpy/lib/storage/service.py':'from .contracts import Source',
        'recoverpy/lib/storage/session.py':'from .contracts import Source',
        'recoverpy/lib/search/models.py':'',
        'recoverpy/lib/search/binary_scanner.py':'from ..storage.contracts import Source',
        'recoverpy/lib/search/search_engine.py':'from .binary_scanner import Source',
        'recoverpy/lib/export/models.py':'',
        'recoverpy/lib/export/contracts.py':'class Output: pass',
        'recoverpy/lib/export/service.py':'from ..storage.topology import Source\nfrom ..text import text_processing',
        'recoverpy/lib/application/workers.py':'',
        'recoverpy/lib/application/controller.py':'from ..search import search_engine\nfrom ..storage import service\nfrom ..export import service as save',
        'recoverpy/lib/text/text_processing.py':'',
        'recoverpy/lib/platforms/regular.py':'import os',
        'recoverpy/lib/platforms/image.py':'from .regular import os',
        'recoverpy/lib/platforms/posix.py':'import fcntl',
        'recoverpy/lib/platforms/linux/backend.py':'from ..posix import fcntl\nfrom ...storage.contracts import Source',
        'recoverpy/lib/platforms/linux/destination.py':'from ...export.contracts import Output',
        'recoverpy/lib/platforms/windows/bindings.py':'import ctypes',
        'recoverpy/lib/platforms/windows/backend.py':'from .bindings import ctypes',
        'recoverpy/lib/platforms/darwin/backend.py':'from ..posix import fcntl',
        'recoverpy/ui/app.py':'from ..lib.application import controller',
        'recoverpy/ui/widgets/results.py':'from ...lib.search import models',
        'recoverpy/log/logger.py':'import logging',
    }
    for p in tuple(modules):
        d=Path(p).parent
        while d.parts and d.parts[0]=='recoverpy':
            modules.setdefault((d/'__init__.py').as_posix(),'')
            d=d.parent
    problems,graph=inspect(modules)
    require(not problems,problems)
    # Verify collected real path graph and relative imports on disk, still no execution.
    with tempfile.TemporaryDirectory(prefix='rp-architecture-') as tmp:
        for name,src in modules.items():
            f=Path(tmp)/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(src)
        require(collect(tmp)==modules,'path collection')
        require(inspect(collect(tmp))==(problems,graph),'inspection reproducibility')
    bad=[
        ('recoverpy/lib/storage/models.py','import textual'),
        ('recoverpy/lib/storage/models.py','import ctypes'),
        ('recoverpy/lib/storage/service.py','from ..platforms.linux import backend'),
        ('recoverpy/lib/storage/service.py','from ..search import search_engine'),
        ('recoverpy/lib/search/binary_scanner.py','from ..storage import session'),
        ('recoverpy/lib/search/binary_scanner.py','from os import pread as r\nr(0,1,0)'),
        ('recoverpy/lib/search/binary_scanner.py','from ..export import service'),
        ('recoverpy/lib/search/models.py','from ..application import controller'),
        ('recoverpy/lib/export/service.py','from ..storage import session'),
        ('recoverpy/lib/export/service.py','from ..storage import service'),
        ('recoverpy/lib/export/service.py','from ..search import search_engine'),
        ('recoverpy/lib/export/service.py','import os\nos.open("x",0)'),
        ('recoverpy/lib/application/controller.py','from ..platforms import regular'),
        ('recoverpy/lib/application/controller.py','from ...ui import app'),
        ('recoverpy/lib/platforms/windows/backend.py','from ..linux import backend'),
        ('recoverpy/lib/platforms/windows/backend.py','from ..posix import fcntl'),
        ('recoverpy/lib/platforms/darwin/backend.py','from ..windows.bindings import ctypes'),
        ('recoverpy/lib/platforms/image.py','from .posix import fcntl'),
        ('recoverpy/lib/platforms/regular.py','import ctypes'),
        ('recoverpy/lib/platforms/windows/backend.py','import fcntl'),
        ('recoverpy/lib/platforms/darwin/backend.py','import winreg'),
        ('recoverpy/lib/platforms/windows/__init__.py','import ctypes'),
        ('recoverpy/lib/platforms/other.py',''),
        ('recoverpy/lib/platforms/linux/backend.py','from ...application import controller'),
        ('recoverpy/lib/platforms/linux/destination.py','from ...export import service'),
        ('recoverpy/lib/platforms/linux/destination.py','from . import backend'),
        ('recoverpy/lib/platforms/linux/backend.py','from . import destination'),
        ('recoverpy/lib/platforms/linux/backend.py','import subprocess as s\ns.run([])'),
        ('recoverpy/lib/platforms/regular.py','import os as o\no.system("x")'),
        ('recoverpy/lib/platforms/linux/__init__.py','from . import backend'),
        ('recoverpy/__init__.py','from .cli import main'),
        ('recoverpy/ui/app.py','from ..lib.storage import service'),
        ('recoverpy/ui/app.py','from ..lib.application import workers'),
        ('recoverpy/ui/widgets/results.py','from ...lib.export import service'),
        ('recoverpy/ui/app.py','from ..lib.platforms import regular'),
        ('recoverpy/ui/app.py','from importlib import import_module as i\ni("x")'),
        ('recoverpy/ui/app.py','from os import open as o\no("x",0)'),
        ('recoverpy/cli.py','from .ui import app'),
        ('recoverpy/cli.py','import recoverpy.models.partition'),
        ('recoverpy/lib/search/models.py','import recoverpy.lib.storage.nonexistent'),
        ('recoverpy/lib/search/models.py','from ..storage.models import *'),
        ('recoverpy/lib/storage/models.py','from .contracts import Source'),
        ('recoverpy/lib/random_utils.py',''),
        ('recoverpy/lib/saver.py',''),
    ]
    for p,src in bad:
        changed=dict(modules);changed[p]=changed.get(p,'')+'\n'+src
        got,_=inspect(changed)
        require(bool(got),(p,src))
        require(any(f==p or 'import cycle:' in r for f,_,r in got),(p,got))
    print(f'{len(modules)} modules in allowed graph, {len(bad)} rejected mutations, on-disk collect PASS')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checkout',type=Path,nargs='?')
    parser.add_argument('--selftest',action='store_true')
    ns=parser.parse_args()
    if ns.selftest:selftest()
    if ns.checkout is not None:
        issues,graph=inspect(collect(ns.checkout))
        for filename,line,reason in issues:print(f'{filename}:{line}: {reason}')
        print(f'{len(graph)} modules, {sum(map(len,graph.values()))} local edges, {len(issues)} issues')
        if issues:raise SystemExit(1)
    elif not ns.selftest:parser.error('checkout or --selftest required')

if __name__=='__main__':main()

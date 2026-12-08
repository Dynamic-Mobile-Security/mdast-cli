#!/usr/bin/env python3
"""Build the SAP bridge from Go-checksum-verified, pinned ipatool sources."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TARGETS = ('linux-amd64', 'linux-arm64', 'darwin-amd64', 'darwin-arm64',
           'windows-amd64', 'windows-arm64')


def configure_runtime_cache(source):
    """Apply one guarded cache-location hook to verified upstream sources."""
    for name in ('internal/sap/assets/assets.go',
                 'internal/sap/unicorn/cache_runtime.go'):
        path = source / name
        content = path.read_text()
        if content.count('os.UserCacheDir()') != 1 or content.count('import (') != 1:
            raise SystemExit('Pinned SAP cache hook no longer matches upstream')
        content = content.replace('import (', 'import (\n\t"github.com/majd/ipatool/v2/internal/sap/cachepath"', 1)
        content = content.replace('os.UserCacheDir()', 'cachepath.Directory()')
        if 'os.' not in content:
            content = content.replace('\t"os"\n', '')
        path.write_text(content)
    directory = source / 'internal/sap/cachepath'
    directory.mkdir()
    for name in ('cache.go', 'cache_test.go'):
        shutil.copy2(ROOT / 'tools/sap' / name, directory / name)



def configure_kernel_reader(source):
    """Keep ZIP integrity checks while batching the sequential remote reads."""
    path = source / 'internal/sap/assets/kernel.go'
    content = path.read_text()
    start = content.index('\treader, err := entry.Open()')
    end = content.index('\n\tif len(data) != kernelCacheArchiveSize', start)
    old = content[start:end]
    if 'io.ReadAll(io.LimitReader(reader, kernelCacheArchiveSize+1))' not in old:
        raise SystemExit('Pinned kernel reader hook no longer matches upstream')
    replacement = ('\tdata, err := readBufferedZipEntry(entry, kernelCacheArchiveSize)\n'
                   '\tif err != nil { return fmt.Errorf("read pinned kernel collection: %w", err) }\n')
    content = content[:start] + replacement + content[end:]
    if 'io.' not in content:
        content = content.replace('\t"io"\n', '')
    path.write_text(content)
    for name in ('kernel_read.go', 'kernel_read_test.go'):
        shutil.copy2(ROOT / 'tools/sap' / name, source / 'internal/sap/assets' / name)


def configure_asset_http(source):
    """Bound public asset requests without changing Store authentication clients."""
    updates = []
    for name in ('remote.go', 'store.go'):
        path = source / 'internal/sap/assets' / name
        content = path.read_text()
        old = 'client := &http.Client{}'
        if content.count(old) != 1:
            raise SystemExit('Pinned asset HTTP hook no longer matches upstream')
        content = content.replace(old, 'client := assetHTTPClient()', 1)
        if 'http.' not in content:
            content = content.replace('\t"net/http"\n', '')
        updates.append((path, content))
    for path, content in updates:
        path.write_text(content)
    for name in ('asset_http.go', 'asset_http_test.go'):
        shutil.copy2(ROOT / 'tools/sap' / name, source / 'internal/sap/assets' / name)


def configure_dependencies(source, go, overrides):
    """Apply only checksum-verified security updates to pinned upstream modules."""
    for pin in overrides:
        dependency = pin['module'] + '@' + pin['version']
        module = json.loads(subprocess.check_output([go, 'mod', 'download', '-json', dependency]))
        if (module.get('Error') or module.get('Sum') != pin['sum']
                or module.get('GoModSum') != pin['go_mod_sum']):
            raise SystemExit('Pinned SAP dependency checksum verification failed')
        path = source / 'go.mod'
        content = path.read_text()
        old = '\t' + pin['module'] + ' ' + pin['from_version'] + '\n'
        if content.count(old) != 1:
            raise SystemExit('Pinned SAP dependency no longer matches upstream')
        path.write_text(content.replace(old, '\t' + pin['module'] + ' ' + pin['version'] + '\n', 1))
        sums = source / 'go.sum'
        lines = sums.read_text().splitlines()
        for suffix, checksum in [('', pin['sum']), ('/go.mod', pin['go_mod_sum'])]:
            prefix = pin['module'] + ' ' + pin['version'] + suffix + ' '
            existing = [line for line in lines if line.startswith(prefix)]
            expected = prefix + checksum
            if existing and existing != [expected]:
                raise SystemExit('Conflicting SAP dependency checksum in upstream')
            if not existing:
                lines.append(expected)
        sums.write_text('\n'.join(sorted(lines)) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--go', default='go')
    parser.add_argument('--target', choices=(*TARGETS, 'host', 'all'), default='host')
    args = parser.parse_args()
    pin = json.loads((ROOT / 'tools/sap/upstream.json').read_text())
    dependency = pin['module'] + '@' + pin['version']
    module = json.loads(subprocess.check_output([args.go, 'mod', 'download', '-json', dependency]))
    if module.get('Error') or module.get('Sum') != pin['sum']:
        raise SystemExit('Pinned ipatool source checksum verification failed')
    if args.target == 'host':
        goos, goarch = subprocess.check_output([args.go, 'env', 'GOOS', 'GOARCH'], text=True).split()
        targets = [goos + '-' + goarch]
    else:
        targets = TARGETS if args.target == 'all' else [args.target]
    out = ROOT / 'mdast_cli/distribution_systems/appstore_client/bin'
    out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='mdast-sap-build-') as temporary:
        source = Path(temporary) / 'ipatool'
        shutil.copytree(module['Dir'], source)
        # Go module cache files are read-only; leave the cache untouched.
        for path in source.rglob('*'):
            path.chmod(0o755 if path.is_dir() else 0o644)
        configure_dependencies(source, args.go, pin['dependency_overrides'])
        configure_runtime_cache(source)
        configure_kernel_reader(source)
        configure_asset_http(source)
        subprocess.run([args.go, 'test', '-mod=readonly', './internal/sap/assets',
                        '-run', 'TestBufferedKernelArchive|TestAssetHTTP'],
                       cwd=source, check=True)
        subprocess.run([args.go, 'test', '-mod=readonly', './internal/sap/cachepath'],
                       cwd=source, check=True)
        command = source / 'cmd/mdast-sap'
        command.mkdir()
        shutil.copy2(ROOT / 'tools/sap/main.go', command / 'main.go')
        shutil.copy2(ROOT / 'tools/sap/main_test.go', command / 'main_test.go')
        subprocess.run([args.go, 'test', '-mod=readonly', './cmd/mdast-sap'],
                       cwd=source, check=True)
        for target in targets:
            goos, goarch = target.split('-')
            binary = out / ('mdast-sap-' + target + ('.exe' if goos == 'windows' else ''))
            env = dict(os.environ, GOOS=goos, GOARCH=goarch, CGO_ENABLED='0')
            subprocess.run([args.go, 'build', '-mod=readonly', '-trimpath', '-buildvcs=false',
                            '-ldflags=-s -w', '-o', str(binary), './cmd/mdast-sap'],
                           cwd=source, env=env, check=True)
            binary.chmod(0o755)
            print(json.dumps({'target': target, 'sha256': hashlib.sha256(binary.read_bytes()).hexdigest()}), flush=True)
        shutil.copy2(source / 'LICENSE', ROOT / 'mdast_cli/distribution_systems/appstore_client/IPATOOL-LICENSE')


if __name__ == '__main__':
    main()

"""验证并打包正式交付文件。"""
import argparse
from contextlib import contextmanager
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

from release_content import SUPPORTED_VERSION, VERSION

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ('validate_mod.py', 'check_playability.py', 'test_midgame.py',
          'test_claude_migration.py', 'test_trait_growth.py',
          'test_startup_and_compute.py', 'test_agi_milestone.py', 'test_propaganda.py',
          'test_mio.py', 'test_public_repo_hygiene.py')
DOCS = ('安装正式版.ps1', 'docs/GAMEPLAY.md', 'docs/MIO_GUIDE.md')
REPORT_CHECKS = {'check_playability.py', 'test_mio.py'}


def checked_version():
    descriptor = (ROOT / 'dfy/descriptor.mod').read_text(encoding='utf-8-sig')
    for key, expected in (('version', VERSION), ('supported_version', SUPPORTED_VERSION)):
        values = re.findall(rf'^\s*{key}\s*=\s*"([^"\r\n]+)"', descriptor, re.M)
        if values != [expected]:
            raise SystemExit(f'descriptor.mod 的 {key} 与版本配置不一致：{values}，预期 {expected}')
    if not re.fullmatch(r'\d+\.\d+(?:\.\d+)?(?:-[A-Za-z0-9]+)?', VERSION):
        raise SystemExit(f'版本号不能用于输出文件名：{VERSION}')
    return VERSION


def mod_files():
    return sorted(
        path for path in (ROOT / 'dfy').rglob('*')
        if path.is_file() and '.bak' not in path.name.casefold()
    )


def file_manifest(paths):
    manifest = {}
    for path in paths:
        relative = path.relative_to(ROOT)
        if ('协作' in relative.parts or '_auth' in path.name.casefold()
                or path.suffix.casefold() == '.mjs'):
            raise SystemExit(f'交付清单包含禁止项：{relative}')
        if not path.is_file() or path.resolve() != path:
            raise SystemExit(f'交付文件缺失或为链接：{relative}')
        manifest[relative.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return manifest


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')


def write_verified_zip(archive, manifest, extra_members):
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for name in manifest:
            bundle.write(ROOT / name, name)
        for name, data in extra_members.items():
            bundle.writestr(name, data)

    expected = dict(manifest)
    expected.update((name, hashlib.sha256(data).hexdigest()) for name, data in extra_members.items())
    with zipfile.ZipFile(archive) as bundle:
        bad = bundle.testzip()
        if bad:
            raise SystemExit(f'压缩包CRC失败：{bad}')
        names = bundle.namelist()
        if len(names) != len(expected) or set(names) != expected.keys():
            raise SystemExit('压缩包文件清单不一致。')
        for name, digest in expected.items():
            if hashlib.sha256(bundle.read(name)).hexdigest() != digest:
                raise SystemExit(f'文件SHA256校验失败：{name}')


def write_checksum(staged_archive, staged_checksum, archive_name):
    digest = hashlib.sha256(staged_archive.read_bytes()).hexdigest()
    staged_checksum.write_text(f'{digest}  {archive_name}\n', encoding='utf-8')


def check_targets(targets, overwrite=False):
    for target in targets:
        if target.parent.resolve() != target.parent or target.is_symlink():
            raise SystemExit(f'输出路径为链接：{target}')
        if os.path.lexists(target) and (not overwrite or not target.is_file()):
            raise SystemExit(f'输出目标已存在：{target}')


def _link_or_copy(src: Path, dst: Path, exclusive: bool = False):
    try:
        os.link(src, dst)
    except OSError as exc:
        if exc.errno == errno.EEXIST:
            raise
        if exclusive:
            with src.open('rb') as reader, dst.open('xb') as writer:
                shutil.copyfileobj(reader, writer)
        else:
            shutil.copy2(src, dst)


@contextmanager
def stage_outputs(targets, overwrite=False):
    """同一版本的脚本打包互斥。全部校验通过后逐个原子落盘，ZIP 最后落盘。"""
    check_targets(targets, overwrite)
    archive = targets[-1]
    archive.parent.mkdir(exist_ok=True)
    lock = archive.with_name(f'.{archive.stem}.lock')
    try:
        lock.mkdir()
    except FileExistsError:
        raise SystemExit(f'该版本的打包锁已存在：{lock}') from None
    try:
        check_targets(targets, overwrite)
        with TemporaryDirectory(dir=archive.parent, prefix=f'.{archive.stem}.') as directory:
            stage = Path(directory)
            yield stage

            check_targets(targets, overwrite)
            backups = {}
            if overwrite:
                for target in targets:
                    if target.exists():
                        backup = stage / (target.name + '.previous')
                        _link_or_copy(target, backup, exclusive=False)
                        backups[target] = backup

            published = []
            try:
                for target in targets:
                    staged_file = stage / target.name
                    if overwrite:
                        os.replace(staged_file, target)
                    else:
                        _link_or_copy(staged_file, target, exclusive=True)
                    published.append(target)
            except OSError:
                for target in reversed(published):
                    if target in backups:
                        os.replace(backups[target], target)
                    else:
                        target.unlink()
                raise
    finally:
        lock.rmdir()


def run_checks():
    for name in CHECKS:
        script = ROOT / 'tools' / name
        args = [sys.executable, '-B', '-X', 'utf8', str(script)]
        if name in REPORT_CHECKS:
            args.append('--no-report')
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, encoding='utf-8')
        if result.returncode:
            print(result.stdout + result.stderr)
            raise SystemExit(f'检查未通过，未打包：{name}')
        print(f'{name}：通过')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--force', action='store_true', help='允许覆盖当前版本的输出')
    parser.add_argument('--dry-run', action='store_true', help='只运行检查并验证清单')
    args = parser.parse_args()

    version = checked_version()
    frozen = re.match(r'^1\.(?:0|1)(?:[.-]|$)', version) is not None
    overwrite = args.force and not frozen
    archive = ROOT / '发行包' / f'大肥鱼_{version}_验收包.zip'
    checksum = archive.with_suffix('.sha256.txt')
    targets = (checksum, archive)
    check_targets(targets, overwrite)

    paths = mod_files() + [ROOT / name for name in DOCS]
    paths += [ROOT / 'tools' / name for name in (
        *CHECKS, 'release_content.py', 'package_release.py', 'package_workshop_snapshot.py',
    )]
    manifest = file_manifest(paths)
    run_checks()
    if args.dry_run:
        print(f'预检通过，已验证 {len(manifest)} 个交付文件，计划输出 {archive.name}。')
        return

    with stage_outputs(targets, overwrite) as stage:
        staged_archive = stage / archive.name
        write_verified_zip(staged_archive, manifest, {'文件校验.json': json_bytes(manifest)})
        write_checksum(staged_archive, stage / checksum.name, archive.name)
    print(f'已打包 {len(manifest)} 个文件：{archive.relative_to(ROOT)}（{archive.stat().st_size:,} 字节）。')
    print('压缩包CRC及逐文件SHA256通过。')


if __name__ == '__main__':
    main()

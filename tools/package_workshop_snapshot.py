"""仅为已自行准备工坊发布资料的维护者生成本地备份，不连接工坊。"""
import argparse
import json

from package_release import (
    ROOT,
    SUPPORTED_VERSION,
    checked_version,
    check_targets,
    file_manifest,
    json_bytes,
    mod_files,
    stage_outputs,
    write_checksum,
    write_verified_zip,
)

UPLOAD_DOCS = ('简介_BBCode.txt', '更新说明.txt', '发布资料.json')


def check_publish_metadata(metadata_path, version):
    data = json.loads(metadata_path.read_text(encoding='utf-8-sig'))
    if data.get('version') != version:
        raise SystemExit(f'发布资料.json 的 version 与当前版本不一致：{data.get("version")}，预期 {version}')
    if data.get('supported_version') != SUPPORTED_VERSION:
        raise SystemExit(
            f'发布资料.json 的 supported_version 与当前配置不一致：{data.get("supported_version")}，预期 {SUPPORTED_VERSION}'
        )
    if str(data.get('remote_file_id', '')) != '3822858756':
        raise SystemExit(f'发布资料.json 的 remote_file_id 异常：{data.get("remote_file_id")}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='只验证版本、清单和输出路径')
    args = parser.parse_args()

    version = checked_version()
    out = ROOT / '工坊发布'
    archive = out / f'大肥鱼_{version}_上传备份.zip'
    checksum = archive.with_suffix('.sha256.txt')
    manifest_path = out / f'上传文件清单_{version}.json'
    targets = (manifest_path, checksum, archive)
    check_targets(targets)
    missing = [name for name in UPLOAD_DOCS if not (out / name).is_file()]
    if missing:
        raise SystemExit(
            '公开仓库不附带工坊发布资料。请在 工坊发布/ 下补齐 ' + '、'.join(missing)
            + '，或改用 python tools/package_release.py --dry-run 检查公开验收包。'
        )
    check_publish_metadata(out / '发布资料.json', version)

    paths = mod_files() + [out / name for name in UPLOAD_DOCS]
    manifest = file_manifest(paths)
    upload_manifest = {
        name.removeprefix('dfy/'): digest
        for name, digest in manifest.items()
        if name.startswith('dfy/')
    }
    if args.dry_run:
        print(f'预检通过，已验证 {len(upload_manifest)} 个上传文件和 {len(UPLOAD_DOCS)} 份发布资料。')
        print('计划输出 ' + '、'.join(target.name for target in targets))
        return

    data = json_bytes(upload_manifest)
    with stage_outputs(targets) as stage:
        staged_archive = stage / archive.name
        write_verified_zip(staged_archive, manifest, {manifest_path.relative_to(ROOT).as_posix(): data})
        (stage / manifest_path.name).write_bytes(data)
        write_checksum(staged_archive, stage / checksum.name, archive.name)
    print(f'已冻结 {len(upload_manifest)} 个上传文件：{archive.relative_to(ROOT)}（{archive.stat().st_size:,} 字节）。')


if __name__ == '__main__':
    main()

"""公开仓库的离线检查。扫描工作树时只报告文件和规则，不回显疑似密钥。"""
from html import unescape
import os
from pathlib import Path, PurePosixPath
import re
import unittest
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / 'dfy'
LOCAL_DIRS = {'.git', '.model-desk', '__pycache__', '.pytest_cache', '.venv'}
PRIVATE_NAME = re.compile(
    r'_auth|token|secret|extract_codex|asar_|inspect_dsh|peek_session|'
    r'(?:^|/)(?:\.env|credentials\.json|id_rsa|id_ed25519)$', re.I,
)
PRIVATE_CONTENT = {
    '疑似密钥': re.compile(rb'sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}'),
    '私钥头': re.compile(rb'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----'),
    '本机路径': re.compile(
        rb'[a-z]:[\\/]+(?:users[\\/]+|dsh\d+\b)|onedrive[\\/]+' + '文档'.encode(), re.I
    ),
}


def public_files():
    """覆盖尚未加入 Git 的文件，包括二进制资源里的可见元数据。"""
    for directory, dirs, files in os.walk(ROOT):
        dirs[:] = [name for name in dirs if name not in LOCAL_DIRS]
        for name in files:
            if name != '.git':
                yield Path(directory) / name


def readme_targets(markdown):
    """提取行内链接、引用定义以及 HTML 图片和超链接，忽略代码示例。"""
    markdown = re.sub(r'(?ms)^ {0,3}(`{3,}|~{3,}).*?^ {0,3}\1[ \t]*$|<!--.*?-->', '', markdown)
    markdown = re.sub(r'(`+)[^`\n]*?\1', '', markdown)
    for match in re.finditer(
        r'(?:\]\(\s*|^ {0,3}\[[^\]\n]+\]:\s*)'
        r'(?:<([^>\n]+)>|((?:\\.|[^\s()\\]|\([^()\n]*\))+))', markdown, re.M
    ):
        yield match.group(1) or match.group(2)
    for match in re.finditer(
        r"""<(?:img|a|source)\b[^>]*?\b(?:src|href)\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""",
        markdown, re.I,
    ):
        yield next(value for value in match.groups() if value)


def missing_links(markdown):
    for target in readme_targets(markdown):
        url = urlsplit(unescape(target))
        if url.scheme or url.netloc or not url.path or url.path.startswith('/'):
            continue
        path = re.sub(r'\\([()])', r'\1', unquote(url.path))
        current = ROOT
        # Windows 的 exists() 不区分大小写，GitHub 和 Linux 则区分。
        for part in PurePosixPath(path).parts:
            if part == '..' and current != ROOT:
                current = current.parent
            elif not current.is_dir() or part not in os.listdir(current):
                yield path
                break
            else:
                current /= part


class PublicRepoHygieneTests(unittest.TestCase):
    def test_frozen_file_set(self):
        entries = list(MOD.rglob('*'))
        for entry in entries:
            name = entry.name.casefold()
            self.assertFalse(entry.is_symlink(), entry.relative_to(ROOT))
            self.assertNotIn(name, {'__pycache__', 'thumbs.db', '.ds_store', 'desktop.ini'})
            self.assertNotRegex(name, r'\.bak|\.tmp|\.pyc$|~$')
        files = [entry for entry in entries if entry.is_file()]
        self.assertEqual(len(files), 143, 'dfy/ 必须恰好包含 143 个正式文件')
        self.assertFalse([p.relative_to(ROOT) for p in files if not p.stat().st_size])

    def test_descriptor(self):
        descriptor = (MOD / 'descriptor.mod').read_text(encoding='utf-8-sig')
        self.assertNotIn('replace_path', descriptor.casefold())
        for key, version in (('version', '1.2.0'), ('supported_version', '1.20.*')):
            values = re.findall(rf'^\s*{key}\s*=\s*([^\s#]+)', descriptor, re.M)
            self.assertEqual(values, [f'"{version}"'], key)

    def test_no_private_files_or_content(self):
        for path in public_files():
            relative = path.relative_to(ROOT).as_posix()
            with self.subTest(file=relative):
                self.assertNotRegex(relative, PRIVATE_NAME)
                self.assertFalse(path.is_symlink(), '公开文件不能指向外部链接')
                data = path.read_bytes()
                if data.startswith((b'\xff\xfe', b'\xfe\xff')):
                    data = data.decode('utf-16', errors='replace').encode()
                for rule, pattern in PRIVATE_CONTENT.items():
                    # 不把 Match 对象交给 unittest，防止失败日志带出密钥原文。
                    if pattern.search(data):
                        self.fail(f'{relative} 存在{rule}')

    def test_private_patterns(self):
        for name in ('notes/TOKEN.txt', 'local_auth.py', 'secret.json', 'inspect_dsh.js'):
            self.assertRegex(name, PRIVATE_NAME)
        for data in (b'sk-' + b'x' * 32, b'X:' + b'\\Users\\example', b'X:' + b'\\\\dsh1',
                     '\\'.join(('OneDrive', '文档')).encode()):
            self.assertTrue(any(pattern.search(data) for pattern in PRIVATE_CONTENT.values()))

    def test_readme_links(self):
        readme = ROOT / 'README.md'
        if readme.exists():
            self.assertEqual(list(missing_links(readme.read_text(encoding='utf-8-sig'))), [])

    def test_link_detection(self):
        sample = """[指南](./docs/GAMEPLAY.md#玩法) [外链](https://example.org) [目录](#介绍)
![图片](docs/missing%20image.png "标题") <img src="docs/absent.jpg?v=1">
[手册]: <docs/MIO_GUIDE.md>
[错误大小写](docs/gameplay.md)
`[代码](ignore.md)`
```
![示例](ignore.png)
```
"""
        self.assertCountEqual(missing_links(sample), [
            'docs/missing image.png', 'docs/absent.jpg', 'docs/gameplay.md',
        ])


if __name__ == '__main__':
    unittest.main(verbosity=2)

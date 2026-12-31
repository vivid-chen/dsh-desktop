"""Run only against fresh synthetic repositories created for this test."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

CLI = Path(__file__).resolve().parents[1] / 'packages/dsh-desktop-office/business-skills/enterprise-code-review/scripts/review.py'


def git(repo, *args):
    subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.autocrlf=false', *args],
                   cwd=repo, capture_output=True, check=True, timeout=15)


def sample(root):
    root.mkdir()
    for name, files in [('backend', {'Result.java': 'class Result {\n  public String label;\n}\n'}),
                        ('ui', {'panel.ts': 'export const title = (result: Result) => result.label;\n',
                                'user.ts': 'function show(user: User | null) {\n  if (user == null) return;\n  return user.name;\n}\n',
                                'format.ts': 'const nothing = 1;\n', '.env': 'SECRET=hidden-marker\n'})]:
        folder = root / name
        folder.mkdir()
        git(folder, 'init', '-q')
        for file, body in files.items():
            (folder / file).write_text(body, encoding='utf8')
        git(folder, 'add', '.')
        git(folder, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
            '-c', 'commit.gpgSign=false', 'commit', '-qm', 'baseline')
    (root / 'backend/Result.java').write_text('class Result {\n  public String caption;\n}\n')
    git(root / 'backend', 'add', 'Result.java')
    (root / 'ui/user.ts').write_text('function show(user: User | null) {\n  return user.name;\n}\n')
    (root / 'ui/format.ts').write_text('  const nothing = 1;\n')
    (root / 'ui/.env').write_text('SECRET=another-marker\n')
    (root / 'ui/local.ts').write_text('const privateValue = "never-print-this";\n')


def run(root, *args):
    return subprocess.run([sys.executable, '-I', '-B', str(CLI), *args], cwd=root,
                          capture_output=True, encoding='utf8', timeout=30)


class Review(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name) / 'sample'
        sample(self.cwd)

    def test_cross_repo(self):
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.cwd.rglob('*') if p.is_file()}
        before = snapshot()
        result = run(self.cwd, 'backend', 'ui')
        self.assertEqual(before, snapshot())
        self.assertEqual(result.returncode, 0, result.stderr)
        for text in ['backend/Result.java:2', 'label', 'caption', 'ui/panel.ts:1',
                     'ui/user.ts:2', '空值', '未跟踪', '待核']:
            self.assertIn(text, result.stdout)
        for text in ['format.ts', '.env', 'marker', 'never-print', 'local.ts']:
            self.assertNotIn(text, result.stdout)

    def test_scope(self):
        self.assertIn('空值', run(self.cwd / 'ui').stdout)
        self.assertIn('暂无', run(self.cwd / 'ui', '--staged').stdout)
        self.assertIn('caption', run(self.cwd / 'backend', '--staged').stdout)
        self.assertIn('caption', run(self.cwd / 'backend', '--base', 'HEAD').stdout)
        for args in [['--base', '--help'], ['--base', 'made-up'], ['../'], ['.']]:
            self.assertNotEqual(run(self.cwd, *args).returncode, 0)

    def test_skips(self):
        repo = self.cwd / 'ui'
        (repo / 'data.ts').write_bytes(b'private\x00data')
        (repo / 'dist').mkdir()
        (repo / 'dist/ignore.ts').write_text('foo()')
        git(repo, 'add', 'data.ts', 'dist/ignore.ts')
        output = run(repo).stdout
        self.assertNotIn('ignore.ts', output)
        self.assertNotIn('data.ts', output)
        self.assertIn('跳过', output)

    def test_filters(self):
        git(self.cwd / 'ui', 'config', 'filter.sample.clean', 'unused')
        self.assertNotEqual(run(self.cwd / 'ui').returncode, 0)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--sample']:
        sample(Path(sys.argv[2]).resolve())
    else:
        unittest.main()

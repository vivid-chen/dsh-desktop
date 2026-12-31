"""Read-only local Git evidence for DSH. Source text stays inside this process."""
import argparse
from collections import Counter
import os
from pathlib import Path
import re
import subprocess
import sys

LIMIT = 256 * 1024
IGNORE = {'.git', 'node_modules', 'target', 'dist', 'build', 'vendor', 'generated', '.venv', 'coverage', 'out'}
SECRET = re.compile(r'credential|secret|password|passwd|token|private.?key|api.?key|\.env|id_rsa|auth\.json', re.I)
SOURCE = set('java kt ts js tsx jsx vue py sql xml css go rs cpp c h cs php rb swift scala sh html'.split())
FIELD = re.compile(r'^\s*(?:(?:private|public|protected|final)\s+)+[\w.$<>?,\[\]]+\s+(\w+)\s*;\s*$')
GUARD = re.compile(r'\b([A-Za-z_$][\w$]*)\s*(?:==|!=)=?\s*(?:null|undefined|None)\b')
HUNK = re.compile(r'^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,(\d+))? @@')
ENV = {k: v for k, v in os.environ.items() if not k.upper().startswith('GIT_')}
ENV.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS='0',
           GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0',
           GIT_LITERAL_PATHSPECS='1', GIT_PAGER='')


class Stop(Exception):
    pass


def git(repo, *args, empty=False):
    tool = next((found for path in os.get_exec_path() if Path(path).is_absolute()
                 and (found := Path(path) / ('git.exe' if os.name == 'nt' else 'git')).is_file()
                 and not found.resolve().is_relative_to(Path.cwd())), None)
    if not tool:
        raise Stop('未找到工作区外的 Git，请检查系统 PATH。')
    cmd = [tool, '--no-pager', '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null',
           '-c', 'submodule.recurse=false', '-c', 'log.showSignature=false', *args]
    env = ENV if args[0] != 'grep' else {**ENV, 'GIT_LITERAL_PATHSPECS': '0'}
    r = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, stdin=subprocess.DEVNULL, timeout=15)
    if r.returncode and not (empty and r.returncode == 1):
        raise Stop('无法只读获取 Git 数据。请核对仓库权限、HEAD、基线和索引状态。')
    if len(r.stdout) > 8 * 1024 * 1024:
        raise Stop('变更或项目清单过大，请在更小的仓库中重试。')
    return r.stdout


def repository(value):
    sub = Path(value)
    if sub.anchor or ':' in value or '..' in sub.parts or not value.isprintable():
        raise Stop('请指定工作区内的相对仓库目录。')
    repo = Path.cwd()
    for part in sub.parts:
        repo /= part
        if repo.is_symlink() or repo.is_junction():
            raise Stop('请使用真实仓库目录，不通过链接审查。')
    meta = repo / '.git'
    if not meta.is_dir() or meta.is_symlink() or meta.is_junction():
        raise Stop('当前目录不是独立 Git 根目录。请选择项目子目录，前后端可一次指定多个。')
    if git(repo, 'config', '--name-only', '--get-regexp', '^filter\\.', empty=True):
        raise Stop('仓库配置了自定义过滤器。为避免执行仓库程序，请改用已脱敏的差异文本。')
    return repo


def allowed(path):
    p = Path(path)
    return (path.isprintable() and len(path) <= 200 and not SECRET.search(path)
            and not IGNORE.intersection(part.lower() for part in p.parts)
            and p.suffix.lower()[1:] in SOURCE and not p.name.endswith(('.min.js', '.min.css', '.generated.ts')))


def locate(repo, path, line):
    return f'{(repo / path).relative_to(Path.cwd()).as_posix()}:{line}'


def hunks(diff):
    current = None
    for line in diff.splitlines():
        match = HUNK.match(line)
        if match:
            if current:
                yield current
            start = int(match[2]) + (match[3] == '0')
            current = (start, [], [])
        elif current and line[:1] in ('-', '+'):
            current[1 if line[0] == '-' else 2].append(line[1:])
    if current:
        yield current


def references(repos, staged, name):
    if not re.fullmatch(r'[A-Za-z_]\w{0,63}', name):
        return []
    hits = []
    paths = [f':(icase)*.{ext}' for ext in SOURCE]
    paths.extend(f':(exclude,icase,glob)**/{folder}/**' for folder in IGNORE)
    paths.extend(f':(exclude,icase)*{mark}*' for mark in (
        'credential', 'secret', 'password', 'passwd', 'token', 'private*key', 'api*key',
        '.env', 'id_rsa', 'auth.json', '.min.js', '.min.css', '.generated.ts'))
    for repo in repos:
        args = ['--cached'] if staged else []
        result = git(repo, 'grep', '--no-textconv', '-I', '-z', '-n', '-o', '-E',
                     *args, '-e', '[.]' + name + r'([^[:alnum:]_]|$)', '--', *paths, empty=True)
        for record in result.decode('utf8', 'replace').splitlines():
            parts = record.split('\0')
            if len(parts) == 3 and allowed(parts[0]) and parts[1].isdigit():
                hits.append(locate(repo, parts[0], parts[1]))
                if len(hits) == 3:
                    return hits
    return hits


def analyze(repos, repo, path, content, changes, staged, findings, counts):
    for start, removed, added in changes:
        if len(findings) >= 20:
            counts['候选过多'] += 1
            return
        if len(removed) == len(added) == 1 and path.endswith('.java'):
            old, new = FIELD.match(removed[0]), FIELD.match(added[0])
            if old and new and old[1] != new[1] and not SECRET.search(removed[0] + added[0]):
                hits = references(repos, staged, old[1])
                if hits:
                    findings.append(f'字段兼容 · {locate(repo, path, start)}  {old[1]} → {new[1]}。'
                                    f'旧字段引用见 {"、".join(hits)}。核对是否为同一响应、是否保留序列化别名；'
                                    '若未兼容，页面可能读不到值。建议同步映射并补接口到页面的取值测试。')
                else:
                    findings.append(f'字段改名 · {locate(repo, path, start)}  {old[1]} → {new[1]}。'
                                    '所选范围未定位到旧字段的点号访问。若对外返回，请核对序列化名称，必要时纳入消费端仓库。')
        guards = set(GUARD.findall('\n'.join(removed))) - set(GUARD.findall('\n'.join(added)))
        for name in sorted(guards)[:3]:
            if SECRET.search(name):
                continue
            for n in range(start - 1, min(start + 5, len(content))):
                if re.search(r'(?<![\w$])' + re.escape(name) + r'\s*\.', content[n]):
                    findings.append(f'空值保护 · {locate(repo, path, n + 1)}  {name} 的空值判断被移除，仍直接访问成员。'
                                    '若入参可空会中断执行。核对上游约束，必要时恢复判空，补空值和正常值两例。')
                    break


def review(options):
    repos = list(dict.fromkeys(repository(v) for v in options.repos or ['.']))
    if len(repos) > 4:
        raise Stop('每次最多选择四个仓库。')
    base = options.base
    if not re.fullmatch(r'[a-zA-Z0-9_][a-zA-Z0-9._/~^-]{0,120}', base):
        raise Stop('请使用本地分支名、提交号或 HEAD~1 等单个基线。')
    findings, summaries, locations = [], [], []
    for repo in repos:
        revision = git(repo, 'rev-parse', '--verify', '--end-of-options', base + '^{commit}').decode().strip()
        flags = ['diff', '--ignore-submodules=all', '--no-ext-diff', '--no-textconv',
                 '--no-renames', '--no-color', '--no-relative', '--no-indent-heuristic']
        if options.staged:
            flags.append('--cached')
        raw = git(repo, *flags, '--raw', '-z', revision, '--').rstrip(b'\0').split(b'\0')
        untracked = git(repo, 'ls-files', '--others', '--exclude-standard', '-z').count(b'\0')
        counts = Counter()
        reviewed = 0
        for meta, encoded in zip(raw[0::2], raw[1::2]):
            path = encoded.decode('utf8', 'replace')
            before, after, _, _, status = meta[1:].split()
            if status not in (b'A', b'D', b'M') or not all(m.startswith((b'100', b'000')) for m in (before, after)):
                counts['链接或特殊条目'] += 1
                continue
            if not allowed(path) or '\ufffd' in path:
                counts['敏感、生成或非源码'] += 1
                continue
            if reviewed >= 40 or len(locations) >= 80:
                counts['超出范围'] += 1
                continue
            if before != b'000000' and int(git(repo, 'cat-file', '-s', revision + ':' + path)) > LIMIT:
                counts['大文件'] += 1
                continue
            data = b''
            if after != b'000000':
                if options.staged:
                    if int(git(repo, 'cat-file', '-s', ':' + path)) > LIMIT:
                        counts['大文件'] += 1
                        continue
                    data = git(repo, 'cat-file', 'blob', ':' + path)
                else:
                    target = repo / path
                    if not target.resolve().is_relative_to(repo) or not target.is_file() or target.stat().st_size > LIMIT:
                        counts['大文件或链接'] += 1
                        continue
                    data = target.read_bytes()
            patch = git(repo, *flags, '-U0', revision, '--', path)
            if b'\0' in data or b'GIT binary patch' in patch or b'Binary files ' in patch:
                counts['二进制'] += 1
                continue
            try:
                entries = list(hunks(patch.decode('utf8')))
                lines = data.decode('utf8').splitlines()
            except UnicodeError:
                counts['非 UTF-8'] += 1
                continue
            if path.endswith(('.java', '.ts', '.js')):
                entries = [(n, a, b) for n, a, b in entries if [s.strip() for s in a] != [s.strip() for s in b]]
            if not entries:
                counts['缩进或无文本差异'] += 1
                continue
            reviewed += 1
            if len(entries) > 8:
                counts['未展开的变更块'] += len(entries) - 8
            locations.extend(locate(repo, path, n) for n, _, _ in entries[:8])
            if status != b'D':
                analyze(repos, repo, path, lines, entries[:8], options.staged, findings, counts)
        summary = f'{repo.relative_to(Path.cwd())} · 基线 {revision[:10]}，跟踪变更 {len(raw)//2}，检查 {reviewed}，未跟踪 {untracked}（未读）'
        if counts:
            summary += '。跳过 ' + '、'.join(f'{k} {v}' for k, v in counts.items())
        summaries.append(summary)
    print(f'待核线索 {len(findings)} 条' if locations else '暂无可核对的源码变更。可指定其他基线或确认后查看最近提交。')
    print(('仅暂存区' if options.staged else '暂存及未暂存的最终差异') + f'，相对 {base}')
    print(*summaries, sep='\n')
    for i, item in enumerate(findings, 1):
        print(f'{i}. {item}')
    if locations:
        print('变更定位（删除取新文件相邻行）', '、'.join(locations))
        print('仅提示简单字段变更和判空删除。请按定位复核上下文、实际调用关系和边界条件，尚未运行测试。')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf8')
    sys.stderr.reconfigure(encoding='utf8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', default='HEAD')
    parser.add_argument('--staged', action='store_true')
    parser.add_argument('repos', nargs='*')
    try:
        review(parser.parse_args())
    except Stop as e:
        sys.exit(str(e))
    except (OSError, UnicodeError, subprocess.TimeoutExpired, ValueError):
        sys.exit('读取未完成。请检查本地 Git、文件权限和项目大小，缩小范围后重试。')

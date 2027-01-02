"""Build the LHR Autonomous website. README.md says how to write and publish it.

python build.py              all pages -> dist/
python build.py perception   only this page (faster, for a page author) -> dist/

src/pages/<key>/page.json    title, menu name, abstract, results, code links, references
src/pages/<key>/page.html    the body, with the macros that README.md describes
src/pages/<key>/charts.js    the charts of this page
src/pages/<key>/data/        CSV or JSON; charts get it as data.<file name>
src/pages/<key>/media/       pictures and clips of this page
src/pages/<key>/share.jpg    the link preview, from share.html and share.py
"""
import csv
import hashlib
import html
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_for_filename

import videos

HERE = Path(__file__).resolve().parent
SRC, DIST = HERE / 'src', HERE / 'dist'
SITE = 'https://autonomous.lhre.org/'
PIN = 'ab9c184e9d21e49ad72ec7fa46262a53d1803d50'  # main of 2026-12-25; code links and excerpts use it
GITHUB = 'https://github.com/LonghornRacingElectric/lhre'
ORDER = [  # menu group, page keys
    ('Autonomy', ['architecture', 'perception', 'estimation', 'planning', 'safety']),
    ('Simulation', ['dynamics', 'twin', 'verification']),
    ('Vehicle and data', ['vehicle', 'telemetry']),
]
KEYS = [k for _, keys in ORDER for k in keys]
BANNED = {  # a reader sees these words as talking down, or as an apology
    r'laser scanner': 'say LiDAR', r'\u2014|\u2013(?=\s)': 'no em dash', r'not yet': 'cut the disclaimer',
    r'has not driven itself': 'cut the disclaimer', r'\u2192': 'no arrow in text',
    r'state[- ]of[- ]the[- ]art': 'no source for this', r'\bnovel\b': 'no source for this',
}
problems = []


def git(*args):
    return subprocess.run(['git', '-C', str(HERE), *args], capture_output=True, check=False)


def need_pin():
    """A shallow clone does not have the pinned commit, so get that one commit."""
    if git('cat-file', '-e', PIN).returncode and git('fetch', '--depth', '1', GITHUB, PIN).returncode:
        sys.exit(f'cannot get commit {PIN}')


def value(x):
    if x == '':
        return None
    try:
        return int(x) if re.fullmatch(r'-?\d+', x) else float(x)
    except ValueError:
        return x


def page_data(folder):
    out = {}
    for f in sorted((folder / 'data').glob('*')) if (folder / 'data').exists() else []:
        if f.suffix == '.csv':
            with f.open(newline='', encoding='utf-8-sig') as h:
                out[f.stem] = [{k: value(v) for k, v in r.items()} for r in csv.DictReader(h)]
        elif f.suffix == '.json':
            out[f.stem] = json.loads(f.read_text(encoding='utf-8'))
    return out


def math(texts):
    """LaTeX to MathML in one node call. items: [latex, is_display]."""
    if not texts:
        return []
    run = subprocess.run(['node', str(HERE / 'math.cjs')], input=json.dumps(texts), capture_output=True,
                         text=True, encoding='utf-8', check=True)
    return json.loads(run.stdout)


def excerpt(spec, key):
    """{{excerpt:path:12-40|caption}} -> the lines of the file at PIN, with a link."""
    where, _, caption = spec.partition('|')
    path, _, span = where.rpartition(':')
    first, last = (int(n) for n in span.split('-'))
    got = git('show', f'{PIN}:{path}')
    if got.returncode:
        problems.append(f'{key}: no file {path} at the pinned commit')
        return ''
    lines = got.stdout.decode('utf-8').replace('\r\n', '\n').split('\n')[first - 1:last]
    indent = min((len(x) - len(x.lstrip()) for x in lines if x.strip()), default=0)
    code = highlight('\n'.join(x[indent:] for x in lines), get_lexer_for_filename(path), HtmlFormatter(nowrap=True))
    link = f'{GITHUB}/blob/{PIN}/{path}#L{first}-L{last}'
    return (f'<figure class="code"><div class="scroll" tabindex="0" role="region" aria-label="Code"><pre>{code}</pre></div>'
            f'<figcaption>{caption} <a href="{link}">{path.split("/")[-1]}, lines {first} to {last}</a></figcaption></figure>')


def code_link(spec, key):
    where, _, label = spec.partition('|')
    path, _, span = where.partition('#')
    if git('cat-file', '-e', f'{PIN}:{path}').returncode:
        problems.append(f'{key}: no path {path} at the pinned commit')
    kind = 'blob' if '.' in path.split('/')[-1] else 'tree'
    return (f'<a class="src" href="{GITHUB}/{kind}/{PIN}/{path}{"#" + span if span else ""}">'
            f'{html.escape(label or path.split("/")[-1])}</a>')


def number(text, key, refs):
    """Number the sections, figures, tables and equations, and resolve each reference to them."""
    names, toc = {}, []
    count = {'sec': 0, 'sub': 0, 'fig': 0, 'tab': 0, 'eq': 0}

    def section(m):
        count['sec'] += 1
        count['sub'] = 0
        names[m[1]] = f'Section {count["sec"]}'
        toc.append((m[1], m[2]))
        return m[0]
    parts = re.split(r'(?=<section |<h2|<h3|<figure |<div class="eq")', text)
    out = []
    for p in parts:
        if p.startswith('<section '):
            p = re.sub(r'<section id="([^"]+)" data-toc="([^"]+)"', section, p, count=1)
        elif p.startswith('<h2'):
            p = re.sub(r'<h2([^>]*)>', rf'<h2\1><span class="no">{count["sec"]}</span>', p, count=1)
        elif p.startswith('<h3'):
            count['sub'] += 1
            p = re.sub(r'<h3([^>]*)>', rf'<h3\1><span class="no">{count["sec"]}.{count["sub"]}</span>', p, count=1)
        elif m := re.match(r'<figure [^>]*id="((fig|tab)-[^"]+)"', p):
            count[m[2]] += 1
            names[m[1]] = f'{"Figure" if m[2] == "fig" else "Table"} {count[m[2]]}'
            p = p.replace('<figcaption>', f'<figcaption><b>{names[m[1]]}.</b> ', 1)
            if '<figcaption>' not in p:
                problems.append(f'{key}: {m[1]} has no caption')
        elif m := re.match(r'<div class="eq" id="(eq-[^"]+)">', p):
            count['eq'] += 1
            names[m[1]] = f'Equation {count["eq"]}'
            p = p.replace('</div>', f'<span class="en">({count["eq"]})</span></div>', 1)
        out.append(p)
    text = ''.join(out)

    def ref(m):
        if m[1] not in names:
            problems.append(f'{key}: unknown reference {m[1]}')
        return f'<a href="#{m[1]}">{names.get(m[1], "?")}</a>'
    text = re.sub(r'\{\{ref:([^}]+)\}\}', ref, text)
    used = []

    def cite(m):
        out = []
        for k in m[1].split(','):
            k = k.strip()
            if k not in refs:
                problems.append(f'{key}: unknown source {k}')
                continue
            if k not in used:
                used.append(k)
            out.append(f'<a href="#ref-{k}">{used.index(k) + 1}</a>')
        return f'<span class="cite">[{", ".join(out)}]</span>'
    text = re.sub(r'\{\{cite:([^}]+)\}\}', cite, text)
    for k in refs:
        if k not in used:
            problems.append(f'{key}: source {k} is never cited')
    if used:
        items = ''.join(f'<li id="ref-{k}">{link_urls(refs[k])}</li>' for k in used)
        text += f'<section id="sources" class="sources"><h2>Sources</h2><ol>{items}</ol></section>'
        toc.append(('sources', 'Sources'))
    ids = re.findall(r'\bid="((?:fig|tab|eq)-[^"]+)"', text)
    for i in ids:
        if i.startswith(('fig', 'tab')) and f'href="#{i}"' not in text:
            problems.append(f'{key}: the text never refers to {i}')
    return text, toc


def link_urls(text):
    return re.sub(r'(https?://[^\s<]+[^\s<.,)])', r'<a href="\1">\1</a>', html.escape(text, quote=False))


def equations(text):
    found = []

    def keep(m):
        found.append([html.unescape(m[1] or m[2]), bool(m[1])])
        return f'\x00{len(found) - 1}\x00'
    text = re.sub(r'\\\[(.+?)\\\]|\\\((.+?)\\\)', keep, text, flags=re.S)
    done = math(found)
    return re.sub(r'\x00(\d+)\x00', lambda m: done[int(m[1])], text)


def expand(text, key, up):
    text = re.sub(r'\{\{excerpt:([^}]+)\}\}', lambda m: excerpt(m[1], key), text)
    text = re.sub(r'\{\{code:([^}]+)\}\}', lambda m: code_link(m[1], key), text)
    text = re.sub(r'\{\{pr:(\d+)\}\}', rf'<a class="src" href="{GITHUB}/pull/\1">#\1</a>', text)

    def to(m):
        page, _, part = m[1].partition('#')
        if page != 'home' and page not in KEYS:
            problems.append(f'{key}: no page {page}')
        return (up + ('' if page == 'home' else page + '/') or './') + (f'#{part}' if part else '')
    text = re.sub(r'\{\{to:([^}]+)\}\}', to, text)
    return text.replace('{{m}}', up + f'media/{key}/').replace('{{site}}', up + 'media/')


def check_words(key, *texts):
    for t in texts:
        plain = re.sub(r'<pre>.*?</pre>|<script.*?</script>|<[^>]+>', ' ', t, flags=re.S)
        for pattern, why in BANNED.items():
            for m in re.finditer(pattern, plain, flags=re.I):
                around = ' '.join(plain[max(0, m.start() - 40):m.end() + 40].split())
                problems.append(f'{key}: "{m[0]}" ({why}): ...{around}...')


def head(key):
    f = SRC / 'pages' / key / 'page.json'
    return json.loads(f.read_text(encoding='utf-8')) if f.exists() else None


def menu(current, up):
    groups = ''
    for name, keys in ORDER:
        items = ''.join(
            f'<a href="{up}{k}/"{" aria-current=page" if k == current else ""}>{meta["menu"]}</a>'
            for k in keys if (meta := head(k)))
        groups += f'<div><b>{name}</b>{items}</div>' if items else ''
    return groups


def report(key, meta):
    folder = SRC / 'pages' / key
    text = (folder / 'page.html').read_text(encoding='utf-8')
    check_words(key, text, json.dumps(meta, ensure_ascii=False))
    text, toc = number(text, key, meta.get('refs', {}))
    items = ''.join(f'<li><a href="#{i}">{html.escape(n)}</a></li>' for i, n in toc)
    results = ''.join(f'<div><dt>{r[1]}</dt><dd>{r[0]}</dd></div>' for r in meta.get('results', []))
    code = ''.join(f'<li>{{{{code:{p}|{n}}}}}</li>' for n, p in meta.get('code', []))
    at = KEYS.index(key) if key in KEYS else 0
    near = ''
    for side, k in (('prev', KEYS[at - 1] if at else None), ('next', KEYS[at + 1] if at + 1 < len(KEYS) else None)):
        if k and (m := head(k)):
            near += f'<a class="{side}" href="{{{{to:{k}}}}}"><span>{"Previous" if side == "prev" else "Next"}</span>{m["title"]}</a>'
    return f'''<header class="rhead"><div class="wrap">
<div class="rt"><h1>{meta["title"]}</h1><p class="abstract">{meta["abstract"]}</p></div>
<dl class="rres">{results}</dl></div></header>
<div class="wrap report">
<nav class="rtoc" aria-label="On this page"><ol>{items}</ol><div class="rcode"><b>Source</b><ul>{code}</ul></div></nav>
<article class="rbody">{text}</article></div>
<nav class="wrap near" aria-label="Other reports">{near}</nav>'''


def index():
    out = ''
    for name, keys in ORDER:
        items = ''.join(f'<li><a href="{{{{to:{k}}}}}"><b>{m["title"]}</b><span>{m["summary"]}</span></a></li>' for k in keys if (m := head(k)))
        out += f'<div class="rgroup"><h3>{name}</h3><ul>{items}</ul></div>' if items else ''
    return out


SEASONS = json.loads((SRC / 'seasons.json').read_text(encoding='utf-8'))  # newest first, the first one is the current season
TEAM = json.loads((SRC / 'team.json').read_text(encoding='utf-8'))
TERMS = TEAM['terms']  # semesters, newest first. The first one is on the page, and the others fold below it


def person(key, role, small=False):
    p = TEAM['people'][key]
    github = f'https://github.com/{p["github"]}' if p.get('github') else ''
    photo = p.get('photo') or (github and f'{github}.png?size={96 if small else 144}')
    size = 48 if small else 72
    face = f'<img src="{"" if photo.startswith("https:") else "{{site}}"}{photo}" referrerpolicy="no-referrer" alt="" width="{size}" height="{size}" loading="lazy">' if photo else \
        f'<i aria-hidden="true">{"".join(p["name"].split()[i][0] for i in (0, -1))}</i>'
    sites = [(site, url) for site, url in (('GitHub', github), ('LinkedIn', p.get('linkedin')), ('Website', p.get('website'))) if url]
    if small:  # one link, the best one
        url = (sites[-1:] or [('', '')])[0][1]
        name = f'<a href="{url}">{p["name"]}</a>' if url else p['name']
        return f'<li>{face}<div><b>{name}</b><span>{role}</span></div></li>'
    links = ''.join(f'<a href="{url}" aria-label="{site}, {p["name"]}">{site}</a>' for site, url in sites)
    return f'<li>{face}<div><b>{p["name"]}</b><span>{role}</span><p>{links}</p></div></li>'


def team(term):
    return f'<ul class="people">{"".join(person(*p) for p in term["people"])}</ul>'


def crew(term):
    """The groups that autonomous works with, as the left and the right part of a row."""
    more = term['with']
    groups = ''.join(f'<div><h4>{name}</h4><ul class="people small">{"".join(person(*p, small=True) for p in people)}</ul></div>' for name, people in more['groups'])
    return f'<div class="lead"><h3>{more["title"]}</h3><p>{more["text"]}</p><ul class="people small">{person(*more["lead"], small=True)}</ul></div><div class="groups">{groups}</div>'


def road():
    out = ''.join(f'<li{"" if kind == "done" else f' class="{kind}"'}><b>{when}</b><span>{what}</span></li>' for kind, when, what in SEASONS[0]['road'])
    return f'<ol class="road" style="--n:{len(SEASONS[0]["road"])}">{out}</ol>'


def past():
    """The teams of earlier semesters, and a link to the site of each earlier season that archive/<season>/ has."""
    out = ''.join(f'<details class="data"><summary>{t["term"]}</summary>{team(t)}<div class="crew">{crew(t)}</div></details>' for t in TERMS[1:])
    sites = ''.join(f'<p><a href="{s["season"]}/">The site of {s["season"]}, {s["car"]}</a></p>' for s in SEASONS[1:] if (HERE / 'archive' / s['season']).exists())
    return f'<div class="past"><h3>Earlier semesters</h3>{out}{sites}</div>' if out or sites else ''


def share(key):
    """The link preview of a page. The hash in the address makes chat apps load a new picture."""
    picture = SRC / 'pages' / key / 'share.jpg'
    if not picture.exists():
        problems.append(f'{key}: no share.jpg. Write share.html and run share.py {key}')
        return dict(share='', share_alt='')
    out = DIST / 'media' / 'share' / f'{key}.jpg'
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(picture, out)
    tag = hashlib.sha256(picture.read_bytes()).hexdigest()[:8]
    return dict(share=f'media/share/{key}.jpg?{tag}', share_alt=html.escape(f'LHR Autonomous: {head(key)["share"]["title"]}'))


def template():
    return (SRC / 'template.html').read_text(encoding='utf-8').replace('{{theme}}', (SRC / 'theme.js').read_text(encoding='utf-8'))


def write(key, up):
    folder = SRC / 'pages' / key
    meta = head(key)
    if key == 'home':
        body = (folder / 'page.html').read_text(encoding='utf-8')
        check_words(key, body)
        body = re.sub(r'\{\{svg:(\w+)\}\}', lambda m: (folder / 'figs' / f'{m[1]}.svg').read_text(encoding='utf-8'), body)
        body = body.replace('{{reports}}', index()).replace('{{team}}', team(TERMS[0])).replace('{{crew}}', crew(TERMS[0])).replace('{{road}}', road()).replace('{{past}}', past())
        body = re.sub(r'\{\{term:(\w+)\}\}', lambda m: TERMS[0][m[1]], body)
        body = re.sub(r'\{\{season:(\w+)\}\}', lambda m: SEASONS[0][m[1]], body)
    else:
        body = report(key, meta)
    body = equations(expand(body, key, up))
    out = DIST if key == 'home' else DIST / key
    out.mkdir(parents=True, exist_ok=True)
    media = DIST / 'media' / key
    shutil.rmtree(media, ignore_errors=True)
    used = set(re.findall(r'media/%s/([\w./-]+)' % key, body))
    for f in used:
        if (folder / 'media' / f).exists():
            (media / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(folder / 'media' / f, media / f)
        else:
            problems.append(f'{key}: missing media/{f}')
    charts = folder / 'charts.js'
    script = ''
    if charts.exists():
        data = json.dumps(page_data(folder), separators=(',', ':'), ensure_ascii=False)
        (out / 'page.js').write_text(f"(() => {{\n'use strict';\nconst data = {data};\n"
                                     f'{charts.read_text(encoding="utf-8")}\ndrawCharts(data);\n}})();\n',
                                     encoding='utf-8', newline='\n')
        script = '<script src="page.js"></script>'
    for name in set(re.findall(r'data-chart="([^"]+)"', body)):
        if not charts.exists() or not re.search(r"chart\(\s*'%s'" % re.escape(name), charts.read_text(encoding='utf-8')):
            problems.append(f'{key}: no chart {name} in charts.js')
    t = template()
    title = 'LHR Autonomous' if key == 'home' else f'{meta["title"]} | LHR Autonomous'
    fill = dict(title=title, summary=html.escape(meta['summary']), url=SITE + ('' if key == 'home' else key + '/'), root=SITE, up=up, home=up or './', menu=menu(key, up), body=body,
                page_script=script, footer=SEASONS[0]['footer'], kind='home' if key == 'home' else 'doc', **share(key))
    for k, v in fill.items():
        t = t.replace('{{%s}}' % k, v)
    left = re.findall(r'\{\{[^}]*\}\}', t)
    if left:
        problems.append(f'{key}: macros that nothing replaced: {left[:5]}')
    (out / 'index.html').write_text(t, encoding='utf-8', newline='\n')
    words = len(re.sub(r'<(script|pre|math).*?</\1>|<[^>]+>', ' ', body, flags=re.S).split())
    size = sum(f.stat().st_size for f in media.rglob('*') if f.is_file()) if media.exists() else 0
    print(f'{key:13s} {words:6d} words  {len(re.findall("<figure", body)):3d} figures  {size / 1e6:5.1f} MB media')


def not_found():
    """404.html answers at any depth, so its links start at the root."""
    t = template()
    body = '<section class="band"><div class="wrap"><h2>This page is not here.</h2><p style="margin-top:18px">The address may be old. ' \
        'Start again from <a href="/">the main page</a>.</p></div></section>'
    for k, v in dict(title='Page not found | LHR Autonomous', summary='', url=SITE, root=SITE, up='/', home='/', menu=menu('', '/'),
                     body=body, page_script='', footer=SEASONS[0]['footer'], kind='home', **share('home')).items():
        t = t.replace('{{%s}}' % k, v)
    (DIST / '404.html').write_text(t, encoding='utf-8', newline='\n')


def check_links():
    pages = {f.parent: f.read_text(encoding='utf-8') for f in DIST.rglob('index.html')}
    ids = {k: set(re.findall(r'\bid="([^"]+)"', t)) for k, t in pages.items()}
    for folder, t in pages.items():
        name = folder.relative_to(DIST).as_posix()
        for link in re.findall(r'(?:href|src|poster)="([^"]+)"', t):
            if link.startswith(('http', 'data:', 'mailto:')):
                continue
            path, _, part = link.partition('#')
            to = (folder / path).resolve()
            if not to.exists():
                problems.append(f'{name}: the link {link} leads nowhere')
            elif part and to in ids and part not in ids[to]:
                problems.append(f'{name}: the link {link} has no such part')


def main():
    only = sys.argv[1:]
    if not only:
        shutil.rmtree(DIST, ignore_errors=True)
    DIST.mkdir(exist_ok=True)
    videos.fetch()
    need_pin()
    (DIST / 'site.css').write_text((SRC / 'site.css').read_text(encoding='utf-8'), encoding='utf-8', newline='\n')
    code = '\n'.join((SRC / f).read_text(encoding='utf-8') for f in ('core.js', 'chart.js'))
    (DIST / 'site.js').write_text(code, encoding='utf-8', newline='\n')
    for folder in ('media', 'fonts'):
        (DIST / folder).mkdir(exist_ok=True)
        for f in (HERE / folder).iterdir():
            if f.is_file():
                shutil.copy(f, DIST / folder / f.name)
    for s in SEASONS[1:]:
        if (HERE / 'archive' / s['season']).exists():
            shutil.copytree(HERE / 'archive' / s['season'], DIST / s['season'], dirs_exist_ok=True)
    for key in ['home', *KEYS, *(k for k in only if k.startswith('_'))]:
        if (not only or key in only) and (SRC / 'pages' / key / 'page.html').exists():
            write(key, '' if key == 'home' else '../')
    if not only:
        not_found()
        check_links()
    if problems:
        print('\nPROBLEMS')
        print('\n'.join(dict.fromkeys(problems)))
        sys.exit(1)


if __name__ == '__main__':
    main()

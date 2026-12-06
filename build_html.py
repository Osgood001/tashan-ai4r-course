#!/usr/bin/env python3
"""Render ipynb into static Gallery pages, without execution or source changes."""
from __future__ import annotations
import argparse
from base64 import b64encode
import html
import hashlib
import fnmatch
import json
import mimetypes
import os
from pathlib import Path
import shutil
from urllib.parse import quote, unquote, urlsplit, urlencode, urlunsplit
from uuid import UUID
import nbformat
from nbconvert import HTMLExporter
from bs4 import BeautifulSoup
from pygments.formatters import HtmlFormatter

ASSETS = Path(__file__).resolve().parent / 'notebook_web_assets'
if not ASSETS.is_dir():
    ASSETS = Path(__file__).resolve().parents[1] / 'assets'


def file_url(gallery, name):
    """Stable page route, not an expiring download URL."""
    return gallery.rstrip('/') + '/files/' + quote(name, safe='/')


def relative_url(target, current):
    return quote(os.path.relpath(target, current.parent).replace(os.sep, '/'), safe='/')


def runtime_url(config):
    """Only show Run when the project supplies a real destination."""
    if config.get('run_url'):
        parts = urlsplit(config['run_url'])
        if parts.scheme != 'https' or not parts.netloc:
            raise ValueError('run_url must be an absolute HTTPS URL')
        return config['run_url']
    if config.get('gallery_id'):
        gid = str(UUID(str(config['gallery_id'])))
        if not config.get('gallery_url'):
            raise ValueError('gallery_id requires gallery_url to select the correct site')
        parts = urlsplit(config['gallery_url'])
        return urlunsplit((parts.scheme, parts.netloc, '/code/workspace', urlencode({'type': 'running', 'gid': gid}), ''))
    return ''


def render_body(path, root, output_path, destinations, config):
    notebook = nbformat.read(path, as_version=4)
    hidden = set(config.get('hide_cell_tags', ['hide-web', 'remove_cell']))
    # Filter the in-memory copy only; never rewrite source cells or outputs.
    notebook.cells = [c for c in notebook.cells if not hidden.intersection(c.metadata.get('tags', []))
                      and not any(marker in c.source for marker in config.get('hide_cell_source_contains', []))]
    exporter = HTMLExporter(template_name='basic', exclude_input_prompt=True, exclude_output_prompt=True)
    body, _ = exporter.from_notebook_node(notebook, resources={'metadata': {'path': str(path.parent)}})
    soup = BeautifulSoup(body, 'html.parser')
    for image in soup.find_all('img', src=True):
        src = image['src']; parts = urlsplit(src)
        if parts.scheme or src.startswith('//'):
            continue
        local = (path.parent / unquote(parts.path)).resolve()
        if not local.is_relative_to(root) or not local.is_file():
            raise FileNotFoundError(f'{path.name}: missing/unsafe image {src}')
        mime = mimetypes.guess_type(local.name)[0] or 'application/octet-stream'
        image['src'] = f'data:{mime};base64,' + b64encode(local.read_bytes()).decode()
    for link in soup.find_all('a', href=True):
        href = link['href']; parts = urlsplit(href)
        if parts.scheme.lower() in {'javascript', 'vbscript', 'data'}:
            del link['href']; continue
        if parts.scheme or href.startswith(('#', '//')):
            # GitHub's file viewer is not a PPT download endpoint.
            if parts.netloc == 'github.com' and '/blob/' in parts.path and Path(parts.path).suffix.lower() in {'.ppt', '.pptx'}:
                link['href'] = urlunsplit((parts.scheme, parts.netloc, parts.path.replace('/blob/', '/raw/', 1), parts.query, parts.fragment))
            continue
        target = (path.parent / unquote(parts.path)).resolve()
        fragment = '#' + parts.fragment if parts.fragment else ''
        suffix = ('?' + parts.query if parts.query else '') + fragment
        if not parts.path:
            link['href'] = suffix or '#'
        elif target in destinations:
            link['href'] = relative_url(destinations[target], output_path) + suffix
        elif target.is_relative_to(root):
            if target.suffix.lower() in {'.ppt', '.pptx'} and config.get('github_download_base'):
                link['href'] = config['github_download_base'].rstrip('/') + '/' + quote(target.relative_to(root).as_posix(), safe='/') + suffix
                continue
            link['href'] = (file_url(config['gallery_url'], target.relative_to(root).as_posix()) if config.get('gallery_url') else relative_url(target, output_path)) + suffix
    toc = []
    for i, h in enumerate(soup.find_all(['h1', 'h2', 'h3'])):
        if not h.get('id'): h['id'] = f'section-{i+1}'
        toc.append(f'<a class="depth-{h.name[-1]}" href="#{html.escape(h["id"],quote=True)}">{html.escape(h.get_text().strip().rstrip("¶"))}</a>')
    return str(soup), ''.join(toc)


def build(root, config):
    root = root.resolve()
    run_url = runtime_url(config)
    if config.get('github_download_base'):
        parts = urlsplit(config['github_download_base'])
        if parts.scheme != 'https' or not parts.netloc:
            raise ValueError('github_download_base must be an absolute HTTPS URL')
    output = (root / config.get('output_dir', 'course_content/html')).resolve()
    if output == root or not output.is_relative_to(root):
        raise ValueError('output_dir must be a subdirectory of the project root')
    if config.get('gallery_url') and (urlsplit(config['gallery_url']).scheme != 'https' or '/gallery/' not in urlsplit(config['gallery_url']).path or '/files/' in urlsplit(config['gallery_url']).path):
        raise ValueError('gallery_url must be the HTTPS Gallery home URL, without /files/')
    if any(not isinstance(marker, str) or not marker.strip() for marker in config.get('hide_cell_source_contains', [])):
        raise ValueError('Hidden source markers must be nonempty, specific strings')
    paths = sorted({p.resolve() for pattern in config['notebooks'] for p in root.glob(pattern)
                    if p.is_file() and p.suffix.lower() == '.ipynb' and not p.resolve().is_relative_to(output)
                    and not any(part.startswith('.') for part in p.relative_to(root).parts)
                    and not any(fnmatch.fnmatchcase(p.relative_to(root).as_posix(), rule) for rule in config.get('exclude_notebooks', []))})
    if not paths or any(not p.is_relative_to(root) for p in paths):
        raise ValueError('No notebooks found, or a notebook escapes the project root')
    ordered = [(root / name).resolve() for name in config.get('notebook_order', [])]
    if len(set(ordered)) != len(ordered) or any(p not in paths for p in ordered):
        raise ValueError('notebook_order must contain unique selected notebook paths')
    paths = ordered + [p for p in paths if p not in ordered]
    originals = {p: p.read_bytes() for p in paths}
    destinations = {p: output / p.relative_to(root).with_suffix('.html') for p in paths}
    if len(set(destinations.values())) != len(paths):
        raise ValueError('Selected notebook names collide after changing their suffix to .html')
    output.mkdir(parents=True, exist_ok=True)
    static = output / '_static';static.mkdir(exist_ok=True)
    for filename in ['reader.js', 'mathjax.js', 'MATHJAX-LICENSE.txt', 'MATHJAX-NOTICE.txt']:
        shutil.copy2(ASSETS / filename, static / filename)
    gap = max(48, int(config.get('fullscreen_clearance_px', 56)))
    css = (ASSETS / 'style.css').read_text() + HtmlFormatter().get_style_defs('.highlight')
    css += f'\n.topbar{{padding-right:{gap+12}px}}\n@media(min-width:1025px){{.toplinks{{margin-right:{gap}px}}}}\n'
    style_version = hashlib.sha256(css.encode()).hexdigest()[:12]
    reader_version = hashlib.sha256((static / 'reader.js').read_bytes()).hexdigest()[:12]
    (static / 'style.css').write_text(css)
    titles = config.get('titles', {})
    def title(p): return titles.get(p.relative_to(root).as_posix(), p.stem.replace('_', ' '))
    pages = [(p, destinations[p]) for p in paths]
    if not any(dest == output / 'index.html' for dest in destinations.values()):
        pages.insert(0, (None, output / 'index.html'))
    for p, dest in pages:
        dest.parent.mkdir(parents=True, exist_ok=True)
        page_title = title(p) if p else config.get('title', 'Notebook 课程导航')
        chapters = ''.join(f'<li><a href="{relative_url(destinations[n],dest)}" class="{"active" if n==p else ""}">{html.escape(title(n))}</a></li>' for n in paths)
        body, toc = render_body(p,root,dest,destinations,config) if p else ('','')
        if not body.strip(): body = '<p>选择课程阅读，点击“查看和运行 Notebook”进入对应文件。</p><ul class="chapters">'+chapters+'</ul>'
        action = p.relative_to(root).as_posix() if p else config.get('entry_notebook', paths[0].relative_to(root).as_posix())
        if (root / action).resolve() not in paths: raise ValueError('entry_notebook must match one of the selected notebooks')
        source = file_url(config['gallery_url'],action) if config.get('gallery_url') else relative_url(root/action,dest)
        label = '查看和运行 Notebook' if config.get('gallery_url') else '查看 Notebook 源文件'
        buttons = '<a href="'+html.escape(source,quote=True)+'">'+label+'</a>'
        if config.get('github_url'):
            buttons += '<a href="'+html.escape(config['github_url'],quote=True)+'">GitHub</a>'
        home = relative_url(output/'index.html',dest);static_url=relative_url(static,dest)
        page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(page_title)}</title><link rel="stylesheet" href="{static_url}/style.css?v={style_version}">
<script>window.MathJax={{tex:{{inlineMath:[['$','$'],['\\\\(','\\\\)']],displayMath:[['$$','$$'],['\\\\[','\\\\]']]}},options:{{enableMenu:false}},svg:{{fontCache:'global'}}}};</script><script defer src="{static_url}/mathjax.js"></script></head><body data-run-url="{html.escape(run_url,quote=True)}">
<header class="topbar"><button class="menu" aria-label="打开目录" aria-expanded="false">☰</button><a class="brand" href="{home}">{html.escape(config.get('title','Notebook 课程'))}</a><nav class="toplinks" aria-label="相关链接">{buttons}</nav></header>
<aside class="sidebar"><input class="search" type="search" placeholder="搜索课程…" aria-label="搜索课程"><h2>课程目录</h2><ul class="chapters">{chapters}</ul><p class="empty-search">没有匹配的课程</p></aside>
<main><div class="breadcrumb"><a href="{home}">课程首页</a></div><h1 class="page-title">{html.escape(page_title)}</h1><article class="notebook">{body}</article><footer class="footer"><a href="{html.escape(source,quote=True)}">Notebook 原文与归属</a> · <a href="{static_url}/MATHJAX-NOTICE.txt">MathJax 归属说明</a></footer></main><aside class="toc"><h2>本页目录</h2>{toc}</aside><script src="{static_url}/reader.js?v={reader_version}"></script></body></html>'''
        soup=BeautifulSoup(page,'html.parser')
        for link in soup.find_all('a',href=True):
            if link.find_parent('ul',class_='chapters') or 'brand' in link.get('class',[]) or link.find_parent(class_='breadcrumb'):
                link['target']='_self'
                continue
            if link['href'].startswith('#'):
                link.attrs.pop('target',None)
            else:
                if not link.get('target'):link['target']='_blank'
                if link['target']=='_blank':
                    link['rel']=list(dict.fromkeys([*link.get('rel',[]),'noopener','noreferrer']))
        dest.write_text(str(soup),encoding='utf-8');print('Built',dest.relative_to(output))
    assert all(p.read_bytes()==data for p,data in originals.items()), 'Source notebook was modified'
    print('Entry:',output/'index.html')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path.cwd())
    parser.add_argument('--config',default='notebook-web.json')
    args=parser.parse_args();root=args.root.resolve()
    build(root,json.loads((root/args.config).read_text()))

if __name__=='__main__':main()

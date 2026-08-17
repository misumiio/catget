#!/usr/bin/env python3
"""批量下载推特视频脚本

用法:
  1) 下载指定推文链接的视频:
       python3 tweet_video_downloader.py URL1 URL2 ...
       python3 tweet_video_downloader.py -f urls.txt

  2) 下载指定账号的所有视频(媒体时间线):
       python3 tweet_video_downloader.py -u SCREEN_NAME
       python3 tweet_video_downloader.py --user aowushayu

  3) 下载自己账号所有点赞的视频:
       python3 tweet_video_downloader.py --likes
       也可以指定其他账号(前提是对方公开了点赞列表):
       python3 tweet_video_downloader.py --likes SCREEN_NAME

  4) 综合选项:
       -o, --output-dir DIR   输出目录, 默认当前目录
       -c, --cookies BROWSER  浏览器 cookies 来源, 默认 firefox
                              (firefox / chromium / chrome / edge 等)
       -n, --name-length N    文件名使用推文前 N 个字, 默认 15
       --no-skip              不跳过已下载过的推文
       --no-select            跳过交互式选择, 直接下载全部
       --limit N              用户/点赞模式最多下载 N 个视频

  交互式选择 (默认开启, --no-select 可跳过):
    获取列表后会弹出复选框界面, 支持:
      ↑↓ / jk     移动光标
      Space       切换选中
      a / n       全选 / 全不选 (当前筛选结果)
      r           从第一个选到光标处 (其余取消)
      /           进入筛选模式 (按关键词过滤)
      PgUp/PgDn   翻页  g/G 跳到最顶/最底
      Enter       确认选择  Esc/q 取消

注意:
  - 需要 yt-dlp 和 gallery-dl 已安装, 且 ffmpeg 可用。
  - 推特视频使用了 HLS 分轨(独立视频流 + 音频流), 本脚本通过 yt-dlp
    分别下载后用 ffmpeg 合并, 不会出现"前几秒只有声音没有画面"的问题。
"""

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

# Twitter/X 推文 URL 正则
TWEET_URL_RE = re.compile(
    r'https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/'
    r'(?:[^/]+|i/web)/status(?:es)?/(?P<id>\d+)'
)

# 需要从推文内容里剥离的 @ 提及和 t.co 短链
MENTION_RE = re.compile(r'@\w+')
TCO_URL_RE = re.compile(r'https?://t\.co/\S+')
# 文件名非法字符 (Windows + Unix), 替换为下划线
INVALID_FN_CHARS = re.compile(r'[\\/:*?"<>|\n\r\t]')


def clean_tweet_text(text: str) -> str:
    """清理推文文本: 去掉 @提及 和 t.co 短链, 压缩空白。"""
    if not text:
        return ''
    text = MENTION_RE.sub('', text)
    text = TCO_URL_RE.sub('', text)
    # 去掉零宽字符
    text = re.sub(r'[\u200B\u200C\u200D\uFEFF]', '', text)
    # 压缩连续空白
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def sanitize_filename(name: str) -> str:
    """把字符串转为合法文件名。"""
    name = INVALID_FN_CHARS.sub('_', name)
    name = name.strip().strip('.')
    return name or 'untitled'


def make_filename(text: str, tweet_id: str, name_length: int) -> str:
    """根据推文前 N 个字 + tweet id 生成文件名 (不含扩展名)。"""
    cleaned = clean_tweet_text(text)
    head = cleaned[:name_length] if cleaned else tweet_id
    head = sanitize_filename(head)
    return f'{head} [{tweet_id}]'


def extract_tweet_id(url: str) -> str:
    """从推文 URL 里提取 tweet id。"""
    m = TWEET_URL_RE.search(url)
    if m:
        return m.group('id')
    # 纯数字
    if url.isdigit():
        return url
    raise ValueError(f'无法解析推文 ID: {url}')


def find_gallery_dl() -> str:
    exe = shutil.which('gallery-dl')
    if not exe:
        die('未找到 gallery-dl, 请先安装: pip install --user gallery-dl')
    return exe


def find_yt_dlp() -> str:
    exe = shutil.which('yt-dlp')
    if not exe:
        die('未找到 yt-dlp, 请先安装: pip install --user yt-dlp')
    return exe


def check_ffmpeg() -> None:
    if not shutil.which('ffmpeg'):
        die('未找到 ffmpeg, 合并推特分轨视频需要它, 请先安装。')


def die(msg: str) -> None:
    print(f'错误: {msg}', file=sys.stderr)
    sys.exit(1)


def get_self_user_id_from_cookies(cookies_browser: str) -> str | None:
    """从浏览器 cookies 里的 twid cookie 提取当前登录用户 ID。

    twid 格式: u%3D<user_id>  (URL 编码的 u=<user_id>)
    """
    import sqlite3
    import tempfile
    browser_paths = {
        'firefox': os.path.expanduser('~/.mozilla/firefox'),
        'chromium': os.path.expanduser('~/.config/chromium'),
        'chrome': os.path.expanduser('~/.config/google-chrome'),
        'edge': os.path.expanduser('~/.config/microsoft-edge'),
    }
    base = browser_paths.get(cookies_browser, '')
    db_path = None
    if cookies_browser == 'firefox':
        for prof in sorted(Path(base).glob('*'), reverse=True):
            cand = prof / 'cookies.sqlite'
            if cand.exists():
                db_path = cand
                break
    else:
        cand = Path(base) / 'Default' / 'Cookies'
        if cand.exists():
            db_path = cand

    if not db_path:
        return None

    tmp = tempfile.mktemp(suffix='.sqlite')
    shutil.copy2(db_path, tmp)
    try:
        con = sqlite3.connect(tmp)
        cur = con.cursor()
        cur.execute(
            "SELECT value FROM moz_cookies WHERE name='twid' "
            "AND (host LIKE '%twitter.com' OR host LIKE '%x.com')",
        ) if cookies_browser == 'firefox' else cur.execute(
            "SELECT value FROM cookies WHERE name='twid' "
            "AND host_key LIKE '%twitter.com'",
        )
        row = cur.fetchone()
        con.close()
    except Exception:
        return None
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

    if not row or not row[0]:
        return None
    return urllib.parse.unquote(row[0]).replace('u=', '') or None


# ---------------------------------------------------------------------------
# 交互式选择界面
# ---------------------------------------------------------------------------

def tweet_id_to_date_str(tweet_id: str) -> str:
    """从 Twitter snowflake ID 提取日期 (YYYY-MM-DD)。"""
    from datetime import datetime, timezone
    twitter_epoch = 1288834974657
    ts = (int(tweet_id) >> 22) + twitter_epoch
    return datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime('%Y-%m-%d')


def interactive_select(
    items: list[dict], preview_length: int = 60
) -> list[dict] | None:
    """交互式复选框选择推文视频。

    按键:
      ↑↓ / jk     移动光标
      Space       切换选中
      a / n       全选 / 全不选 (当前筛选结果)
      r           从第一个选到光标处 (其余取消)
      /           进入/退出筛选模式
      PgUp/PgDn   翻页
      g / G       跳到最顶 / 最底
      Enter       确认选择
      Esc / q     取消

    返回选中的 items 列表; 取消则返回 None。
    """
    try:
        from prompt_toolkit import Application
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import Layout, HSplit, Window, FormattedTextControl
        from prompt_toolkit.styles import Style
        from prompt_toolkit.filters import Condition
        from prompt_toolkit.keys import Keys
    except ImportError:
        die('交互式选择需要 prompt_toolkit, 请安装: pip install --user prompt_toolkit')

    if not items:
        return items

    # 按 tweet_id 降序排列 (新→旧, Twitter ID 是时间 snowflake)
    sorted_items = sorted(items, key=lambda x: int(x['tweet_id']), reverse=True)
    n = len(sorted_items)
    selected = [True] * n
    cursor = [0]
    scroll = [0]
    filter_text = ['']
    filter_mode = [False]
    cancelled = [False]
    page_size = min(20, n)

    def get_filtered():
        ft = filter_text[0].lower()
        if not ft:
            return list(range(n))
        return [i for i in range(n)
                if ft in sorted_items[i].get('content', '').lower()
                or ft in sorted_items[i]['tweet_id']]

    def clamp_cursor():
        filtered = get_filtered()
        if not filtered:
            cursor[0] = 0
            return
        if cursor[0] >= len(filtered):
            cursor[0] = len(filtered) - 1
        if cursor[0] < 0:
            cursor[0] = 0
        if cursor[0] < scroll[0]:
            scroll[0] = cursor[0]
        elif cursor[0] >= scroll[0] + page_size:
            scroll[0] = max(0, cursor[0] - page_size + 1)

    def get_list_text():
        filtered = get_filtered()
        clamp_cursor()
        if not filtered:
            return [('class:info', '  (无匹配项)')]
        lines = []
        end = min(scroll[0] + page_size, len(filtered))
        for di in range(scroll[0], end):
            oi = filtered[di]
            item = sorted_items[oi]
            box = '[x]' if selected[oi] else '[ ]'
            date = tweet_id_to_date_str(item['tweet_id'])
            content = clean_tweet_text(item.get('content', ''))[:preview_length]
            prefix = ' ▶ ' if di == cursor[0] else '   '
            style = 'class:cursor' if di == cursor[0] else 'class:normal'
            lines.append((style, f'{prefix}{box} {date}  {content}'))
            if di < end - 1:
                lines.append(('', '\n'))
        if len(filtered) > page_size:
            lines.append(('', '\n'))
            lines.append(('class:info',
                          f'  ({scroll[0] + 1}\u2013{end} / {len(filtered)})'))
        return lines

    def get_title_text():
        cnt = sum(selected)
        fcnt = len(get_filtered())
        flt = f'  筛选: "{filter_text[0]}"' if filter_text[0] else ''
        return [('class:title',
                 f'  推文视频选择  共 {n} 个 \u00b7 已选 {cnt} 个 \u00b7 显示 {fcnt} 个{flt}')]

    def get_help_text():
        if filter_mode[0]:
            return [('class:help',
                     '  输入关键词筛选 \u00b7 Backspace 删除 \u00b7 Enter 确认 \u00b7 Esc 清除')]
        return [('class:help',
                 '  \u2191\u2193/jk \u79fb\u52a8 \u00b7 Space \u5207\u6362 \u00b7 '
                 'a \u5168\u9009 \u00b7 n \u5168\u4e0d\u9009 \u00b7 '
                 'r \u9009\u5230\u6b64\u5904 \u00b7 / \u7b5b\u9009 \u00b7 '
                 'Enter \u786e\u8ba4 \u00b7 Esc \u53d6\u6d88')]

    kb = KeyBindings()
    not_filter = Condition(lambda: not filter_mode[0])
    is_filter = Condition(lambda: filter_mode[0])

    def move_up(event):
        if cursor[0] > 0:
            cursor[0] -= 1

    def move_down(event):
        f = get_filtered()
        if cursor[0] < len(f) - 1:
            cursor[0] += 1

    def toggle(event):
        f = get_filtered()
        if f:
            selected[f[cursor[0]]] = not selected[f[cursor[0]]]

    def select_all(event):
        for i in get_filtered():
            selected[i] = True

    def deselect_all(event):
        for i in get_filtered():
            selected[i] = False

    def range_select(event):
        f = get_filtered()
        if f:
            for i in range(cursor[0] + 1):
                selected[f[i]] = True
            for i in range(cursor[0] + 1, len(f)):
                selected[f[i]] = False

    def page_up(event):
        cursor[0] = max(0, cursor[0] - page_size)

    def page_down(event):
        f = get_filtered()
        cursor[0] = min(len(f) - 1, cursor[0] + page_size) if f else 0

    def go_top(event):
        cursor[0] = 0

    def go_bottom(event):
        f = get_filtered()
        cursor[0] = max(0, len(f) - 1)

    def enter_filter(event):
        filter_mode[0] = True
        filter_text[0] = ''
        cursor[0] = 0
        scroll[0] = 0

    def confirm_filter(event):
        filter_mode[0] = False
        cursor[0] = 0
        scroll[0] = 0

    def clear_filter(event):
        filter_mode[0] = False
        filter_text[0] = ''
        cursor[0] = 0
        scroll[0] = 0

    def confirm(event):
        event.app.exit()

    def cancel(event):
        cancelled[0] = True
        event.app.exit()

    def filter_backspace(event):
        if filter_text[0]:
            filter_text[0] = filter_text[0][:-1]
            cursor[0] = 0
            scroll[0] = 0

    def filter_type(event):
        key = event.key_sequence[0].key
        if len(key) == 1 and key.isprintable():
            filter_text[0] += key
            cursor[0] = 0
            scroll[0] = 0

    # 注册按键 (非筛选模式)
    for key in ('up', 'k'):
        kb.add(key, filter=not_filter)(move_up)
    for key in ('down', 'j'):
        kb.add(key, filter=not_filter)(move_down)
    kb.add('space', filter=not_filter)(toggle)
    kb.add('a', filter=not_filter)(select_all)
    kb.add('n', filter=not_filter)(deselect_all)
    kb.add('r', filter=not_filter)(range_select)
    kb.add('pageup', filter=not_filter)(page_up)
    kb.add('pagedown', filter=not_filter)(page_down)
    kb.add('g', filter=not_filter)(go_top)
    kb.add('G', filter=not_filter)(go_bottom)
    kb.add('/', filter=not_filter)(enter_filter)
    kb.add('enter', filter=not_filter)(confirm)
    for key in ('escape', 'q'):
        kb.add(key, filter=not_filter)(cancel)

    # 注册按键 (筛选模式)
    kb.add('enter', filter=is_filter)(confirm_filter)
    kb.add('escape', filter=is_filter)(clear_filter)
    kb.add('c-h', filter=is_filter)(filter_backspace)
    kb.add(Keys.Any, filter=is_filter)(filter_type)
    kb.add('c-c')(cancel)

    style = Style([
        ('title', 'bold cyan'),
        ('cursor', 'reverse'),
        ('normal', ''),
        ('help', 'gray italic'),
        ('info', 'yellow'),
    ])

    root = HSplit([
        Window(FormattedTextControl(get_title_text), height=1),
        Window(FormattedTextControl(get_list_text), wrap_lines=False),
        Window(
            FormattedTextControl(
                lambda: [('class:help', f'  筛选> {filter_text[0]}\u2588')]
                if filter_mode[0] else [('', '')]
            ),
            height=1,
        ),
        Window(FormattedTextControl(get_help_text), height=1),
    ])

    app = Application(
        layout=Layout(root),
        key_bindings=kb,
        style=style,
        full_screen=True,
    )
    app.run()

    if cancelled[0]:
        return None
    return [sorted_items[i] for i in range(n) if selected[i]]


# ---------------------------------------------------------------------------
# 用 gallery-dl 枚举用户媒体 / 点赞列表, 拿到 tweet_id 和推文文本
# ---------------------------------------------------------------------------

def enumerate_tweets_via_gallery_dl(
    url: str, cookies_browser: str, limit: int | None = None
) -> list[dict]:
    """用 gallery-dl 的 --dump-json 拿到时间线上的视频推文列表。

    返回 [{'tweet_id': str, 'content': str, 'url': str}, ...]
    """
    gdl = find_gallery_dl()
    cmd = [
        gdl,
        '--cookies-from-browser', cookies_browser,
        '--filter', "extension in ('mp4', 'm4v')",
        '--simulate',
        '--dump-json',
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        # 把 gallery-dl 的报错透传给用户
        sys.stderr.write(proc.stderr)
        die(f'gallery-dl 枚举失败: {url}')

    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        die('gallery-dl 输出解析失败')

    # gallery-dl 的 dump-json 每条是 [type_code, ...]:
    #   type_code=2: 推文目录元数据 (所有推文都有, 含图 Only 推文)
    #   type_code=3: 实际文件 (带 url, filename, extension)
    # 必须只从 type_code=3 且 extension=mp4/m4v 的条目提取视频推文,
    # 否则会把只有图片的推文也当作视频推文。
    # type_code=2 的 content 字段用于获取推文文本。

    # 先收集每个 tweet_id 的推文文本 (来自 type_code=2)
    content_map: dict[str, str] = {}
    for item in data:
        if not isinstance(item, list) or not item or item[0] != 2:
            continue
        meta = item[-1]
        if not isinstance(meta, dict):
            continue
        tid = str(meta.get('tweet_id') or '')
        if tid:
            content_map[tid] = meta.get('content', '')

    # 再从 type_code=3 且 mp4/m4v 的条目提取视频推文
    results = []
    seen_ids = set()
    for item in data:
        if not isinstance(item, list) or not item or item[0] != 3:
            continue
        meta = item[-1]
        if not isinstance(meta, dict):
            continue
        if meta.get('extension') not in ('mp4', 'm4v'):
            continue
        tweet_id = str(meta.get('tweet_id') or '')
        if not tweet_id or tweet_id in seen_ids:
            continue
        seen_ids.add(tweet_id)
        results.append({
            'tweet_id': tweet_id,
            'content': content_map.get(tweet_id, meta.get('content', '')),
            'url': f'https://x.com/i/web/status/{tweet_id}',
        })
        if limit is not None and len(results) >= limit:
            break
    return results


# ---------------------------------------------------------------------------
# 用 yt-dlp Python API 下载单个推文视频
# ---------------------------------------------------------------------------

def download_one(
    yt_dlp_exe: str,
    tweet_url: str,
    out_dir: Path,
    temp_dir: Path,
    name_length: int,
    cookies_browser: str,
    skip_if_exists: bool,
) -> bool:
    """下载一个推文视频, 返回是否成功。"""

    # 先用 yt-dlp 取元数据 (标题/描述), 用来生成文件名
    meta_cmd = [
        yt_dlp_exe,
        '--cookies-from-browser', cookies_browser,
        '--dump-json',
        '--no-warnings',
        '--skip-download',
        tweet_url,
    ]
    proc = subprocess.run(meta_cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        print(f'  [失败] 获取元数据失败: {tweet_url}', file=sys.stderr)
        return False

    try:
        info = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print(f'  [失败] 解析元数据失败: {tweet_url}', file=sys.stderr)
        return False

    # yt-dlp 的 title 已经是 "uploader - text" 格式; 我们只要推文文本部分
    # 优先用 description (原始推文全文), 否则用 title
    title = info.get('title', '')
    description = info.get('description', '')
    video_id = str(info.get('id', ''))

    # title 格式 "uploader - 推文文本", 取最后一个 " - " 之后的部分作为推文文本
    tweet_text = description if description else title
    if ' - ' in title and not description:
        tweet_text = title.rsplit(' - ', 1)[-1]

    base_name = make_filename(tweet_text, video_id, name_length)
    out_template = str(out_dir / f'{base_name}.%(ext)s')

    # 跳过已下载
    if skip_if_exists:
        for ext in ('.mp4', '.mkv', '.webm'):
            if (out_dir / f'{base_name}{ext}').exists():
                print(f'  [跳过] 已存在: {base_name}{ext}')
                return True

    # 下载: 优先分轨 HLS (bestvideo+bestaudio), 用 ffmpeg 合并
    # yt-dlp 的 Twitter extractor 会正确处理 m3u8 分轨,
    # _format_sort_fields 已在 extractor 里设置为优先 m3u8, 这里用 best* 即可
    # 临时文件 (分轨下载、合并中间产物) 写入 temp_dir, 保护叠瓦盘
    dl_cmd = [
        yt_dlp_exe,
        '--cookies-from-browser', cookies_browser,
        '-f', 'bestvideo*+bestaudio/best',
        '--merge-output-format', 'mp4',
        '-P', f'temp:{temp_dir}',
        '-o', out_template,
        '--no-mtime',
        '--no-part',
        '--no-warnings',
        tweet_url,
    ]
    print(f'  [下载] {base_name}')
    proc = subprocess.run(dl_cmd)
    if proc.returncode != 0:
        print(f'  [失败] 下载失败: {tweet_url}', file=sys.stderr)
        return False
    return True


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description='批量下载推特(X)视频',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument('urls', nargs='*', help='推文链接 (可多个)')
    p.add_argument('-f', '--file', help='从文件读取推文链接 (每行一个)')
    p.add_argument('-u', '--user', metavar='SCREEN_NAME',
                   help='下载指定账号的所有视频 (媒体时间线)')
    p.add_argument('--likes', nargs='?', const='__SELF__',
                   help='下载点赞的视频; 不带参数=自己, 带参数=指定账号')
    p.add_argument('-o', '--output-dir', default='.',
                   help='输出目录, 默认当前目录')
    p.add_argument('--temp-dir', default='/tmp/catget',
                   help='临时文件目录 (分轨下载、合并中间产物), '
                        '默认 /tmp/catget, 写入 /tmp 可保护叠瓦盘')
    p.add_argument('-c', '--cookies', default='firefox',
                   help='浏览器 cookies 来源, 默认 firefox')
    p.add_argument('-n', '--name-length', type=int, default=15,
                   help='文件名使用推文前 N 个字, 默认 15')
    p.add_argument('--no-skip', action='store_true',
                   help='不跳过已下载过的推文')
    p.add_argument('--no-select', action='store_true',
                   help='跳过交互式选择, 直接下载全部')
    p.add_argument('--limit', type=int, default=None,
                   help='用户/点赞模式最多下载 N 个视频')
    return p.parse_args()


def collect_urls(args) -> list[dict]:
    """收集所有要下载的推文, 返回 [{'tweet_id','content','url'}, ...]。"""
    items: list[dict] = []

    # 1) 命令行直接给的 URL
    for url in args.urls:
        try:
            tid = extract_tweet_id(url)
            items.append({'tweet_id': tid, 'content': '', 'url': url})
        except ValueError as e:
            print(f'  [警告] {e}', file=sys.stderr)

    # 2) 文件里的 URL
    if args.file:
        fpath = Path(args.file)
        if not fpath.exists():
            die(f'文件不存在: {fpath}')
        for line in fpath.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            try:
                tid = extract_tweet_id(line)
                items.append({'tweet_id': tid, 'content': '', 'url': line})
            except ValueError as e:
                print(f'  [警告] {e}', file=sys.stderr)

    # 3) 用户媒体时间线
    if args.user:
        url = f'https://x.com/{args.user}/media'
        print(f'[*] 枚举账号 @{args.user} 的媒体时间线 ...')
        items.extend(enumerate_tweets_via_gallery_dl(
            url, args.cookies, args.limit))

    # 4) 点赞列表
    if args.likes:
        if args.likes == '__SELF__':
            print('[*] 下载自己账号的点赞视频 (需要登录态 cookies) ...')
            uid = get_self_user_id_from_cookies(args.cookies)
            if not uid:
                die('无法从浏览器 cookies 获取登录用户 ID, '
                    '请用 --likes YOUR_SCREEN_NAME 显式指定账号名')
            url = f'https://x.com/id:{uid}/likes'
            print(f'[*] 枚举自己的点赞列表 (用户 ID: {uid}) ...')
            items.extend(enumerate_tweets_via_gallery_dl(
                url, args.cookies, args.limit))
        else:
            url = f'https://x.com/{args.likes}/likes'
            print(f'[*] 枚举 @{args.likes} 的点赞列表 ...')
            items.extend(enumerate_tweets_via_gallery_dl(
                url, args.cookies, args.limit))

    return items


def main() -> None:
    args = parse_args()

    if not any([args.urls, args.file, args.user, args.likes]):
        print(__doc__)
        sys.exit(0)

    check_ffmpeg()
    yt_dlp_exe = find_yt_dlp()

    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    temp_dir = Path(args.temp_dir).expanduser().resolve()
    temp_dir.mkdir(parents=True, exist_ok=True)

    items = collect_urls(args)
    if not items:
        print('没有找到要下载的推文视频。')
        return

    # 去重
    seen = set()
    unique_items = []
    for it in items:
        if it['tweet_id'] in seen:
            continue
        seen.add(it['tweet_id'])
        unique_items.append(it)

    # 交互式选择 (除非 --no-select 或非终端环境)
    if not args.no_select and sys.stdin.isatty() and len(unique_items) > 1:
        selected = interactive_select(unique_items)
        if selected is None:
            print('已取消。')
            return
        unique_items = selected

    print(f'[*] 共 {len(unique_items)} 个推文视频待下载, 输出目录: {out_dir}')
    print(f'[*] 临时文件目录: {temp_dir}')
    skip_if_exists = not args.no_skip

    ok, fail = 0, 0
    for i, it in enumerate(unique_items, 1):
        if i > 1:
            time.sleep(random.uniform(0.5, 1.0))
        print(f'\n[{i}/{len(unique_items)}] {it["url"]}')
        success = download_one(
            yt_dlp_exe,
            it['url'],
            out_dir,
            temp_dir,
            args.name_length,
            args.cookies,
            skip_if_exists,
        )
        if success:
            ok += 1
        else:
            fail += 1

    print(f'\n[*] 完成: 成功 {ok}, 失败 {fail}, 共 {len(unique_items)}')


if __name__ == '__main__':
    main()

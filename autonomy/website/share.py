"""Makes the link preview of each page: the picture that chat apps, LinkedIn and email show for a link.

    python share.py                 every page
    python share.py home safety     only these pages

`share` in page.json holds the words, and share.html in the page folder holds the picture on the right.
The script writes share.jpg next to them. It needs Chrome (set CHROME if it is not in a usual place)
and Pillow. Look at each picture at full size and at 500 px, because a chat shows it small.
"""
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
PAGES = HERE / 'src' / 'pages'
FONTS = 'https://fonts.googleapis.com/css2?family=Montserrat:wght@600&family=Urbanist:wght@600;700&display=block'
PLACES = [
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    'google-chrome', 'chromium', 'chromium-browser',
]


def chrome():
    for place in [os.environ.get('CHROME', ''), *PLACES]:
        if place and (found := shutil.which(place)):
            return found
    sys.exit('Install Chrome, or set CHROME to its path.')


def card(folder):
    words = json.loads((folder / 'page.json').read_text(encoding='utf-8'))['share']
    art = (folder / 'share.html').read_text(encoding='utf-8')
    style = ';'.join(f'--{k}:{words[k]}px' for k in ('col', 'size', 'lane') if k in words)
    # The home page says the same in its line.
    team = '' if folder.name == 'home' else '<div class="team">Longhorn Racing Electric, UT Austin</div>'
    return f'''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><base href="{HERE.as_uri()}/">
<link rel="stylesheet" href="{html.escape(FONTS)}"><link rel="stylesheet" href="src/share.css"></head>
<body style="{style}"><div class="art">{art}</div>
<img class="logo" src="media/logo-white.png" alt="">
{team}<div class="words"><h1>{words["title"]}</h1><p>{words["line"]}</p></div><div class="lane"></div></body></html>'''


def main():
    browser = chrome()
    folders = sorted(f.parent for f in PAGES.glob('*/share.html'))
    names = sys.argv[1:] or [f.name for f in folders]
    for name in names:
        with tempfile.TemporaryDirectory() as tmp:
            page, shot = Path(tmp) / 'card.html', Path(tmp) / 'card.png'
            page.write_text(card(PAGES / name), encoding='utf-8')
            subprocess.run(
                [browser, '--headless=new', '--hide-scrollbars', '--allow-file-access-from-files',
                 f'--user-data-dir={tmp}/profile', '--force-device-scale-factor=2', '--window-size=1200,630',
                 '--virtual-time-budget=8000', f'--screenshot={shot}', page.as_uri()],
                check=True, capture_output=True, timeout=90)
            picture = Image.open(shot).convert('RGB').resize((1200, 630), Image.Resampling.LANCZOS)
        out = PAGES / name / 'share.jpg'
        picture.save(out, quality=90, subsampling=0, optimize=True, progressive=True)
        print(f'{name:13s} {out.stat().st_size / 1e3:4.0f} kB')


if __name__ == '__main__':
    main()

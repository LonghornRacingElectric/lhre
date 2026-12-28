"""The clips of the site, kept as files of a GitHub release and not in git.

python videos.py                                fetch the missing clips (build.py does this too)
python videos.py add src/pages/twin/media/x.mp4 upload a new clip and write it in videos.json

videos.json maps each clip to its SHA-256. The release file has that hash as its name, so an old
commit always finds its own clips.
"""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request

HERE = Path(__file__).resolve().parent
LIST = HERE / 'videos.json'
REPO = 'LonghornRacingElectric/lhre'
TAG = 'autonomous-website-media'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch():
    for name, want in json.loads(LIST.read_text(encoding='utf-8')).items():
        path = HERE / name
        if path.exists() and digest(path) == want:
            continue
        print(f'fetching {name}')
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix('.part')
        with urllib.request.urlopen(f'https://github.com/{REPO}/releases/download/{TAG}/{want}.mp4', timeout=120) as got:
            part.write_bytes(got.read())
        if digest(part) != want:
            part.unlink()
            sys.exit(f'{name}: the download does not match the hash in videos.json')
        part.replace(path)


def add(files):
    clips = json.loads(LIST.read_text(encoding='utf-8')) if LIST.exists() else {}
    with tempfile.TemporaryDirectory() as folder:
        for f in files:
            path = Path(f).resolve()
            clips[path.relative_to(HERE).as_posix()] = name = digest(path)
            shutil.copy(path, Path(folder) / f'{name}.mp4')
        copies = [str(p) for p in Path(folder).iterdir()]
        subprocess.run(['gh', 'release', 'upload', TAG, '--repo', REPO, '--clobber', *copies], check=True)
    LIST.write_text(json.dumps(dict(sorted(clips.items())), indent=2) + '\n', encoding='utf-8', newline='\n')


if __name__ == '__main__':
    add(sys.argv[2:]) if sys.argv[1:2] == ['add'] else fetch()

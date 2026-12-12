import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from beamng.generator import cockpit
from beamng.paths import REPO, VEHICLE, default_mod_dir

FRONTEND = REPO / "apps" / "BEVO" / "dashd" / "frontend"
SCRIPTS = ("lhr_dash_config.js", "lhr_dash_shim.js")


def inject(index_html):
    # The shim must replace the websocket before the app's deferred bundle runs, so it goes first in <head>.
    tags = "".join(f'<script src="./{name}"></script>' for name in SCRIPTS)
    if "<head>" not in index_html:
        raise ValueError("index.html has no <head>")
    if SCRIPTS[1] in index_html:
        return index_html
    return index_html.replace("<head>", "<head>" + tags, 1)


def build_app(frontend):
    if not (frontend / "node_modules").is_dir():
        raise SystemExit(f"{frontend} has no node_modules. Run npm ci there first.")
    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        raise SystemExit("npm is not on PATH.")
    # Relative asset paths, so the page loads from the mod folder and not from the web root.
    env = {**os.environ, "PUBLIC_URL": ".", "GENERATE_SOURCEMAP": "false"}
    subprocess.run([npm, "run", "build"], cwd=frontend, env=env, check=True)


def install(build, mod):
    if not (build / "index.html").is_file():
        raise SystemExit(f"{build} has no index.html. Build the app with --build first.")
    dest = mod / "vehicles" / VEHICLE / "dash"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(build, dest)
    # Bytes, not text: write_text would give CRLF line ends on Windows.
    (dest / "index.html").write_bytes(inject((dest / "index.html").read_text(encoding="utf-8")).encode("utf-8"))
    for rel, text in cockpit.dash_files().items():
        (mod / rel).write_bytes(text.encode("utf-8"))
    return dest


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m beamng.dash",
                                description="Put Orion's dash app (apps/BEVO/dashd/frontend) into the mod.")
    p.add_argument("--frontend", type=Path, default=FRONTEND)
    p.add_argument("--out", type=Path, help="mod folder (default: the BeamNG user folder's mods/unpacked)")
    p.add_argument("--build", action="store_true", help="run npm run build first (needs node_modules)")
    args = p.parse_args(argv)
    if args.build:
        build_app(args.frontend)
    dest = install(args.frontend / "build", args.out or default_mod_dir())
    print(f"installed the dash app in {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

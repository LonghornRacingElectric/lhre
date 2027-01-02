"""The server of the machines tool.

    python -m lhre_machines.server serve /etc/lhre/server.toml
    python -m lhre_machines.server token hil          # a token for [tokens], for the bot and for Beam
    python -m lhre_machines.server add hil SHA256     # what `deploy.py hil --join` calls
    python -m lhre_machines.server end hil            # a machine is gone, and could not say so
"""

import argparse
import contextlib
import ipaddress
import os
import pathlib
import secrets
import signal
import socket
import sqlite3
import sys
import threading
import time
import tomllib
import urllib.parse

from ..contract import Invalid
from . import listen, outside
from .access import Access, Refused
from .store import VERSION, Store
from .view import View

CONFIG = "/etc/lhre/server.toml"
DEVELOPMENT = pathlib.Path("~/.lhre-development-machine")


def address_of(text):
    host, _, port = text.rpartition(":")
    return str(ipaddress.ip_address(host)), int(port)


def development(host, marker):
    """A `who` that lets everybody in, or SystemExit.

    The real server must never run like this. So the site must listen on loopback, and a file in the
    home folder must hold the name of this computer. A copied home folder or config is not enough.
    """
    if not ipaddress.ip_address(host).is_loopback:
        raise SystemExit("--development needs a loopback address for the site.")
    name = socket.gethostname()
    if not marker.is_file() or marker.read_text(encoding="utf-8").strip() != name:
        raise SystemExit(f"--development turns the sign-in off. If {name} is your own computer, write its name "
                         f"into {marker}. Never do this on the telemetry server.")

    def who(headers):
        # A tunnel or a proxy adds these. Then the request does not come from this computer.
        if any(h.lower().startswith(("x-forwarded-", "cf-", "forwarded")) for h in headers):
            raise Refused("the sign-in is off, so this server takes no requests through a proxy")
        # Another web site can point its own name at this address. Its requests have that name here.
        if headers.get("Host", "").rpartition(":")[0] not in ("localhost", "127.0.0.1"):
            raise Refused("the sign-in is off, so open this server as localhost")
        return "developer@localhost"
    return who


def site_of(config):
    """The address of the site, as a browser writes it in `Origin`. Only from there can people claim a computer."""
    site = config.get("site", "")
    if site != f"https://{urllib.parse.urlsplit(site).netloc.lower()}" or site == "https://":
        raise SystemExit('server.toml needs the address of the site without a path, such as site = "https://jobs.example.org".')
    return site


def every(seconds, work, stop):
    """Call `work` now and then again and again, in its own thread."""
    def loop():
        work()
        while not stop.wait(seconds):
            work()
    threading.Thread(target=loop, daemon=True).start()


def tidy(store):
    """Drop old load, and make the backup of the night. An error is tried again in the next hour."""
    for what, work in (("drop old load", store.drop_old), ("make the backup", store.back_up)):
        try:
            work(time.time())
        except (sqlite3.Error, OSError) as error:
            print(f"cannot {what}: {error}", file=sys.stderr, flush=True)


def serve(path, without_sign_in, stop):
    config = tomllib.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    tokens = config.get("tokens", {})
    if not all(tokens.values()) or len(set(tokens.values())) < len(tokens):
        raise SystemExit("each machine needs its own token. `token NAME` makes one.")
    web, door = address_of(config["web"]), address_of(config["ingest"])
    if without_sign_in:
        who = development(web[0], DEVELOPMENT.expanduser())
        origins = {f"http://{host}:{web[1]}" for host in ("localhost", "127.0.0.1")}
    else:
        origins = {site_of(config)}
        access = Access(config["access"]["team"], config["access"]["audience"])

        def who(headers):
            return access.check(headers.get("Cf-Access-Jwt-Assertion")).get("email")

    os.umask(0o077)
    store = Store(config["database"], tokens)
    people = config.get("people", {})
    tailnet, ci = outside.Tailnet(), outside.Ci(people)
    view = View(store, config, tailnet, ci, time.time)
    overview = listen.overview_of(view)
    servers = [listen.site(web, who, view, overview, listen.read_site(), origins),
               listen.machines(door, view.known, store, overview, time.time)]
    every(outside.TAILNET_EVERY, lambda: tailnet.update() and view.look(), stop)
    every(outside.CI_EVERY, ci.update, stop)
    every(3600, lambda: tidy(store), stop)
    for server in servers:
        listen.run(server)
    print("site on {}:{}, machines on {}:{}".format(*servers[0].server_address[:2], *servers[1].server_address[:2]),
          file=sys.stderr, flush=True)
    stop.wait()
    for server in servers:
        server.shutdown()
        server.server_close()
    view.close()
    store.close()


@contextlib.contextmanager
def beside_the_server(path):
    """The config and the store, for a command while the server runs. Only the server makes the file or changes its tables."""
    config = tomllib.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    database = pathlib.Path(config["database"])
    if not database.is_file():
        raise SystemExit(f"{database} is not there. Start the server first.")
    with contextlib.closing(sqlite3.connect(database)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
    if version != VERSION:
        raise SystemExit(f"{database} has version {version} of the tables, and this command needs version {VERSION}. Deploy the server first.")
    with contextlib.closing(Store(database, config.get("tokens"))) as store:
        yield config, store


def add(path, name, sha256):
    """Take a new machine, and print what it must know: where it sends to, and the number of its last job."""
    with beside_the_server(path) as (config, store):
        host, port = address_of(config["ingest"])
        if ipaddress.ip_address(host).is_unspecified:
            raise SystemExit("`ingest` in server.toml must be the tailnet address of this server, so that a machine can know it.")
        last = store.join(name, sha256, time.time())
    print(f"server http://{f'[{host}]' if ':' in host else host}:{port}\nlast-number {last}")


def end(path, name):
    with beside_the_server(path) as (_, store):
        store.end(name, time.time())
    print(f"The token of {name} opens nothing any more, and {name} is off the site. Its jobs stay there.")


def main(words=None):
    parser = argparse.ArgumentParser(prog="lhre-server", description="The server of the machines tool.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("serve", help="Run the site and the address where the machines send to.")
    run.add_argument("config", help="server.toml")
    run.add_argument("--development", action="store_true", help="No sign-in. Only for your own computer.")
    token = commands.add_parser("token", help="Make a token for one machine.")
    token.add_argument("name")
    join = commands.add_parser("add", help="Let a new machine send. deploy.py NAME --join calls this.")
    join.add_argument("name")
    join.add_argument("sha256", help="the SHA-256 of its token. The token itself never leaves the machine")
    leave = commands.add_parser("end", help="Take a machine off the site that left and could not say so.")
    leave.add_argument("name")
    for command in (join, leave):
        command.add_argument("--config", default=CONFIG, help="server.toml")
    args = parser.parse_args(words)
    if args.command == "token":
        print(f'{args.name} = "{secrets.token_urlsafe(32)}"')
        print("Put this line under [tokens] in server.toml, and the token in the config of the machine.\n"
              "Then restart the server.", file=sys.stderr)
        return
    if args.command in ("add", "end"):
        os.umask(0o077)
        try:
            add(args.config, args.name, args.sha256) if args.command == "add" else end(args.config, args.name)
        except Invalid as error:
            raise SystemExit(f"{error}.") from None
        return
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    serve(args.config, args.development, stop)


if __name__ == "__main__":
    main()

#!/usr/bin/python3 -IS
"""`docker` inside a job. It puts new containers into the job's control group and changes nothing else.

Then it becomes the real docker, so signals, the exit code, the input and the terminal are untouched.
`agentd` copies this file to /var/lib/lhre/bin/docker.
"""

import json
import os
import re
import signal
import subprocess
import sys
import zlib

# Options that take the next word as their value.
DOCKER = {"--config", "-c", "--context", "-H", "--host", "-l", "--log-level", "--tlscacert", "--tlscert", "--tlskey"}
COMPOSE = {"--ansi", "--env-file", "-f", "--file", "--parallel", "--profile", "--progress",
           "--project-directory", "-p", "--project-name", "--workdir"}
MAKES_CONTAINERS = ("create", "run", "scale", "up", "watch")
BUILDS = (["build"], ["buildx", "build"], ["buildx", "bake"], ["image", "build"], ["builder", "build"])
# The names and the order that Compose uses.
FILES = ("compose.yaml", "compose.yml", "docker-compose.yml", "docker-compose.yaml")
OVERRIDES = ("compose.override.yml", "compose.override.yaml",
             "docker-compose.override.yml", "docker-compose.override.yaml")


def options(args, i, with_value):
    """The options from `i` on as (name, value), and the place of the first word that is not one."""
    found = []
    while i < len(args) and args[i].startswith("-") and args[i] not in ("-", "--"):
        word, i = args[i], i + 1
        if word.startswith("--"):
            name, sign, value = word.partition("=")
            takes_next = name in with_value and not sign
        else:  # `-D`, `-fFILE`, or both in one: `-DcNAME`
            at = next((n for n, letter in enumerate(word) if f"-{letter}" in with_value), len(word) - 1)
            name, value = f"-{word[at]}", word[at + 1:].removeprefix("=")
            takes_next = name in with_value and not value
        if takes_next:
            value, i = args[i] if i < len(args) else "", i + 1
        found.append((name, value))
    return found, i


def default_files(folder):
    """The files that Compose finds without `-f`: in this folder or the nearest one above it."""
    def first(names):
        return [f"{folder}/{n}" for n in names if os.path.exists(f"{folder}/{n}")][:1]
    while not first(FILES) and folder != os.path.dirname(folder):
        folder = os.path.dirname(folder)
    return first(FILES) + first(OVERRIDES)


def from_env_file(folder):
    """COMPOSE_FILE from `.env`, which Compose reads too."""
    try:
        with open(f"{folder}/.env", encoding="utf-8") as file:
            found = re.findall(r"^\s*(?:export\s+)?COMPOSE_FILE\s*=\s*[\"']?([^\"'\n#]+)", file.read(), re.MULTILINE)
    except FileNotFoundError:
        return None
    return found[-1].strip() if found else None


def compose(docker, args, at, env, group, label):
    """Add a last Compose file that puts each service into the job."""
    given, command = options(args, at, COMPOSE)
    if args[command:command + 1] == ["build"]:
        say_build()
    if command >= len(args) or args[command] not in MAKES_CONTAINERS:
        return args, env
    note_time(env)
    files = [value for name, value in given if name in ("-f", "--file")]
    if "-" in files:  # Both calls read the Compose file from the input.
        memory = os.memfd_create("compose")
        os.write(memory, sys.stdin.buffer.read())
        os.dup2(memory, 0)
        os.lseek(0, 0, os.SEEK_SET)
    asked = subprocess.run([docker, *args[1:command], "--profile", "*", "config", "--format", "json"],
                           check=False, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if "-" in files:
        os.lseek(0, 0, os.SEEK_SET)
    if asked.returncode:
        return args, env  # The real command stops with the same error, and says it.
    project = json.loads(asked.stdout)
    if args[command] != "run" or "--no-deps" not in args[command:]:
        refuse_to_take_over([docker, *args[1:at - 1]], project["name"], env)
    services = {name: {"cgroup_parent": group, "labels": [label]} for name in project.get("services") or {}}
    text = json.dumps({"services": services}, sort_keys=True)
    # The same text has the same name. Otherwise Compose makes running containers again.
    extra = f"{env['LHRE_RUN']}/compose-{zlib.crc32(text.encode()):x}.json"
    with open(extra, "w", encoding="utf-8") as file:
        file.write(text)
    if files:
        return [*args[:command], "-f", extra, *args[command:]], env
    folder = os.path.abspath(dict(given).get("--project-directory") or dict(given).get("--workdir") or ".")
    sign = env.get("COMPOSE_PATH_SEPARATOR", ":")
    used = env.get("COMPOSE_FILE") or from_env_file(folder) or sign.join(default_files(folder))
    return args, {**env, "COMPOSE_FILE": f"{used}{sign}{extra}"}


def refuse_to_take_over(docker, project, env):
    """Compose makes a running container again when its control group is another one. So a service that
    runs already would move into the job, and end with it."""
    asked = subprocess.run([*docker, "ps", "--filter", f"label=com.docker.compose.project={project}",
                            "--filter", "label=com.docker.compose.oneoff=False", "--format", '{{.Names}} {{.Label "lhre.job"}}'],
                           check=False, env=env, text=True, stdout=subprocess.PIPE)
    outside = [line.split(" ")[0] for line in asked.stdout.splitlines()
               if line and line.partition(" ")[2] != env["LHRE_JOB_ID"]]
    if outside:
        print(f"lhre: {outside[0]} of the project {project} runs already, outside this job. This command would put it into\n"
              "the job, and it would end with the job. To deploy a service, do not use lhre. For a copy of your own, add\n"
              "-p OTHER_NAME. For a run beside the service, use `docker compose run --no-deps`.", file=sys.stderr, flush=True)
        sys.exit(1)


def note_time(env):
    """Docker goes on to make a container after its caller is gone. So agentd must know when it began."""
    with open(f"{env['LHRE_RUN']}/docker", "w", encoding="ascii"):
        pass


def say_build():
    print("lhre: Docker builds images outside the job. That work does not count for the job.",
          file=sys.stderr, flush=True)


def change(docker, args, env):
    """The arguments and the variables for the real docker."""
    group, label = env["LHRE_SLICE"], f"lhre.job={env['LHRE_JOB_ID']}"
    _, at = options(args, 1, DOCKER)
    if args[at:at + 2] in BUILDS or args[at:at + 1] in BUILDS:
        say_build()
    if args[at:at + 1] == ["compose"]:
        return compose(docker, args, at + 1, env, group, label)
    if args[at:at + 1] == ["container"]:
        at += 1
    if args[at:at + 1] in (["run"], ["create"]):
        note_time(env)
        return [*args[:at + 1], "--cgroup-parent", group, "--label", label, *args[at + 1:]], env
    return args, env


def main(args, env):
    own = os.path.dirname(os.path.realpath(__file__))
    found = [f"{p}/docker" for p in env.get("PATH", "").split(":")
             if os.path.realpath(p) != own and os.access(f"{p}/docker", os.X_OK)]
    if not found:
        print("docker: command not found", file=sys.stderr)
        return 127
    if "LHRE_SLICE" in env:
        args, env = change(found[0], args, env)
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # Python ignores it, and docker would inherit that.
    os.execve(found[0], args, env)


if __name__ == "__main__":
    sys.exit(main(["docker", *sys.argv[1:]], dict(os.environ)))

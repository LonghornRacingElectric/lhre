#!/bin/sh
# Installs or removes the machines tool on this computer, as root. deploy.py copies it here and calls it.
#   install.sh machine COMMIT    the collector, the queue and the lhre command
#   install.sh server COMMIT     the site, its database and the Slack bot
#   install.sh remove-machine | remove-server
#   install.sh token             for `deploy.py --join`: make the token of a new machine, and print only its SHA-256
#   install.sh leave             for `lhre leave`: tell the server, and remove all of it
# It changes only /opt/lhre, the units with lhre- in their name, and /usr/local/bin/lhre with its short name lhr. Only `leave`
# deletes /etc/lhre and the records in /var/lib/lhre. Nothing touches the database, or a job that runs.
set -eu
umask 077

role=$1
source=$(cd "$(dirname "$0")/.." && pwd)
units=/etc/systemd/system

setting() { # FILE EXPRESSION: one value of a config file
    python3 -I -c 'import sys, tomllib; c = tomllib.load(open(sys.argv[1], "rb")); print(eval(sys.argv[2]))' "$1" "$2"
}

account() { # NAME: a user that can do nothing else
    id "$1" > /dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin "$1"
}

copy_code() { # COMMIT
    install -d -m 755 /opt/lhre
    rm -rf "/opt/lhre/$1.new"
    cp -R "$source" "/opt/lhre/$1.new"
    echo "$1" > "/opt/lhre/$1.new/VERSION"
    find "/opt/lhre/$1.new" -name '*_test.py' -delete
    chown -R root:root "/opt/lhre/$1.new"
    python3 -I -m compileall -q "/opt/lhre/$1.new/lhre_machines"
    chmod -R u=rwX,go=rX "/opt/lhre/$1.new"
    rm -rf "/opt/lhre/$1"
    mv "/opt/lhre/$1.new" "/opt/lhre/$1"
    ln -sfn "$1" /opt/lhre/current.new
    mv -T /opt/lhre/current.new /opt/lhre/current
    # The last three versions stay, for a quick way back.
    find /opt/lhre -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' | sort -rn | tail -n +4 | cut -d' ' -f2- | xargs -r rm -rf
}

off() { # UNIT...: also after an install that stopped in the middle
    for unit in "$@"; do
        systemctl disable --now "$unit" 2> /dev/null || true
    done
}

remove_machine() {
    off lhre-machines.target lhre-agentd.service lhre-push.service
    rm -rf "$units"/lhre-machines.target "$units"/lhre-agentd.service "$units"/lhre-push.service \
        "$units"/lhre-push.service.d "$units"/run-lhre-start.mount \
        "$units"/run-lhre-start.mount.d /usr/local/bin/lhre /usr/local/bin/lhr
    for conf in "$units"/*.service.d/lhre-machines.conf; do
        rm -f "$conf"
        rmdir "$(dirname "$conf")" 2> /dev/null || true  # Somebody else can have a file there.
    done
    # The mount itself stays until the next start of the machine, because a job that runs has its folder there.
    systemctl daemon-reload
}

need() { # FILE
    [ -f "$1" ] || { echo "$1 is missing. apps/machines/deploy/README.md says how to write it." >&2; exit 1; }
}

case $role in
token)
    python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 12))' || { echo "This computer needs Python 3.12 or newer." >&2; exit 1; }
    install -d -m 755 /etc/lhre
    if [ ! -s /etc/lhre/token ]; then
        # From the program into the file, so that it is in no list of processes, in no log and in no environment.
        python3 -I -c 'import secrets; print(secrets.token_urlsafe(32))' > /etc/lhre/token.new
        mv /etc/lhre/token.new /etc/lhre/token
    fi
    python3 -I -c 'import hashlib, sys; t = open("/etc/lhre/token").read().strip()
sys.exit("/etc/lhre/token has no token") if len(t) < 32 else print("sha256", hashlib.sha256(t.encode()).hexdigest())'
    [ ! -f /etc/lhre/machine.toml ] || echo "name $(setting /etc/lhre/machine.toml 'c["name"]')"
    ;;
machine)
    # `deploy.py --join` sends these for a computer without a config. It can still have its records, and count further.
    if [ -d "$source/join" ]; then
        install -d -m 755 /etc/lhre /var/lib/lhre
        [ -f /var/lib/lhre/last-number ] || install -m 644 "$source/join/last-number" /var/lib/lhre/last-number
        install -m 644 "$source/join/machine.toml" /etc/lhre/machine.toml
        rm -rf "$source/join"
    fi
    need /etc/lhre/machine.toml
    need /etc/lhre/token
    # lhre-push may talk to this address only, and systemd ignores a name there without an error.
    server=$(setting /etc/lhre/machine.toml '__import__("ipaddress").ip_address(__import__("urllib.parse").parse.urlsplit(c["server"]).hostname)') ||
        { echo "server in /etc/lhre/machine.toml must be an IP address, for example http://100.64.0.1:8092" >&2; exit 1; }
    chmod 644 /etc/lhre/machine.toml
    account lhre-push
    chown root:lhre-push /etc/lhre/token
    chmod 640 /etc/lhre/token
    install -d -m 755 /var/lib/lhre
    # Only these two belong to lhre-push. CONTRACT.md says why.
    install -d -o lhre-push -g lhre-push -m 700 /var/lib/lhre/outbox /var/lib/lhre/inbox
    copy_code "$2"
    install -d -m 755 "$units/lhre-push.service.d"
    printf '[Service]\nIPAddressAllow=%s\n' "$server" > "$units/lhre-push.service.d/server.conf"
    chmod 644 "$units/lhre-push.service.d/server.conf"
    install -m 644 "$source"/deploy/units/lhre-machines.target "$source"/deploy/units/lhre-agentd.service \
        "$source"/deploy/units/lhre-push.service "$source"/deploy/units/run-lhre-start.mount "$units/"
    # The car comes before the jobs. `-`: a fault here never holds the car. `+`: as root.
    rm -f "$units"/*.service.d/lhre-machines.conf
    car=$(setting /etc/lhre/machine.toml 'c.get("stop_when_unit", "")')
    if [ -n "$car" ]; then
        install -d -m 755 "$units/$car.d"
        printf '[Service]\nExecStartPre=-+/bin/sh /opt/lhre/current/deploy/clear.sh\n' > "$units/$car.d/lhre-machines.conf"
        chmod 644 "$units/$car.d/lhre-machines.conf"
    fi
    # One user must not fill the memory that all jobs share. The kernel of the Orin has no quota for that.
    quota="$units/run-lhre-start.mount.d"
    if grep -qs '^CONFIG_TMPFS_QUOTA=y' "/boot/config-$(uname -r)"; then
        install -d -m 755 "$quota"
        printf '[Mount]\nOptions=size=1G,mode=0755,nr_inodes=200k,nosuid,nodev,noexec,usrquota,usrquota_block_hardlimit=500M,usrquota_inode_hardlimit=20k\n' > "$quota/quota.conf"
        chmod 644 "$quota/quota.conf"
    fi
    # A job gets the environment of its caller. So this sets no variable, and -I keeps the caller's
    # PYTHONPATH and a json.py in the current folder out of lhre.
    cat > /usr/local/bin/lhre << 'END'
#!/bin/sh
exec /usr/bin/python3 -I -B -c 'import sys; sys.path.insert(0, "/opt/lhre/current"); from lhre_machines.cli import main; sys.exit(main())' "$@"
END
    chmod 755 /usr/local/bin/lhre
    ln -sfn lhre /usr/local/bin/lhr  # the name of the first days, for scripts and agents that know it
    systemctl daemon-reload
    systemctl enable --quiet lhre-machines.target lhre-agentd.service lhre-push.service
    systemctl restart lhre-agentd.service lhre-push.service
    systemctl start lhre-machines.target
    sleep 3
    systemctl is-active lhre-agentd.service lhre-push.service
    # Who can start a CI job can start jobs here, if the config does not name the user of the runner.
    journalctl -u lhre-agentd.service --since -30s -o cat 2> /dev/null | grep DANGER | tail -n 1 >&2 || true
    tries=0
    until [ -f /var/lib/lhre/inbox/status.json ]; do
        tries=$((tries + 1))
        [ "$tries" -le 60 ] || { echo "It runs, but the server does not answer. See: journalctl -u lhre-push -n 50" >&2; exit 1; }
        sleep 1
    done
    echo "The server takes the records of this machine."
    ;;
server)
    need /etc/lhre/server.toml
    account lhre-server
    chown root:lhre-server /etc/lhre/server.toml
    chmod 640 /etc/lhre/server.toml
    folder=$(dirname "$(setting /etc/lhre/server.toml 'c["database"]')")
    install -d -o lhre-server -g lhre-server -m 700 "$folder"
    copy_code "$2"
    install -d -m 755 "$units/lhre-machines-server.service.d"
    printf '[Service]\nReadWritePaths=%s\n' "$folder" > "$units/lhre-machines-server.service.d/database.conf"
    chmod 644 "$units/lhre-machines-server.service.d/database.conf"
    install -m 644 "$source"/deploy/units/lhre-machines-server.service "$source"/deploy/units/lhre-machines-bot.service "$units/"
    systemctl daemon-reload
    systemctl enable --quiet lhre-machines-server.service
    systemctl restart lhre-machines-server.service
    # Without a Slack token, the site runs without the bot.
    if [ -f /etc/lhre/slack-token ] && [ -f /etc/lhre/bot.toml ]; then
        account lhre-bot
        chown root:root /etc/lhre/slack-token
        chmod 600 /etc/lhre/slack-token
        chown root:lhre-bot /etc/lhre/bot.toml
        chmod 640 /etc/lhre/bot.toml
        systemctl enable --quiet lhre-machines-bot.service
        systemctl restart lhre-machines-bot.service
        sleep 3
        systemctl is-active lhre-machines-bot.service
    else
        echo "The bot is not installed, because /etc/lhre/slack-token or /etc/lhre/bot.toml is missing."
    fi
    sleep 3
    systemctl is-active lhre-machines-server.service
    ;;
remove-machine)
    remove_machine
    [ -f "$units/lhre-machines-server.service" ] || rm -rf /opt/lhre
    echo "Removed. /etc/lhre and the records in /var/lib/lhre are still there. Jobs that run go on."
    ;;
leave)
    if [ -f /etc/lhre/server.toml ]; then
        case $(setting /etc/lhre/server.toml 'c["database"]') in
        /var/lib/lhre/*) echo "The database of the site is in /var/lib/lhre, which this would delete. Move it first." >&2; exit 1 ;;
        esac
    fi
    name=$(setting /etc/lhre/machine.toml 'c["name"]' 2> /dev/null) || name=NAME
    # agentd sends the last record. It refuses while a job runs, or if somebody opened the machine again.
    told=0
    if [ -x /usr/local/bin/lhre ]; then /usr/local/bin/lhre _left || told=$?; else told=255; fi
    [ "$told" = 0 ] || [ "$told" = 255 ] || exit "$told"
    # Without agentd, nobody else looks.
    for group in /sys/fs/cgroup/lhre.slice /sys/fs/cgroup/lhrespare.slice; do
        ! grep -qs '^populated 1' "$group/cgroup.events" || { echo "Jobs still run here." >&2; exit 1; }
    done
    remove_machine
    rm -rf /var/lib/lhre /run/lhre/jobs
    ! id lhre-push > /dev/null 2>&1 || userdel lhre-push
    # The server and the bot have their files in /etc/lhre too.
    rm -f /etc/lhre/token /etc/lhre/machine.toml
    rmdir /etc/lhre 2> /dev/null || true
    [ -f "$units/lhre-machines-server.service" ] || rm -rf /opt/lhre
    [ "$told" = 0 ] || echo "The server does not know it. On the server, type: sudo PYTHONPATH=/opt/lhre/current python3 -P -m lhre_machines.server end $name"
    echo "Removed. What the jobs wrote is still in ~/lhre-jobs."
    ;;
remove-server)
    off lhre-machines-bot.service lhre-machines-server.service
    rm -rf "$units"/lhre-machines-server.service "$units"/lhre-machines-server.service.d "$units"/lhre-machines-bot.service
    [ -f "$units/lhre-agentd.service" ] || rm -rf /opt/lhre
    systemctl daemon-reload
    echo "Removed. /etc/lhre and the database are still there."
    ;;
*)
    echo "unknown: $role" >&2
    exit 2
    ;;
esac

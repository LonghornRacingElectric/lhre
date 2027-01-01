#!/bin/sh
# Installs or removes the machines tool on this computer, as root. deploy.py copies it here and calls it.
#   install.sh machine COMMIT    the collector, the queue and the lhr command
#   install.sh server COMMIT     the site, its database and the Slack bot
#   install.sh remove-machine | remove-server
# It changes only /opt/lhr, the units with lhr- in their name, and /usr/local/bin/lhr. It never
# touches /etc/lhr, the records in /var/lib/lhr, the database, or a job that runs.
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
    install -d -m 755 /opt/lhr
    rm -rf "/opt/lhr/$1.new"
    cp -R "$source" "/opt/lhr/$1.new"
    echo "$1" > "/opt/lhr/$1.new/VERSION"
    find "/opt/lhr/$1.new" -name '*_test.py' -delete
    chown -R root:root "/opt/lhr/$1.new"
    python3 -I -m compileall -q "/opt/lhr/$1.new/lhr_machines"
    chmod -R u=rwX,go=rX "/opt/lhr/$1.new"
    rm -rf "/opt/lhr/$1"
    mv "/opt/lhr/$1.new" "/opt/lhr/$1"
    ln -sfn "$1" /opt/lhr/current.new
    mv -T /opt/lhr/current.new /opt/lhr/current
    # The last three versions stay, for a quick way back.
    find /opt/lhr -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' | sort -rn | tail -n +4 | cut -d' ' -f2- | xargs -r rm -rf
}

off() { # UNIT...: also after an install that stopped in the middle
    for unit in "$@"; do
        systemctl disable --now "$unit" 2> /dev/null || true
    done
}

need() { # FILE
    [ -f "$1" ] || { echo "$1 is missing. apps/machines/deploy/README.md says how to write it." >&2; exit 1; }
}

case $role in
machine)
    need /etc/lhr/machine.toml
    need /etc/lhr/token
    # lhr-push may talk to this address only, and systemd ignores a name there without an error.
    server=$(setting /etc/lhr/machine.toml '__import__("ipaddress").ip_address(__import__("urllib.parse").parse.urlsplit(c["server"]).hostname)') ||
        { echo "server in /etc/lhr/machine.toml must be an IP address, for example http://100.64.0.1:8092" >&2; exit 1; }
    chmod 644 /etc/lhr/machine.toml
    account lhr-push
    chown root:lhr-push /etc/lhr/token
    chmod 640 /etc/lhr/token
    install -d -m 755 /var/lib/lhr
    # Only these two belong to lhr-push. CONTRACT.md says why.
    install -d -o lhr-push -g lhr-push -m 700 /var/lib/lhr/outbox /var/lib/lhr/inbox
    copy_code "$2"
    install -d -m 755 "$units/lhr-push.service.d"
    printf '[Service]\nIPAddressAllow=%s\n' "$server" > "$units/lhr-push.service.d/server.conf"
    chmod 644 "$units/lhr-push.service.d/server.conf"
    install -m 644 "$source"/deploy/units/lhr-machines.target "$source"/deploy/units/lhr-agentd.service \
        "$source"/deploy/units/lhr-push.service "$source"/deploy/units/run-lhr-start.mount "$units/"
    # One user must not fill the memory that all jobs share. The kernel of the Orin has no quota for that.
    quota="$units/run-lhr-start.mount.d"
    if grep -qs '^CONFIG_TMPFS_QUOTA=y' "/boot/config-$(uname -r)"; then
        install -d -m 755 "$quota"
        printf '[Mount]\nOptions=size=1G,mode=0755,nr_inodes=200k,nosuid,nodev,noexec,usrquota,usrquota_block_hardlimit=500M,usrquota_inode_hardlimit=20k\n' > "$quota/quota.conf"
        chmod 644 "$quota/quota.conf"
    fi
    # A job gets the environment of its caller. So this sets no variable, and -I keeps the caller's
    # PYTHONPATH and a json.py in the current folder out of lhr.
    cat > /usr/local/bin/lhr << 'END'
#!/bin/sh
exec /usr/bin/python3 -I -B -c 'import sys; sys.path.insert(0, "/opt/lhr/current"); from lhr_machines.cli import main; sys.exit(main())' "$@"
END
    chmod 755 /usr/local/bin/lhr
    systemctl daemon-reload
    systemctl enable --quiet lhr-machines.target lhr-agentd.service lhr-push.service
    systemctl restart lhr-agentd.service lhr-push.service
    systemctl start lhr-machines.target
    sleep 3
    systemctl is-active lhr-agentd.service lhr-push.service
    ;;
server)
    need /etc/lhr/server.toml
    account lhr-server
    chown root:lhr-server /etc/lhr/server.toml
    chmod 640 /etc/lhr/server.toml
    folder=$(dirname "$(setting /etc/lhr/server.toml 'c["database"]')")
    install -d -o lhr-server -g lhr-server -m 700 "$folder"
    copy_code "$2"
    install -d -m 755 "$units/lhr-machines-server.service.d"
    printf '[Service]\nReadWritePaths=%s\n' "$folder" > "$units/lhr-machines-server.service.d/database.conf"
    chmod 644 "$units/lhr-machines-server.service.d/database.conf"
    install -m 644 "$source"/deploy/units/lhr-machines-server.service "$source"/deploy/units/lhr-machines-bot.service "$units/"
    systemctl daemon-reload
    systemctl enable --quiet lhr-machines-server.service
    systemctl restart lhr-machines-server.service
    # Without a Slack token, the site runs without the bot.
    if [ -f /etc/lhr/slack-token ] && [ -f /etc/lhr/bot.toml ]; then
        account lhr-bot
        chown root:root /etc/lhr/slack-token
        chmod 600 /etc/lhr/slack-token
        chown root:lhr-bot /etc/lhr/bot.toml
        chmod 640 /etc/lhr/bot.toml
        systemctl enable --quiet lhr-machines-bot.service
        systemctl restart lhr-machines-bot.service
        sleep 3
        systemctl is-active lhr-machines-bot.service
    else
        echo "The bot is not installed, because /etc/lhr/slack-token or /etc/lhr/bot.toml is missing."
    fi
    sleep 3
    systemctl is-active lhr-machines-server.service
    ;;
remove-machine)
    off lhr-machines.target lhr-agentd.service lhr-push.service
    rm -rf "$units"/lhr-machines.target "$units"/lhr-agentd.service "$units"/lhr-push.service \
        "$units"/lhr-push.service.d "$units"/run-lhr-start.mount \
        "$units"/run-lhr-start.mount.d /usr/local/bin/lhr
    # The mount itself stays until the next start of the machine, because a job that runs has its folder there.
    [ -f "$units/lhr-machines-server.service" ] || rm -rf /opt/lhr
    systemctl daemon-reload
    echo "Removed. /etc/lhr and the records in /var/lib/lhr are still there. Jobs that run go on."
    ;;
remove-server)
    off lhr-machines-bot.service lhr-machines-server.service
    rm -rf "$units"/lhr-machines-server.service "$units"/lhr-machines-server.service.d "$units"/lhr-machines-bot.service
    [ -f "$units/lhr-agentd.service" ] || rm -rf /opt/lhr
    systemctl daemon-reload
    echo "Removed. /etc/lhr and the database are still there."
    ;;
*)
    echo "unknown: $role" >&2
    exit 2
    ;;
esac

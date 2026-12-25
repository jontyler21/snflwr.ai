#!/bin/sh
# Starts the Study Vault's notes editor (SilverBullet) inside its container.
#
# It never runs without a sign-in: with VAULT_AUTH_USER unset it gets a password that
# nobody knows. The notes pages of the parent dashboard don't use the editor.
#
# Used in place of the image's own start script, which does more than is needed here.
set -eu

case "${SB_USER:-}" in
    ?*:?*) ;;
    *)
        SB_USER="nobody:$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')"
        export SB_USER
        echo "The notes editor is closed. To use it, set VAULT_AUTH_USER=name:password."
        ;;
esac

# As the owner of the folder, so that the API can change and delete what is written here.
# On a new install Docker makes the folder for root, and the API takes it over a moment
# after its own start. Notes that root writes until then could not be saved again from
# the dashboard.
waited=0
while [ "$(stat -c %u /space)" = 0 ] && [ "$waited" -lt 60 ]; do
    sleep 1
    waited=$((waited + 1))
done
uid=$(stat -c %u /space)
gid=$(stat -c %g /space)
if [ "$uid" = 0 ]; then
    exec /silverbullet /space
fi
if ! grep -q '^notes:' /etc/passwd; then
    echo "notes:x:$gid:" >> /etc/group
    echo "notes:x:$uid:$gid::/tmp:/bin/sh" >> /etc/passwd
fi
exec su -s /bin/sh -c 'exec /silverbullet /space' notes

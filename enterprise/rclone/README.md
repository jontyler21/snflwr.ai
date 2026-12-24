# Off-host backup remote

Put `rclone.conf` in this folder. The Compose `celery-worker` mounts it read-only
at `/etc/rclone` and uses it when `OFFHOST_BACKUP_ENABLED=true`.

```bash
rclone config                                      # define the remote
cp ~/.config/rclone/rclone.conf enterprise/rclone/
sudo chown 1000 enterprise/rclone/rclone.conf      # the worker's user
sudo chmod 400 enterprise/rclone/rclone.conf
```

`rclone.conf` holds credentials and is ignored by git. Set `RCLONE_REMOTE` to the
remote and path, for example `b2:snflwr-backups-prod`.

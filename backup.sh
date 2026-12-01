#!/bin/sh
cd /root/grocery || exit 1
D=$(date +%F)
sqlite3 users.db ".backup backup/users-$D.db"
tar czf backup/files-$D.tar.gz .env $(ls -d photos/u* 2>/dev/null)
gzip -f backup/users-$D.db
find backup -type f -mtime +14 -delete

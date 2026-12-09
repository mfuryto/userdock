#!/bin/sh
set -u
rc=0
/usr/bin/python3 -u /lab/scenario.py || rc=$?
echo "USERDOCK_PACKAGE_TEST_EXIT=$rc"
systemctl --no-block poweroff
exit "$rc"

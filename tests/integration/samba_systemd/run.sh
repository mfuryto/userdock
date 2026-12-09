#!/bin/sh
set -u
export PYTHONPATH=/source
rc=0
/usr/local/bin/python -u /lab/scenario.py || rc=$?
echo "USERDOCK_SYSTEMD_TEST_EXIT=$rc"
/usr/bin/systemctl --no-block poweroff
exit "$rc"

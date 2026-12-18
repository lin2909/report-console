#!/data/data/com.termux/files/usr/bin/bash
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
export PATH=$PREFIX/bin:/system/bin:$PATH
export LANG=en_US.UTF-8
export TZ=Asia/Shanghai
cd "$HOME" || exit 1
PYFILE="$1"
shift
proot-distro login ubuntu -- /root/dsh-report/.venv/bin/python "/root/dsh-report/$PYFILE" "$@"

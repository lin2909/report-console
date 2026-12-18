#!/data/data/com.termux/files/usr/bin/sh
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
export PATH=$PREFIX/bin:/system/bin:$PATH
export SVDIR=$PREFIX/var/service
export TZ=Asia/Shanghai
cd "$HOME" || exit 1
service-daemon start >/dev/null 2>&1 &
sleep 2
sh "$HOME/dsh-tick.sh" >/dev/null 2>&1 &
echo "===== $(date '+%Y-%m-%d %H:%M:%S') boot-start =====" >> "$HOME/dsh-scheduler.log"

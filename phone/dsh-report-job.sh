#!/data/data/com.termux/files/usr/bin/bash
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
export PATH=$PREFIX/bin:/system/bin:$PATH
export LANG=en_US.UTF-8
export TZ=Asia/Shanghai
cd "$HOME" || exit 1
JOB="$1"
LOG="$HOME/dsh-report-cron.log"
echo "===== $(date '+%Y-%m-%d %H:%M:%S') start $JOB =====" >> "$LOG"
case "$JOB" in
  archive)
    proot-distro login ubuntu -- /root/dsh-report/.venv/bin/python /root/dsh-report/scripts/market-digest/archive_news.py
    ;;
  digest)
    proot-distro login ubuntu -- /root/dsh-report/.venv/bin/python /root/dsh-report/scripts/market-digest/market_digest.py --use-archive --mail
    ;;
  signal)
    proot-distro login ubuntu -- /root/dsh-report/.venv/bin/python /root/dsh-report/scripts/market-signal/market_signal.py
    ;;
  *)
    echo "unknown job: $JOB"
    exit 2
    ;;
esac
rc=$?
echo "===== $(date '+%Y-%m-%d %H:%M:%S') end $JOB rc=$rc =====" >> "$LOG"
exit $rc

#!/data/data/com.termux/files/usr/bin/bash
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
export PATH=$PREFIX/bin:/system/bin:$PATH
cd "$HOME" || exit 1
echo "--- date ---"; date
echo "--- procs ---"; pgrep -x crond; pgrep -f runsvdir; pgrep -x python
echo "--- crontab ---"; crontab -l 2>&1
echo "--- state ---"; cat "$HOME/dsh-schedule-state.json"
echo "--- pending jobs ---"; timeout 20 termux-job-scheduler -p 2>&1
echo "--- scheduler log ---"; tail -12 "$HOME/dsh-scheduler.log"
echo "--- scheduler err ---"; tail -5 "$HOME/dsh-scheduler.err" 2>/dev/null

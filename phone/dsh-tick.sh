#!/data/data/com.termux/files/usr/bin/bash
export HOME=/data/data/com.termux/files/home
export PREFIX=/data/data/com.termux/files/usr
export PATH=$PREFIX/bin:/system/bin:$PATH
export SVDIR=$PREFIX/var/service
export LANG=en_US.UTF-8
export TZ=Asia/Shanghai
cd "$HOME" || exit 1

# 尽量保持 Termux 服务和 cron 存活；即使 MIUI 杀掉，JobScheduler 的 tick 还会重新拉起
termux-wake-lock >/dev/null 2>&1 || true
if ! pgrep -x crond >/dev/null 2>&1; then
    service-daemon start >/dev/null 2>&1 &
    sleep 1
fi
sv up crond >/dev/null 2>&1 || true

# 给控制台总览提供最新的手机电量/温度（Termux:API）
timeout 12 termux-battery-status > "$HOME/battery.json" 2>/dev/null || true

# 控制台 Web 服务（手机本地 8787 端口）不在时拉起
if ! pgrep -f "/root/dsh-report/console/server.py" >/dev/null 2>&1; then
    nohup proot-distro login ubuntu -- /root/dsh-report/.venv/bin/python /root/dsh-report/console/server.py \
        >> "$HOME/console.log" 2>&1 &
fi

exec python "$HOME/dsh_scheduler.py" >> /dev/null 2>> "$HOME/dsh-scheduler.err"

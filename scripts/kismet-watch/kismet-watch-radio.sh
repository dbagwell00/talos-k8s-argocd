#!/bin/sh
# rtw88_8814au stays stuck on its old channel if it ever joined a network, and
# then hears nothing anywhere else in monitor mode. A driver reload clears it.
set -e
modprobe -r rtw88_8814au
sleep 1
modprobe rtw88_8814au
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
  [ -e /sys/class/net/wlan1 ] && sleep 1 && exit 0
  sleep 1
done
echo "wlan1 did not come back" >&2
exit 1

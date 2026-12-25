#!/bin/sh
# Run as root on the sensor, from a copy of this directory. Needs
# /etc/kismet-watch.json: {"ssids": ["name"], "macs": ["aa:bb:cc:dd:ee:ff"]}
set -eu
[ -s /etc/kismet-watch.json ] || { echo "write /etc/kismet-watch.json first" >&2; exit 1; }
getent passwd kismet >/dev/null || useradd -r -g kismet -d /var/lib/kismet -s /usr/bin/nologin kismet
install -m 0755 kismet-watch-radio.sh /usr/local/sbin/kismet-watch-radio
install -m 0644 kismet-watch.py /usr/local/lib/kismet-watch.py
install -m 0644 kismet-watch-sensor.service kismet-watch.service /etc/systemd/system/
printf '[keyfile]\nunmanaged-devices=driver:rtw88_8814au\n' >/etc/NetworkManager/conf.d/90-kismet-watch.conf
install -d -o kismet -g kismet -m 0700 /var/lib/kismet /var/lib/kismet/.kismet
P=/var/lib/kismet/.kismet/kismet_httpd.conf
if [ ! -s "$P" ]; then
  (umask 077; printf 'httpd_username=watch\nhttpd_password=%s\n' "$(od -An -N24 -tx1 /dev/urandom | tr -d ' \n')" >"$P")
  chown kismet:kismet "$P"
fi
[ ! -e /etc/kismet/kismet_site.conf ] || grep -q 'written by kismet-watch' /etc/kismet/kismet_site.conf ||
  { echo "/etc/kismet/kismet_site.conf exists and is not ours" >&2; exit 1; }
python3 -I - >/etc/kismet/kismet_site.conf <<'P'
import json, re
c = json.load(open("/etc/kismet-watch.json"))
print("# written by kismet-watch setup.sh")
print("source=wlan1:name=watch,channel_hop=true,channels=\"1,6,11,36,40,44,48,149,153,157,161\"")
print("channel_hop_speed=3/sec")
print("httpd_bind_address=127.0.0.1")
print("enable_logging=false")   # no packet or device recordings
print("tracker_device_timeout=3600\ntracker_max_devices=2000\ntrack_device_rrds=false")
macs = ",".join(c["macs"])
for i, s in enumerate(c["ssids"]):
    print(f'apspoof=ours{i}:ssid="^{re.escape(s)}$",validmacs="{macs}"')
P
systemctl daemon-reload
systemctl reload NetworkManager
systemctl enable kismet-watch-sensor.service kismet-watch.service
systemctl restart kismet-watch-sensor.service

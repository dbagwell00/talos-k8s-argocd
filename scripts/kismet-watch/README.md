# kismet-watch

A listen-only Wi-Fi sensor: Kismet on a spare Linux laptop with a USB adapter
(RTL8814AU, in-kernel driver `rtw88_8814au`). It sends alerts and a heartbeat every
5 minutes to Loki as syslog; a scheduled `wifi-watch` job turns them into chat messages.

- It never transmits, and keeps no packet or device recordings (`enable_logging=false`).
- Kismet's web UI is bound to localhost, with a generated password in
  `/var/lib/kismet/.kismet/kismet_httpd.conf`.
- Our network names and access point addresses are in `/etc/kismet-watch.json` on the
  sensor, not in this repo.

## Install / update

Needs `kismet`, `iw` and Python 3. As root on the sensor, from a copy of this directory:

```sh
cat >/etc/kismet-watch.json <<'J'
{"ssids": ["my-network"], "macs": ["aa:bb:cc:dd:ee:ff"]}
J
./setup.sh
```

`macs` must list every radio address (BSSID) of every access point. **After adding or
replacing an access point, or adding a network, update it and rerun `setup.sh`**, or the new
one is reported as an evil twin (`APSPOOF`).

## Limits

- One radio hopping over 11 channels at 3/s: it hears each for about a third of a second
  every 4 seconds, so short bursts can be missed. It cannot hear 6 GHz.
- The driver sticks on its old channel after joining a network, and is then deaf on every
  other channel. The service reloads it on each start and NetworkManager leaves it alone.
- Syslog over UDP is unauthenticated: anyone on the LAN can forge or drop an alert.

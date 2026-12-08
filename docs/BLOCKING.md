# Keeping Imou / Dahua cameras off the internet

How to make sure Imou (and Dahua) IP cameras **never reach the internet**, while still working normally on
the local network (RTSP, ONVIF, NVR/Frigate, local configuration).

This guide is also published as a standalone repository:
[imou-cloud-block](https://github.com/IFR-RFI/imou-cloud-block). How to configure the cameras themselves
(disabling the cloud, local NTP, etc.) is in [`LEARNINGS.md`](LEARNINGS.md).

## Why "cloud off" in the camera is not enough

Observed on Imou IPC-F42, IPC-F42-D, IPC-F42FE, IPC-A43 and IPC-A22E cameras **with the cloud disabled**
(`VSP_PaaS.Enable=false`, `T2UServer.Enable=false`, never linked to the Imou app):

| What | How often | Notes |
|---|---|---|
| DNS lookup of `devaccess.easy4ipcloud.com` | every **30 minutes** | resolves to `47.x.x.x` addresses (Alibaba Cloud). The camera keeps trying even though the cloud is off. |
| Connections to `47.x.x.x`, TCP ports **10080** and **48800** | after each lookup | the cloud/P2P access endpoint |
| Connections to **hard-coded IPs**, without any DNS lookup | while connected | e.g. TCP 15301 and UDP 8802 to cloud hosting providers, TCP 80 to a CDN. **DNS blocking does not stop these.** |
| NTP to `time.windows.com` | every 10 minutes | factory NTP server; stops as soon as NTP points to a local server |
| DHIP discovery multicast `239.255.255.251:37810/udp` | constantly | local only, harmless (but shows up in firewall logs) |

Conclusions:
- The camera's own settings reduce the noise but **are not a guarantee**: the firmware contacts the cloud
  anyway.
- **DNS blocking alone is not enough**: some connections go straight to IP addresses.
- The reliable barrier is the **firewall**. DNS blocking is a useful second layer and a good **sensor**: the DNS
  query log tells you what the cameras are trying to do.

> **Give the cameras a local time source before blocking the internet.** With the internet cut and no
> reachable time server, the cameras end up **rebooting in a loop**. They have no battery-backed clock (they boot
> in the year 2000) and their factory NTP server is `time.windows.com`. The robust solution is a router that
> answers **every** NTP request on the LAN, see [Redirect all NTP to the router](#redirect-all-ntp-to-the-router).
> Pointing the cameras at the router (`imou config set NTP Enable=true Address=ROUTER_IP`) is good too, but the
> redirect also covers a freshly reset camera that still asks `time.windows.com`.

## The three layers

1. **Camera**: turn off everything that talks outside (fewer attempts, less noise).
2. **DNS**: the cameras cannot resolve the vendor's domains.
3. **Firewall**: the cameras may talk to the local network only; everything else is dropped and logged.

### 1. Camera settings

With [`imou-local-control`](https://github.com/IFR-RFI/imou-local-control) (or ConfigTool, or any DVRIP
client):

```bash
imou --host IP cloud off                                    # VSP_PaaS / T2UServer off
imou --host IP config set NTP Enable=true Address=ROUTER_IP # local NTP instead of time.windows.com
imou --host IP health                                       # checks cloud, NTP, time, DST, SD
```

Also check `DDNS` (off) and the DNS servers the camera got over DHCP (`config get Network`): a public
secondary DNS such as `8.8.4.4` lets the camera bypass your filtering DNS when it fails.

**Do not link the camera to the Imou app**: that re-initializes it and turns the cloud back on.

### 2. DNS blocking

Block the vendor domains **only for the cameras**, so other devices (e.g. a phone with the Imou app) are not
affected.

**AdGuard Home** (Filters → Custom filtering rules), one line per domain, with the cameras' IPs:

```
! Imou/Dahua cloud blocked for the cameras only
||easy4ipcloud.com^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
||easy4ip.com^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
||imoulife.com^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
||imoulife.cn^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
||lechange.com^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
||lechange.cn^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
||quickddns.com^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
||dahuaddns.com^$client='192.168.10.21'|'192.168.10.22'|'192.168.10.23'
```

**Do not block `time.windows.com`** (the factory NTP server): if the router redirects all NTP to itself, a
freshly reset camera still gets the time through that name, but only if it can resolve it.

`$client` also accepts a CIDR (`$client=192.168.10.0/28`) if the cameras are in their own range.

Check it with the API (or Filters → "Check filtering" in the web UI). **Pass `qtype=A`**: without it, rules with
`$client` are not evaluated and the result is misleading:

```bash
curl "http://ADGUARD/control/filtering/check_host?name=devaccess.easy4ipcloud.com&client=192.168.10.21&qtype=A"
# → "reason": "FilteredBlackList"
```

**Pi-hole**: put the cameras in their own group and add the same domains as regex/wildcard deny rules
assigned only to that group.

Afterwards, the **query log** filtered by a camera's IP should show these lookups as blocked, about every 30
minutes.

### 3. Firewall (the barrier that actually matters)

Rule: **the cameras may reach private addresses (RFC 1918); everything else is blocked and logged.** Local
NTP, RTSP to your NVR, ONVIF, DNS to your local server and configuration from your PC keep working.

#### OPNsense

1. **Firewall → Aliases**
   - `CAMS_MAC`, type **MAC address**: the cameras' MACs. A **partial MAC (the 3-byte OUI)** works as a
     wildcard and catches every device from that manufacturer, including future ones. Find the OUIs in the
     ARP table (`Interfaces → Diagnostics → ARP Table`) and check that no other device shares them.
     OPNsense turns MACs into IPs using the firewall's ARP table.
   - `CAMS`, type **Network(s)**: the cameras' IPs (or ranges) **plus the `CAMS_MAC` alias** nested
     inside. Having both covers a camera that is not in the ARP table yet and one that changed IP.
   - `RFC1918`, type Network(s): `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`.
2. **Firewall → Rules → LAN**, **above** the "Default allow LAN to any" rule (first match wins):
   1. **Pass** · IPv4 · source `CAMS` · destination `RFC1918` · no log.
   2. **Block** · IPv4 · source `CAMS` · destination any · **log** · description "Cameras: no internet".
3. If the cameras support IPv6, add the same pair for IPv6 (or confirm IPv6 is disabled on them: Dahua
   `IPv6.Enable=false`).
4. **Kill existing states**: connections opened before the rule keep working until they expire. Use
   Firewall → Diagnostics → States, filtered by each camera IP.
5. Optional: a **pass rule without log** for `239.255.255.251:37810/udp` above the block rule, so the
   discovery multicast does not flood the log.

#### Redirect all NTP to the router

A port forward makes the router answer **every** NTP request from the LAN, whatever server it was addressed to.
Cameras on factory settings (`time.windows.com`) get the time without any change, and the request never reaches
the block rule (NAT happens before filtering).

1. **Services → Network Time → General**: the built-in ntpd, serving the LAN (leave "Client mode" off and do not
   add `noserve` to the restrictions).
2. **Firewall → NAT → Port Forward**, add:

   | Field | Value |
   |---|---|
   | Interface | LAN |
   | TCP/IP version / Protocol | IPv4 / UDP |
   | Source | any |
   | Destination | any (not inverted) |
   | Destination port range | NTP (123) – NTP (123) |
   | Redirect target IP | the router's LAN address |
   | Redirect target port | NTP (123) |
   | Filter rule association | add associated filter rule |
   | Description | e.g. "Redirect all NTP to the router" |

3. Test it from any PC: an NTP query to an address with no NTP server at all is answered by the router
   (e.g. `sntp 203.0.113.5` or `ntpdate -q 203.0.113.5`). It should answer with a low stratum (2–4) and a real
   upstream server as reference. A `RATE` (kiss-of-death) answer just means you queried too fast.

Notes:
- **The router must be synchronized itself**, or the whole LAN gets a wrong time without noticing. Check
  Services → Network Time → Status: there must be a peer marked as active (`*`) with a non-zero reach. The pool
  entries (`.POOL.`) always show "Unreach/Pending"; they are just placeholders.
- A router that is **not** synchronized still answers: ntpd falls back to **orphan mode** and serves its own
  clock, by default with **stratum 12** and reference `127.0.0.1`. Clients accept it, so a client-side test with
  stratum 12 means "the router is not synced". Set **orphan mode** explicitly (e.g. 10) so it keeps serving a
  consistent time when the internet goes down.
- ntpd needs the **router's own DNS** (System → Settings → General) to resolve `*.opnsense.pool.ntp.org`. If
  that DNS does not answer, ntpd sends no request at all (a packet capture on WAN, port 123, stays empty). If the
  router uses a local DNS server (AdGuard Home, Pi-hole), add a second, independent DNS server for the router
  itself, so a DNS outage does not also stop the time.
- The rule above is **IPv4 only**; NTP over IPv6 is not redirected (add an IPv6 equivalent if your LAN uses it).
- Because of this rule, do **not** block `time.windows.com` in DNS for the cameras: they must be able to resolve
  it to send the request that the router then answers.
- nftables equivalent (not tested): `table ip ntpredir { chain prerouting { type nat hook prerouting priority
  dstnat; iifname "lan0" udp dport 123 redirect to :123 } }`

#### Linux router with nftables

Same idea, by source IP (example not tested on a real router; adapt it to your ruleset):

```
define CAMS = { 192.168.10.21, 192.168.10.22, 192.168.10.23 }
table inet cams {
  chain forward {
    type filter hook forward priority -10; policy accept;
    ip saddr $CAMS ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16 } accept
    ip saddr $CAMS log prefix "cam-egress " drop
  }
}
```

A cheaper alternative on any router: **give the cameras no default gateway**, or put them on their own VLAN
with no internet access. Both work, but you lose the log of what they try to do.

## Checking that it works

1. **NTP**: no camera should appear blocked on port 123 (the redirect answers it), and the cameras show the
   right time (`imou health`).
2. **Firewall log** (OPNsense: Firewall → Log Files → Live View, filter `src` contains the camera IP):
   blocked lines towards public IPs are expected: `47.x.x.x:10080/48800`, TCP 15301, UDP 8802, TCP 80…
   Any **pass** line towards a public IP means a leak.
3. **States**: Firewall → Diagnostics → States, filter by camera IP. There should be no state with a public
   destination.
4. **DNS query log**: cloud lookups appear as blocked about every 30 minutes; `time.windows.com` should be
   gone once NTP is local.

## Pitfalls

- **A camera with cable and WiFi connected at the same time has two IPs and two MACs**, and it sends traffic to
  the internet through either of them. Block **both** interfaces (the OUI alias does this), or unplug the one
  you do not use.
- **ARP flux**: such a camera may answer ARP for its WiFi IP with its *wired* MAC. Filtering by a single IP or a
  single MAC can miss traffic.
- **Factory IP `192.168.1.108`**: Dahua cameras put it on the interface that has no DHCP lease (e.g. an
  unplugged cable). It never appears on the network unless a camera was reset.
- MAC aliases depend on the ARP table: a camera the firewall has not seen yet is not resolved. Keep the IPs in
  the alias as well.
- An OUI wildcard also catches any future device from the same vendor (NVR, doorbell…). Usually that is what
  you want.
- Hard-coded IPs change over time; do not try to block by destination, block by **source** (the cameras).

## What stops working

Everything that depends on the vendor's cloud: the Imou Life / DMSS app outside home, push notifications, cloud
storage, remote firmware updates and the cloud's time. Everything local keeps working: RTSP, ONVIF, recording to
the microSD, NVR/Frigate, configuration over DVRIP.

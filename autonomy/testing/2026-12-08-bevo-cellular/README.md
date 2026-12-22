---
campaign:
  question: >-
    What can Orion's BEVO cellular link carry for autonomy while the car
    drives, and what e-stop heartbeat timeout does it allow?
  status: >-
    UDP at 2 to 8 Mbit/s lost 0 of 87,500 packets. The Tailscale relay path
    caps TCP at 22.8 Mbit/s (raw cellular 63 up, 150 down). A TCP flood raised
    the ping RTT p50 from 46 to 195 ms. No reply gap was longer than 260 ms
    while BEVO answered, so a 0.5 to 1 s timeout would not have tripped
    falsely (limited data)
  data: Upload pending
---
# BEVO cellular link on Orion, 2026-12-08

## Question

What can the cellular link of Orion's BEVO carry for autonomy, and how does
it behave while the car drives? The questions are:

1. Can it carry camera video and LiDAR data to the pits?
2. What heartbeat timeout does the remote emergency stop (e-stop) need?
3. Is BEVO's CPU or its CAN interface a limit?

The [on-car architecture](../../docs/plans/on-car-architecture.md) says that
the e-stop timeout must use link gaps measured at the test site. This is the
first of those measurements.

## Answer

- **Video-rate streams fit.** Six UDP streams at 2, 4 and 8 Mbit/s from
  BEVO to hil lost 0 of 87,500 packets. Four of them ran while the car drove
  (Run 1, Run 2 and the flood lap). Jitter was 0.9 to 2.6 ms, and the
  longest gap between packets was 82 to 146 ms. The ping round trip time
  (RTT) during the 2 Mbit/s bursts was the same as without them: p99 77 ms
  against 80 ms. At 8 Mbit/s on the flood lap, the ping RTT p99 rose to
  190 ms.
- **The Tailscale path caps the link at 22.8 Mbit/s.** Parked, raw cellular
  gave 63 Mbit/s up and 150 Mbit/s down. Through Tailscale, TCP held a
  steady 22.8 Mbit/s in both directions. BEVO's carrier uses a symmetric
  network address translation (NAT), so Tailscale found no direct path. It
  sent all traffic through its relay server (DERP) in Dallas. Identical,
  flat numbers in both directions suggest a rate cap on that relay path. The
  full Mid-360 cloud (about 42 Mbit/s at 200,000 points/s) does not fit. A
  cloud thinned to the tested rates fits.
- **Bulk traffic delays the heartbeat.** A TCP flood on the moving car
  reached 22.8 Mbit/s for 2.5 s, then fell to about 4 Mbit/s. The ping RTT
  went from a p50 of 46 ms to 195 ms (p99 297 ms, max 335 ms), and 1 of 512
  probes was lost. This is bufferbloat: a full queue in the path adds delay
  to every packet. Bulk traffic needs a rate cap below the uplink rate.
- **A timeout of 0.5 to 1 s would not have tripped falsely.** While BEVO
  answered, hil saw 46,606 gaps between ping replies (about 39 min). The
  longest was 260 ms, and none was longer than 0.5 s. The data is one site,
  one carrier and 8 min of marked driving. Treat the number as a first
  estimate.
- **The e-stop needs a startup rule and a freshness check.** BEVO left the
  tailnet twice during the ping log, for at least 231 s and for 258 s. Each
  time it returned, the path held probes for up to 6.5 s and then delivered
  them together. It also lost 45 to 48 probes in the first 5 s. The e-stop
  must keep the car stopped until fresh heartbeats arrive steadily. It must
  judge freshness by the sender's sequence number or time, not by arrival.
- **BEVO's CPU is not the cap.** During the flood, tailscaled used 13 to
  19% of one core. The two SPI CAN receive threads together use about 56%
  of one core, averaged since boot.
- **CAN is healthy but busy.** Both buses run at 1 Mbit/s, error-active,
  with 0 bus errors. can0 carries about 4,170 frames/s (93 IDs, about 47%
  estimated load). can1 carries about 1,340 frames/s (4 IDs, about 17%).
  BEVO dropped 200 of 7.0 million can0 frames and 39 of 2.3 million can1
  frames, maybe all in the first minutes after boot.
- **Two findings on the car side.** BEVO's car LAN address, 192.168.1.50, is
  the host address that the team's Mid-360 sends to. That conflicts with the
  on-car LiDAR plan. Also, BEVO's clock starts behind after each boot,
  because its real-time clock (RTC) does not keep time while BEVO is off.

## Setup

| Item | Value |
| --- | --- |
| Car | Orion. The parked test was at COTA Lot E |
| BEVO | `raspberrypi` on the team tailnet (tag `bevo`): Raspberry Pi CM5, Quectel RM520N-GL modem, T-Mobile |
| Far end | hil, a team machine on a home internet connection in Austin |
| Path | BEVO, cellular, the Tailscale DERP relay in Dallas, then hil. No direct path |
| Tools | `netprobe.py` (standard library only, copied to BEVO's `/tmp` for each test, nothing installed), `ping` on hil, read-only checks over SSH |

The link and modem state, from the data:

<!-- begin report: link -->

| Item | Value |
| --- | --- |
| Modem (15:49:14) | Quectel RM520N-GL, firmware RM520NGLAAR03A03M4G |
| Network | T-Mobile, NR5G-SA (TDD), band n41, ARFCN 521310, 1 carrier(s), RRC state NOCONN |
| Signal | RSRP -79 dBm, RSRQ -11 dB, SINR 15 dB |
| RSRP per receive port | -79 dBm, -101 dBm, -91 dBm, -84 dBm (weakest 22 dB below strongest) |
| Modem temperature | 49 °C (hottest sensor) |
| Tailnet path (15:00:04) | DERP(dfw), no direct connection, tailscale ping 47 to 56 ms |
| NAT | MappingVariesByDestIP true (true = symmetric NAT), nearest DERP Dallas |
| BEVO uptime at test start | 15:00:06 up 2 min |

<!-- end report: link -->

RSRP is the reference signal received power, RSRQ its quality and SINR the
signal to interference and noise ratio. ARFCN is the channel number. The
modem snapshot is from 15:49, with the car parked and the modem idle (RRC
state NOCONN). The modem used one carrier, with no carrier aggregation. The
second receive port reads 22 dB below the first. That may be the known
broken SMA connector. We did not check the antenna.

## Method

Four kinds of test ran from hil. Each test copies its script to BEVO's
`/tmp`, runs it over SSH and deletes it after.

1. **Parked test set** (`run_bevo_tests.sh`), 15:00 to about 15:04. It runs
   Tailscale ping and netcheck, a 20 Hz UDP echo RTT test for 90 s, a
   Cloudflare speed test outside Tailscale, TCP up and down for 15 s, and
   UDP at 1, 2, 4, 8 and 16 Mbit/s for 10 s each.
2. **Ping log** (`pinglog-start.sh`), 15:15 to 16:02. A 20 Hz ICMP ping from
   hil to BEVO, with epoch timestamps. It runs on hil, so it continues when
   BEVO loses power. Each 50 ms probe represents one heartbeat.
3. **Video-rate bursts** (`run_drive_video.sh`). UDP at 2 Mbit/s for 60 s,
   four times. B2 and B4 fall inside the marked runs. B1 and B3 fall outside
   them, and the data does not show if the car moved then.
4. **Flood lap** (`run_flood_lap.sh`), from 16:00:35. A 15 s TCP flood from
   BEVO to hil with tailscaled CPU sampled each second, then UDP at 4 and
   8 Mbit/s for 30 s each.

The read-only checks are:

- A listen-only CAN ID survey (`can_ids.py`).
- The CAN bitrate, state and counters (`bevo_can_net.sh`).
- The top processes on BEVO (`bevo_extra.sh`).
- Modem AT queries (`modem_snapshot.py`).

None of them sends a CAN frame or changes the modem.

The team at the car called the start and end of each run, and each time went
into `markers.txt` on hil. The flood
script writes its own markers. `mark.sh` does the same for later runs.
`report.py` reads all of it and makes every table and figure below.

A gap is the time between two consecutive ping replies at hil. A gap across
an outage counts as the outage, not as a link gap. A lost probe is a
sequence number with no reply at all. `ping -O` also prints "no answer yet"
for each reply later than 50 ms. 10,350 of those replies arrived later, so
that line alone does not mean a loss. p50 and p99 are the 50th and 99th
percentiles.

## Results

### Timeline

<!-- begin report: timeline -->

| Time (CST) | Event |
| --- | --- |
| 15:00:04 | Parked test set (20261208-150004) |
| 15:15:06 | hil starts the 20 Hz ping log |
| 15:15:06 | No reply from BEVO yet, for 231 s |
| 15:18:57 | BEVO answers |
| 15:19:18 | B1: 2 Mbit/s UDP for 60 s |
| 15:21:54 | Run 1 start |
| 15:24:22 | B2: 2 Mbit/s UDP for 60 s |
| 15:26:23 | Run 1 end |
| 15:29:25 | B3: 2 Mbit/s UDP for 60 s |
| 15:35:03 | Run 2 start |
| 15:35:55 | B4: 2 Mbit/s UDP for 60 s |
| 15:38:32 | Run 2 end |
| 15:51:47 | BEVO stops answering ping, for 258 s |
| 15:56:04 | BEVO answers |
| 16:00:35 | Flood lap TCP start |
| 16:01:01 | Flood lap TCP end |
| 16:01:01 | Flood lap UDP 4 and 8 Mbit/s start |
| 16:02:10 | Flood lap UDP 4 and 8 Mbit/s end |
| 16:02:21 | Ping log ends |

<!-- end report: timeline -->

![Ping RTT from hil to BEVO over the session, log scale, with runs, bursts and the flood lap shaded](figures/ping_timeline.png)

The RTT stays near 46 ms through both runs and all four bursts. The two
vertical columns at 15:19 and 15:56 are the probes that the path held while
BEVO rejoined the tailnet. The rise at 16:00 is the TCP flood.

### Parked

<!-- begin report: parked -->

| Start (CST) | Test | Result |
| --- | --- | --- |
| 15:00:04 | UDP echo RTT, BEVO to hil, 20 Hz for 90 s | p50 47.5 / p90 56.2 / p99 65.0 / max 181.7 ms, loss 0%, longest reply gap 179.9 ms |
| 15:00:04 | Cloudflare speed test, raw cellular (no Tailscale), one HTTPS stream | down 150 Mbit/s, up 63 Mbit/s |
| 15:00:04 | TCP through Tailscale, BEVO to hil, 15 s | steady median 22.8 Mbit/s, mean 21.9 |
| 15:00:04 | TCP through Tailscale, hil to BEVO, 15 s | steady median 22.8 Mbit/s, mean 21.5 |
| 15:00:04 | UDP through Tailscale, BEVO to hil, 1 Mbit/s for 10 s | loss 0%, jitter 9.4 ms, longest gap 99 ms |
| 15:00:04 | UDP through Tailscale, BEVO to hil, 2 Mbit/s for 10 s | loss 0%, jitter 0.8 ms, longest gap 29 ms |
| 15:00:04 | UDP through Tailscale, BEVO to hil, 4 Mbit/s for 10 s | loss 0%, jitter 2.4 ms, longest gap 45 ms |
| 15:00:04 | UDP through Tailscale, BEVO to hil, 8 Mbit/s for 10 s | loss 0%, jitter 1.7 ms, longest gap 117 ms |
| 15:00:04 | UDP through Tailscale, BEVO to hil, 16 Mbit/s for 10 s | loss 0%, jitter 0.8 ms, longest gap 41 ms |

<!-- end report: parked -->

The UDP echo RTT test ran on BEVO, so it is a different tool from the ping
log. Most 0.5 s TCP bins sat within 0.2 Mbit/s of 22.8 Mbit/s. The 1 Mbit/s
stream shows 9.4 ms of jitter, and the data does not show why. An earlier
check by hand, which is not in the data, saw hil send about 40 Mbit/s over a
direct path. So hil's own connection is not the 22.8 Mbit/s cap.

### UDP streams

<!-- begin report: streams -->

| Stream | Start (CST) | During | Rate (Mbit/s) | Length (s) | Packets | Loss (%) | Jitter (ms) | Longest gap (ms) | Ping RTT p50 / p99 (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| B1 | 15:19:18 | outside the marked runs | 2 | 60 | 12,500 | 0 | 2.6 | 111 | 45 / 76 |
| B2 | 15:24:22 | Run 1 | 2 | 60 | 12,500 | 0 | 2.4 | 146 | 46 / 88 |
| B3 | 15:29:25 | outside the marked runs | 2 | 60 | 12,500 | 0 | 0.9 | 97 | 46 / 76 |
| B4 | 15:35:55 | Run 2 | 2 | 60 | 12,500 | 0 | 2.1 | 102 | 47 / 69 |
| Flood lap | 16:01:07 | outside the marked runs | 4 | 30 | 12,500 | 0 | 2.4 | 120 | 48 / 78 |
| Flood lap | 16:01:38 | outside the marked runs | 8 | 30 | 25,000 | 0 | 2.2 | 82 | 49 / 190 |

<!-- end report: streams -->

hil's log gives the burst start times. They are about 2 s early,
because each burst first copies `netprobe.py` to BEVO. The flood lap's
stream times are estimates from its end marker.

### Ping by window

<!-- begin report: ping -->

| Window | Start (CST) | Length (s) | Probes | Lost | Loss (%) | RTT p50 (ms) | p90 | p99 | max | Longest reply gap (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Rejoin 1 | 15:18:57 | 15 | 304 | 45 | 14.80 | 48 | 3,546 | 6,018 | 6,273 | 119 |
| B1 | 15:19:18 | 60 | 1,196 | 0 | 0.00 | 45 | 54 | 76 | 166 | 172 |
| Run 1 | 15:21:54 | 269 | 5,351 | 0 | 0.00 | 46 | 54 | 74 | 195 | 260 |
| B2 | 15:24:22 | 60 | 1,195 | 0 | 0.00 | 46 | 54 | 88 | 176 | 185 |
| B3 | 15:29:25 | 60 | 1,197 | 0 | 0.00 | 46 | 52 | 76 | 125 | 125 |
| Run 2 | 15:35:03 | 209 | 4,163 | 0 | 0.00 | 46 | 54 | 70 | 151 | 151 |
| B4 | 15:35:55 | 60 | 1,195 | 0 | 0.00 | 47 | 54 | 69 | 151 | 151 |
| Rejoin 2 | 15:56:04 | 16 | 307 | 48 | 15.64 | 47 | 3,097 | 6,023 | 6,476 | 129 |
| Flood lap TCP | 16:00:35 | 26 | 512 | 1 | 0.20 | 195 | 249 | 297 | 335 | 110 |
| Flood lap UDP 4 and 8 Mbit/s | 16:01:01 | 69 | 1,372 | 0 | 0.00 | 48 | 58 | 133 | 263 | 170 |
| All 2 Mbit/s bursts | several | 239 | 4,783 | 0 | 0.00 | 46 | 54 | 77 | 176 | 185 |
| No test traffic (no stream, flood or rejoin) | several | 1971 | 39,425 | 1 | 0.00 | 46 | 55 | 80 | 195 | 260 |
| All time BEVO answered, rejoins left out | several | 2305 | 46,092 | 2 | 0.00 | 46 | 55 | 128 | 335 | 260 |

<!-- end report: ping -->

### Outages and rejoins

<!-- begin report: outages -->

| No reply from (CST) | First answered probe sent (CST) | Length (s) | Probes lost | First reply arrives after (s) | Oldest reply, RTT (ms) | Lost in the next 60 s | Last loss after (s) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 15:15:06 | 15:18:57 | 231 | 4,520 | 6.3 | 6,273 | 45 (3.8%) | 4.6 |
| 15:51:47 | 15:56:04 | 258 | 5,051 | 6.5 | 6,476 | 48 (4.0%) | 4.4 |

<!-- end report: outages -->

The first outage starts at 15:15:06 because the ping log starts then. BEVO
was off from about 15:08 until its kernel started at 15:18:12. The first
answered probe left hil 45 s after that, and its reply arrived 6.3 s later.
A rejoin row in the ping table covers the time from the first answered probe
to 10 s after the last loss or late reply. A late reply is older than 1 s.

### Heartbeat timeouts

The table counts the gaps that were longer than each candidate timeout.

<!-- begin report: timeouts -->

| Window | Reply gaps | > 0.25 s | > 0.5 s | > 0.75 s | > 1 s | > 2 s |
| --- | --- | --- | --- | --- | --- | --- |
| Run 1 | 5,350 | 1 | 0 | 0 | 0 | 0 |
| Run 2 | 4,163 | 0 | 0 | 0 | 0 | 0 |
| Rejoins (see the outage table) | 516 | 0 | 0 | 0 | 0 | 0 |
| All time BEVO answered | 46,606 | 1 | 0 | 0 | 0 | 0 |
| Gaps across an outage (BEVO off the tailnet) | 1 | 1 | 1 | 1 | 1 | 1 |

<!-- end report: timeouts -->

![Fraction of reply gaps longer than a given time, for each kind of traffic, log scales](figures/reply_gaps.png)

The one gap longer than 250 ms is 260 ms, 87 s into Run 1. The flood adds
delay but not gaps. The replies kept their 20 Hz rate and arrived up to
335 ms late.

### TCP flood

<!-- begin report: flood -->

| Item | Value |
| --- | --- |
| Start (CST) | 16:00:35 |
| Mean over the transfer | 10.4 Mbit/s |
| Highest 0.5 s bin | 22.8 Mbit/s |
| Time at 20 Mbit/s or more | 2.5 s, between 0.5 and 3.0 s |
| Last 5 s of bins | 4.0 to 4.8 Mbit/s |
| tailscaled CPU while sending | 13 to 19% of one core |
| Whole BEVO CPU | 28 to 29% of 4 cores before, 30 to 41% during |
| Ping RTT in the marker window | p50 195, p90 249, p99 297, max 335 ms, 1 of 512 lost, longest reply gap 110 ms |

<!-- end report: flood -->

![TCP throughput in 0.5 s bins, parked and on the flood lap, with BEVO CPU during the flood](figures/tcp_flood.png)

The flood marker window starts about 3 s before the TCP transfer and ends
about 6 s after it. So the RTT during the transfer may be higher than the
table shows. The UDP streams after the flood carried 8 Mbit/s with no loss,
so the uplink was not limited to 4 Mbit/s for the whole lap. The data does
not show why TCP fell. Possible causes are the radio conditions along the
lap and the reaction of TCP to the queue on the relay path.

### CAN and car LAN

<!-- begin report: can -->

| Bus | Bitrate | State | Bus errors | Frames/s | IDs | Estimated load | RX dropped | SPI IRQ thread CPU (% of one core) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| can0 | 1,000,000 bit/s | ERROR-ACTIVE | 0 | 4,166 | 93 (1 extended) | 46.8% | 210 of 530,689 at 15:00:04 (up 2 min), 200 of 7,049,828 at 15:46:33 (up 28 min) | 27.1% |
| can1 | 1,000,000 bit/s | ERROR-ACTIVE | 0 | 1,336 | 4 (0 extended) | 17.0% | 39 of 170,177 at 15:00:04 (up 2 min), 39 of 2,258,789 at 15:46:33 (up 28 min) | 28.9% |

<!-- end report: can -->

The bus load is an estimate from frame counts with average bit stuffing.
The SPI IRQ (interrupt request) thread CPU is the average since boot, from
`ps` at 15:46. can0 also counted 6 receive FIFO errors by 15:46.

Two boots show the same drop counts: 210 and 39 at 2 min of uptime, and 200
and 39 at 28 min. So the drops may all occur in the first minutes after
boot. We did not check this directly.

<!-- begin report: lan -->

| Car LAN address | Neighbour state on BEVO eth0 |
| --- | --- |
| 192.168.1.187 | INCOMPLETE |
| 192.168.1.10 | REACHABLE |
| 192.168.1.213 | FAILED |

<!-- end report: lan -->

192.168.1.10 answered with a Raspberry Pi MAC address (prefix `2c:cf:67`).
It is probably the LocusLock host. BEVO had tried to reach 192.168.1.187 and
192.168.1.213, and neither answered.

### BEVO restarts and clock

A separate read-only check on 12/8 examined BEVO's restarts and its screen
(data folder `2026-12-08-bevo-reboots-screen`, with the raw data below). In
short:

- BEVO booted 17 times on 12/8 up to 15:18. Some boots lasted less than a
  minute, so NTP did not set their clock.
- The boot at 15:18:12 was a power-on reset, not the watchdog. The 5 V input
  read 4.90 V with no undervoltage flag (`throttled=0x0`).
- BEVO restarted at about 15:04, just after the parked test set finished.
- Each boot starts with the clock at the last saved time. So the clock is
  behind by about the time BEVO was off: 38 s, 99 s and 679 s (11 min) for
  the three boots between 14:57 and 15:18. NTP corrects it about 51 s after
  the logger starts. The RTC battery reads 3.3 V while BEVO has power, but
  the RTC does not keep time while BEVO is off.

The ping log adds a second outage, from 15:51:47 to 15:56:04. The data does
not show its cause. Its rejoin looks the same as the rejoin after the 15:18
boot.

BEVO lost power again at about 16:04 and did not come back. Tailscale last
saw it then. The team confirmed that this was a failure of Orion's
low-voltage (LV) system, which ended testing for the day. BEVO runs from LV,
so each BEVO power loss is also an LV power loss. The cause of the LV
failure was not known when this was written.

The clock does not change these results. hil timestamps the ping log and
the markers, and `netprobe.py` uses only time differences on BEVO. BEVO's
own logger CSVs contain the clock step.

## What it means for autonomy

- **Camera video and a thinned cloud can go over BEVO.** Streams at 2 to
  8 Mbit/s lost nothing on the moving car. Keep a margin below 8 Mbit/s,
  because the RTT rose at 8 Mbit/s on the flood lap. The full Mid-360 cloud
  needs about twice the relay cap. Record it on the car, and send only a
  thinned cloud live.
- **To exceed the 22.8 Mbit/s cap**, try one of these:
  1. Tailscale peer relays on a team host.
  2. A team host with a public UDP port, so that BEVO can make a direct
     path.
  3. A path outside Tailscale for bulk data only.
- **The e-stop heartbeat.** A timeout of about 0.5 to 1 s would not have
  tripped falsely in this data. The data is limited, so measure again before
  you set the number. The e-stop also needs:
  1. A startup rule. Keep the car stopped until fresh heartbeats arrive
     steadily. Do not count the first seconds after a rejoin as a link
     fault.
  2. A freshness check on each heartbeat, by sequence number or sender
     time. A queue in the path delivered probes up to 6.5 s old.
  3. A rate cap below the uplink rate on all bulk traffic, so that a queue
     cannot delay the heartbeat.
- **CAN on BEVO.** The SPI CAN receive already costs about half a core, and
  can0 is near half its capacity. If the Kraken X60 steering motor shares a
  bus that BEVO reads, its frames add to both. Use this when you decide its
  bus.
- **Car LAN.** Change BEVO's address from 192.168.1.50, or give the Mid-360
  a different host address, before the LiDAR joins the car network. The team's Mid-360
  sends to 192.168.1.50 ([Livox tools](../tools/livox/README.md)).

## Limits

- One venue, one carrier (T-Mobile, band n41) and one afternoon.
- Short runs: two marked runs of 4.5 and 3.5 min, four 60 s bursts and one
  flood lap.
- Every Tailscale result used the Dallas DERP relay. A direct path or a peer
  relay can give different numbers.
- The far end was hil on a home connection. The real e-stop sender is a
  phone or handheld on cellular, with a different path.
- Ping RTT is a round trip. A heartbeat goes one way, so its gaps may be
  smaller.
- All UDP streams went from BEVO to hil. Only the parked TCP test measured
  the direction toward the car.
- One modem snapshot, taken parked.

## Next steps

- Repeat the bursts and the flood on longer laps, at more places on the
  track, with markers for each run.
- Measure the heartbeat path itself: a phone on cellular to BEVO, one way,
  with sender timestamps.
- Test a rate cap on BEVO (for example with `tc`) during a flood. Check that
  the ping RTT stays near 46 ms.
- Try a Tailscale peer relay or a direct path, and repeat the TCP test.
- Find the cause of the 15:51 outage and of the short boots. Compare their
  times with the 16:04 LV failure, and check the power feed to BEVO.
- Check the CAN drops just after boot. Repeat the CPU check with the
  steering motor's frames on the bus.
- Check the second antenna port and its SMA connector.

## Data

The raw data is not in git. Upload pending. To upload it:

1. Make a folder named `2026-12-08-bevo-cellular` on SharePoint under
   _VMS_ > Autonomous > Test Data.
2. Upload the test laptop's `lhr-test-data/2026-12-08-bevo-throughput`
   folder into it.
3. Upload `lhr-test-data/2026-12-08-bevo-reboots-screen` into it.
4. Compare the file count and size with the laptop, as the
   [testing rules](../README.md#rules) say.

The throughput folder holds the parked test set (`20261208-150004`), the
bursts (`drive-video-*`), the flood lap (`flood-*`), the ping log
(`pinglog-*.txt`), `markers.txt`, the CAN survey (`can-net-*`), the modem
snapshot (`modem-*.txt`), and the CAN counters and top processes from 15:46
(`can-stats-*.txt`, `bevo-extra-*.txt`).

## Make the tables and figures again

`report.py` makes every table on this page, the three figures and
`results.csv` from the data folder. It needs Python 3.10 or later and
matplotlib.

```bash
python3 report.py ~/lhr-test-data/2026-12-08-bevo-throughput            # figures, CSV and README tables
python3 report.py ~/lhr-test-data/2026-12-08-bevo-throughput --print    # print the tables only
```

After more runs, copy the new result folders, `markers.txt` and the ping
log from hil into the data folder. Then run it again. It can also read the
kit folder on hil directly (`python3 report.py ~/bevo-kit`). It replaces
only the blocks between the `begin report` and `end report` comments. Update
the Answer section by hand.

## Tools

The `tools/` folder holds the scripts that ran. Copy the folder to hil as
`~/bevo-kit`, or set `KIT` to its path. The scripts use the tailnet names
`raspberrypi` and `hil`. To change them, set `BEVO`, `PEER` or `BEVO_HOST`.

| Script | Runs on | What it does |
| --- | --- | --- |
| `netprobe.py` | hil and BEVO | Link test with the standard library only: `server`, `context`, `rtt`, `tcp-up`, `tcp-down`, `udp-up`, `cloudflare` |
| `netprobe-start.sh` | hil | Starts the netprobe server on port 5299 |
| `run_bevo_tests.sh` | hil | The parked test set |
| `run_drive_video.sh` | hil | `N` UDP bursts at `RATE` Mbit/s for 60 s, `GAP` s apart |
| `run_flood_lap.sh` | hil | One TCP flood with CPU samples, then UDP at 4 and 8 Mbit/s |
| `pinglog-start.sh` | hil | The 20 Hz ping log, for up to 4 h |
| `mark.sh` | hil | Adds a line to `markers.txt`, for example `mark.sh RUN3 START` |
| `cpu_sample.py` | BEVO | tailscaled and whole-machine CPU, once a second |
| `can_ids.py` | BEVO | Listen-only CAN ID survey: IDs, rates, data length, estimated load |
| `bevo_can_net.sh` | BEVO | CAN bitrate, state and errors, car LAN neighbours, clock sync |
| `bevo_once.sh` | hil | Waits for BEVO, then runs `bevo_can_net.sh` and `can_ids.py` |
| `bevo_extra.sh` | BEVO | Top processes, temperature, throttle flags, logger columns |
| `bevo_id.sh` | BEVO | Checks that this BEVO is the one on the car |
| `modem_snapshot.py` | BEVO | Read-only Quectel AT queries. Needs `pyserial`. Stops if another program holds the port |
| `pinglog_analyze.py` | any machine | Quick ping log summary for one time window. `report.py` does more |
| `watch_bevo_online.sh` | a laptop | Waits until a `tag:bevo` device is online on the tailnet |

Each UDP or TCP test uses cellular data: about 15 MB for a 2 Mbit/s burst
and about 90 MB for a flood lap.

# Phone e-stop messages (draft, version 1)

This page defines the bytes between the phone e-stop app and BEVO, and what
BEVO does with them
([#396](https://github.com/LonghornRacingElectric/lhre/issues/396)). It is
for the people who write the iOS app, the checker on BEVO and the hardware
timer. The reference checker and the fixed test bytes are in
[`lhr_phone_estop`](../../ros2/src/lhr_phone_estop/README.md).

This stop is for tests and demos of Orion only. The competition car needs the
standard Remote Stop System (DT.3.3). Its Remote Stop Control Box is the only
device that may send commands during a driverless run (DO.2.2).

The path on the car ([on-car architecture](on-car-architecture.md)):

```text
phone -> cellular -> BEVO checks the message -> BEVO feeds a hardware timer
      -> the timer opens a relay when it is not fed -> the car stops
```

## Open decisions

**Status: draft. These three decisions are Gray's and are open.** The page and
the checker use the draft answers below.

| | Question | Draft answer | If the answer changes |
| --- | --- | --- | --- |
| **(a) OPEN** | What does a lost link do after the link returns? | It latches like Stop. The car needs a new Arm. | The checker goes back to `ARMED` alone when the link returns. The state table loses one row. The bytes stay the same. |
| **(b) OPEN** | Which phones can do what? | Any paired phone can stop the car. Only one phone at a time, the active phone, can send Go. | One condition in the checker changes. The bytes stay the same. |
| **(c) OPEN** | Who may release a Stop that another person pressed? | Any paired phone with a steady link can arm. The status names the phone that stopped the car, and the app shows that name on the arm screen. | See [who may release a Stop](#who-may-release-a-stop). The bytes stay the same, because version 1 reserves the codes for it. |

The timeout is also open.
[#200](https://github.com/LonghornRacingElectric/lhre/issues/200) picks it
([the age limit](#the-age-limit)).

## Terms

| Term | Meaning |
| --- | --- |
| Checker | The program on BEVO that reads phone packets and decides if the timer gets a feed. |
| Feed | One pulse to the hardware timer. Feeds hold the relay closed. |
| Challenge | A random 8-byte number that BEVO puts in each status packet. |
| Proof | A signed phone packet that returns a challenge. |
| Age | The time since BEVO issued the challenge in the newest proof. BEVO measures it on its own monotonic clock. |
| Active phone | The phone whose Arm BEVO accepted. Only its packets hold the car. |
| Epoch | A number in each status packet. BEVO adds 1 at each change of state. |

## The rules in short

1. The car can move only while the active phone proves that the link is fresh.
2. A heartbeat keeps the car alive. It never arms the car and never grants Go.
3. Stop latches. Only a new Arm releases the latch.
4. Arm and Go are two separate commands from a person.
5. When the checker is not sure, it does not feed the timer.

## Packets

Each packet is one UDP datagram on the team tailnet. All integers are
unsigned and big-endian. Each layout has a fixed length, and the receiver
drops a packet of any other length.

Big-endian is the order of the key and signature bytes, so a packet has one
byte order. Fixed layouts have only one encoding, so both ends sign and check
the same bytes. Protobuf does not promise that.

### Phone to BEVO, 112 bytes

| Offset | Bytes | Field | Value |
| ---: | ---: | --- | --- |
| 0 | 4 | `magic` | `4C 48 52 45` (ASCII `LHRE`) |
| 4 | 1 | `version` | 1 |
| 5 | 1 | `kind` | See the table below |
| 6 | 2 | `reserved` | 0. BEVO drops other values |
| 8 | 8 | `phone_id` | The first 8 bytes of SHA-256 of the 65-byte public key |
| 16 | 4 | `session` | Random. New at each app start |
| 20 | 4 | `seq` | Adds 1 for each packet in a session |
| 24 | 4 | `epoch` | In `ARM` and `GO`: the epoch on the screen when the operator pressed. All packets of one press carry the same epoch. In other kinds: 0 |
| 28 | 4 | `action` | Adds 1 at each press of Stop, Arm or Go. All packets of one press carry the same number |
| 32 | 8 | `challenge` | The newest challenge, or 0 if the phone has none |
| 40 | 4 | `phone_ms` | Milliseconds on the phone's own clock. For logs only |
| 44 | 4 | `hold_ms` | Milliseconds from the arrival of that challenge to this packet. For logs only |
| 48 | 64 | `signature` | ECDSA over bytes 0 to 47 |

| `kind` | Name | Meaning |
| ---: | --- | --- |
| 1 | `HELLO` | "Send me the status." It never holds the car |
| 2 | `HEARTBEAT` | "I hold the car." It counts only from the active phone |
| 3 | `STOP` | Stop now, and latch |
| 4 | `ARM` | Release the latch. The sender becomes the active phone |
| 5 | `GO` | Start the mission |
| 6 | reserved | `RELEASE`, for [decision (c)](#who-may-release-a-stop). BEVO drops it now |

The `session`, `seq`, `phone_ms` and `hold_ms` fields never decide if the car
moves. They serve the logs, and `session` with `action` finds repeated Stops.

### BEVO to phone, 64 bytes

BEVO sends one status packet in reply to each phone packet with a correct
signature. It sends the reply to the source address of that packet.

| Offset | Bytes | Field | Value |
| ---: | ---: | --- | --- |
| 0 | 4 | `magic` | `4C 48 52 45` |
| 4 | 1 | `version` | 1 |
| 5 | 1 | `kind` | 128 (`STATUS`) |
| 6 | 1 | `state` | 1 `STOPPED`, 2 `ARMED`, 3 `GO` |
| 7 | 1 | `reason` | Why the car last stopped: 1 `BOOT`, 2 `STOP`, 3 `LINK_LOST`, 4 `CLOCK` |
| 8 | 8 | `phone_id` | The phone that this reply is for |
| 16 | 4 | `session` | Copied from the phone packet |
| 20 | 4 | `seq` | Copied from the phone packet |
| 24 | 4 | `epoch` | The current epoch. Random at boot |
| 28 | 2 | `max_age_ms` | The age limit in milliseconds |
| 30 | 1 | `refusal` | Why BEVO refused this Arm or Go. See below |
| 31 | 1 | `flags` | Bit 0: you are the active phone. Bit 1: BEVO accepts an Arm from you now. Bit 2: `stopped_by` names you |
| 32 | 8 | `challenge` | The newest challenge. Never 0 |
| 40 | 2 | `age_ms` | Age of the active phone's proof. 65535 if there is no active phone |
| 42 | 1 | `mission` | 0 unknown, 1 `OFF`, 2 `READY`, 3 `DRIVING`, 4 `FINISHED`, 5 `EMERGENCY` |
| 43 | 1 | `fault` | The `Fault` code of [`lhr_safety`](../../ros2/src/lhr_safety/README.md). 255 unknown |
| 44 | 2 | `orin_age_ms` | Time since the Orin's last heartbeat. 65535 unknown |
| 46 | 1 | `relay` | Measured relay: 0 unknown, 1 open, 2 closed |
| 47 | 1 | `stop_count` | How many different phones sent a Stop since the last Arm |
| 48 | 16 | `stopped_by` | The name of the phone that stopped the car, in ASCII. Zeros fill the rest |

`stopped_by` depends on what happened since the last Arm:

| What happened | `stopped_by` | `stop_count` |
| --- | --- | --- |
| One or more phones pressed Stop | The newest of them that is not the receiver. If the receiver was the only one, its own name | 1 or more |
| `LINK_LOST`, and nobody pressed Stop | The active phone whose link was lost | 0 |
| `BOOT` or `CLOCK`, and nobody pressed Stop | Empty: 16 zero bytes | 0 |
| The state is `ARMED` or `GO` | Empty | 0 |

The field prefers the other phone for this reason: two people often press
Stop at the same moment. The operator must not see only their own name and
miss that somebody else also saw a danger. The names come from the key list
on BEVO, so the app needs no list of phones.

`refusal` is 0 `NONE`, 1 `STALE` (old or unknown challenge) or 2 `EPOCH` (the
state changed since the operator pressed). It is 3 `NOT_STEADY` while the link
is too new. It can also be 4 `OTHER_PHONE` (another phone holds the car), 5 `NOT_ARMED` or
6 `NOT_READY` (the car does not report `READY`). Code 7 `STOP_HELD` is
reserved for [decision (c)](#who-may-release-a-stop).

Bytes 42 to 46 come from the car. No CAN message for them exists yet, so BEVO
sends "unknown" until the telemetry team and ELC agree on one. BEVO must also
send "unknown" when its last CAN frame for a field is too old.

**While the mission is unknown, BEVO refuses every Go with `NOT_READY`.** So Go
cannot work on the car until that CAN message exists. Heartbeats, Arm and Stop
work without it.

A status packet is smaller than the packet it answers, and BEVO never sends
one alone. So nobody can use BEVO to flood a third device.

### Versions

`magic`, `version`, `kind` and `phone_id` stay at the same offsets in every
version. Any other change to the bytes, or to their meaning, needs a new
version number. BEVO drops a version that it does not know, and does not
reply, because it cannot check the signature. Both ends must have the same
version. A phone with the wrong version shows `NO LINK` and can never arm.

## Keys and signatures

Each phone has its own P-256 key in the Secure Enclave. BEVO holds only the
public keys. This replaces the shared MAC key of the earlier design, because
one lost phone would expose a shared key for every phone.

| Item | Format | Source |
| --- | --- | --- |
| Algorithm | ECDSA on P-256 with SHA-256 | `SecureEnclave.P256.Signing.PrivateKey.signature(for:)` with `Data` uses SHA-256 ([Apple](https://developer.apple.com/documentation/cryptokit/secureenclave/p256/signing/privatekey)) |
| Signature | 64 bytes: `r` then `s`, 32 bytes each, big-endian | `rawRepresentation` ([swift-crypto](https://github.com/apple/swift-crypto/blob/main/Sources/Crypto/Signatures/ECDSA.swift)) |
| Public key | 65 bytes: `04`, then X and Y, 32 bytes each | `x963Representation` |

- **Not DER.** `derRepresentation` has a variable length. A fixed layout
  needs the raw form.
- **Signatures are random.** Apple documents that each call gives a different
  signature for the same data. So the checker must not compare signatures to
  find a duplicate.
- **Accept a high `s`.** For each correct (`r`, `s`), (`r`, `n - s`) is also
  correct. CryptoKit does not promise the low form. The Rust `p256` crate
  accepts both by default. Do not add a low-`s` check.
- **Key protection class.** Use CryptoKit's default,
  `kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, with no Face ID or Touch
  ID flag. A stricter class would block the signature on a locked phone, and a
  Face ID prompt would delay Stop.

The signature covers the magic, version and kind, so nobody can reuse it for
another command.

## Freshness

A cellular link can hold packets and deliver them together. On
[12/8](../../testing/2026-12-08-bevo-cellular/README.md), the path to BEVO
held probes for up to 6.5 s. A checker that watches only arrivals then counts
a steady stream of old packets as alive.

| Option | Result |
| --- | --- |
| Watch the gaps between arrivals | Refused. A queue delivers old packets at a steady rate |
| Compare the phone's wall clock with BEVO's | Refused. BEVO's clock was up to 11 min behind after a boot on 12/8, and the phone's clock can also be wrong |
| Learn the clock offset from the fastest packets | Refused. If the queue exists from the start, the learned offset hides it |
| **Return BEVO's challenge** | **Chosen.** BEVO needs only its own monotonic clock |

BEVO puts a random challenge in each status packet and stores the time of
issue. The phone returns the newest challenge that it has, signed. The age of
that proof is the BEVO time now, minus the time of issue. BEVO never uses the
arrival time of a heartbeat to feed.

This gives a hard limit. The phone cannot sign a challenge before BEVO issues
it. So after the phone stops sending, the feed stops at most one age limit
later, whatever the network holds.

The cost is that the feed needs both directions of the link. If only the path
to the phone fails, the car stops. That is correct, because the operator has
no status then.

BEVO issues a new challenge when it replies and the newest one is older than
10 ms. So a flood cannot push good challenges out of memory: with a 1 s age
limit, BEVO holds at most 101 of them.

## The age limit

The checker takes `max_age_ms` as a parameter with no default. #200 picks it.
This page does not suggest a value.

- **Two parts.** #200's T covers the whole path from the phone to the open
  relay. With H for the period of the hardware timer, T is about
  `max_age_ms` + H. The owner of H is
  [#357](https://github.com/LonghornRacingElectric/lhre/issues/357).
- **Upper bound.** The PDR stop table, d = v(T + 0.2 s) + v²/2a. The skidpad
  exit lane of 25 m caps T near 1.1 s.
- **Lower bound.** The greatest age between two proofs on the real link.
  Without loss, that is about one round trip plus two send periods. With the
  12/8 median round trip of 46 ms, that is about 150 ms. A lost packet in
  either direction adds 50 ms.
- **What to compare.** Both limits need the `peak_age_ms` log field
  ([logs](#logs-for-200)). On 12/8 only BEVO was on cellular. The phone adds a
  second cellular link, so measure again.

## Rates

| What | Rate | Reason |
| --- | --- | --- |
| Phone packets while the app is open | 20 Hz (each 50 ms) | The 12/8 test used this rate. About 18 kbit/s of payload |
| Status packets | One for each phone packet | No second timer, and no list of addresses to keep |
| Stop | 10 packets, 20 ms apart, then 20 Hz | One lost packet must not delay a Stop |
| Feeds to the timer | ELC sets it with H | Run the checker immediately before each feed |

The phone sends at 20 Hz in every mode. Only `kind` changes. We did not
measure how fast the Secure Enclave signs, and Apple gives no number. Measure
20 signatures per second on the real phone before the app design is final.

## States

BEVO starts in `STOPPED`. `STOPPED` is the latch.

| State | Feeds the timer | Go granted |
| --- | --- | --- |
| `STOPPED` | no | no |
| `ARMED` | yes, while the age is within the limit | no |
| `GO` | yes, while the age is within the limit | yes |

| From | Event | Condition | To |
| --- | --- | --- | --- |
| any | BEVO or the checker restarts | | `STOPPED`, `BOOT` |
| any | `STOP` from any paired phone **(b)** | Not a repeat of a Stop that BEVO already did | `STOPPED`, `STOP` |
| `ARMED`, `GO` | The age is more than `max_age_ms` **(a)** | | `STOPPED`, `LINK_LOST` |
| any | BEVO's monotonic clock goes back | | `STOPPED`, `CLOCK` |
| `STOPPED` | `ARM` from any paired phone **(c)** | Fresh challenge, current epoch, steady link | `ARMED`. The sender is the active phone |
| `ARMED` | `GO` from the active phone **(b)** | Fresh challenge, current epoch, car reports `READY` | `GO` |
| any | Anything else | | No change |

- **Why Arm and Go are separate.** Arm closes the relay, so the spring brake
  releases and the car can become `READY`. Go starts the mission. One command
  for both would start the car at the moment that the brakes release.
- **Why Arm needs a steady link.** On 12/8, after BEVO rejoined the tailnet,
  the path lost up to 48 probes in the first 5 s. The phone's proofs must stay
  within the limit for `settle_ms` (2,000 ms) before BEVO accepts its Arm.
- **Why Arm and Go carry the epoch.** The phone repeats an Arm until BEVO
  answers. Without the epoch, a repeat could release a second Stop that the
  operator never saw. Each command counts only for the state on the screen.
- **Why Go needs `READY`.** The rules start the mission from Ready (DO.1.1).
  `mission_manager` ignores a Go in every other state
  ([#602](https://github.com/LonghornRacingElectric/lhre/pull/602)). Without a
  check on BEVO, such a Go would disappear, and the operator would not know
  why. So the checker refuses it, and the phone shows `NOT_READY`. The check on
  BEVO does not replace the one on the Orin, because BEVO's view of the mission
  can be old.
- **One Go for each Arm.** After a run, press Stop. The next run needs a new
  Arm and a new Go. BEVO must pass each Go to the Orin once. A repeat could
  start the car by itself at a later `READY`. If the Orin ignores the Go, the
  phone shows `GO` while the mission stays `READY`. Press Stop, then arm and
  press Go again.
- **Arm does not reset the mission.** After a Stop, `mission_manager` stays in
  `EMERGENCY` until it gets a reset. Version 1 has no command for that. In the
  simulation, a person sends the reset. How the car gets it is still a
  question for the CAN message.
- **A Stop in `STOPPED` also counts.** It changes the epoch, so an Arm that is
  on its way is refused. The operator sees the new Stop first.
- **A late packet cannot repair a lost link.** The checker first tests the age
  at the current time, then reads the packet.

## A Stop is easier to accept than a Go

A false stop is annoying. A missed stop is dangerous. So the checks differ:

| Check | `STOP` | `ARM` | `GO` |
| --- | --- | --- | --- |
| Signature of a paired phone | needed | needed | needed |
| Fresh challenge | **not needed** | needed | needed |
| Current epoch | **not needed** | needed | needed |
| Steady link | not needed | needed | |
| Active phone | **not needed** | | needed |
| Car reports `READY` | | | needed |

- **An old Stop stops the car.** A Stop that waited 6 s in a queue is still a
  person who pressed Stop.
- **A repeated Stop acts once.** BEVO keeps the last `action` number that it
  did for each phone and session. Without this, late copies of a burst would
  stop the car again after an Arm. If BEVO restarts, it forgets the numbers.
  An old recorded Stop can then stop the car once more. We accept that.
- **A Stop without a correct signature does nothing.** This is the one check
  on Stop that can miss a stop. For the active phone the cost is small: the
  same key signs its heartbeats, and they end when Stop is pressed. The car
  then stops within the age limit. For another phone there is no second path.
  So its screen must show Stop as ready only after BEVO answers it.
- **Why not accept an unsigned Stop.** Every device on the tailnet, and every
  lost phone, could then stop the car at speed. A revoked key would have no
  effect. If false stops happen often, people learn to arm again without a
  look at the car.

## Who may release a Stop

This is open decision **(c)**. The draft answer lets any paired phone arm after
any Stop. The epoch makes sure that the operator's screen showed the newest
Stop, with the name, before the slide. It does not make sure that the operator
talked to that person.

If Gray answers "only the phone that pressed Stop can release it", then:

1. BEVO keeps the list of phones that pressed Stop, not only the count. It
   refuses each Arm with `STOP_HELD` until every phone in the list agrees.
2. A phone agrees with a new command, `RELEASE`. Arm cannot do this job. The
   person who pressed Stop would then become the active phone, which is not
   what they want.
3. A phone that is dead or out of range can never send `RELEASE`. The car then
   stays stopped until a person with a login on BEVO restarts the checker. A
   restart forgets the list. That person must look at the car first.
4. A button at the car would be faster than a login. ELC would have to add it.

Point 3 is the reason for the draft answer. A flat battery in a second phone
could end a test day. The other side is also real: with the draft answer, only
the name on the screen protects the second person.

## Cases

| Case | What BEVO does |
| --- | --- |
| Replayed heartbeat, `ARM` or `GO` | The old challenge is unknown or past the limit. No effect |
| Reordered or duplicate heartbeat | The age uses the newest proof only. An older proof changes nothing |
| A late `ARM` after a Stop | The epoch does not match. Refused |
| Restart of BEVO | `STOPPED`, `BOOT`. All old challenges are unknown, and the epoch is random. No state on disk |
| Restart of the app | A new `session`. The app sends `HELLO`, which does not hold the car, so an armed car stops within the age limit |
| New IP address or port of the phone | No effect. The key identifies the phone, and the reply goes to the newest address |
| Two phones | Each gets its own replies. The second `ARM` gets `OTHER_PHONE` or `EPOCH`. To change the active phone, press Stop, then arm on the other phone |
| Two people press Stop at the same moment | One latch. `stop_count` is 2, and each phone sees the other's name |
| Revoked key, or a phone that was never paired | Dropped, no reply, counted in the log. Its screen shows `NO LINK` |
| Unknown version or kind, wrong length, `reserved` not 0 | Dropped, no reply, counted in the log |
| Flood of bad packets | No stored state and at most one log record each second for each reason. If the CPU cannot check them all, good heartbeats go missing and the car stops. The tailnet access rules must let only the phones reach this port |
| Loss of BEVO power, a crash or a hang | No feeds. The hardware timer opens the relay |

A flood can also delay a Stop from a phone that is not active. That phone
repeats Stop until BEVO confirms it.

## Pairing

A public key is not a secret, but a swapped key is a danger. So pairing needs
no secret channel. It needs two people who compare a short number.

1. The app creates its key in the Secure Enclave at the first start.
2. The app shows the public key as a QR code and as text. It also shows the
   `phone_id` as 16 hex digits.
3. Send the public key to a person who can log in to BEVO. Any channel is
   correct.
4. That person adds one line to the key list on BEVO: a name and the key in
   hex. The name has 1 to 16 letters, digits, `-` or `_`. Use the name of the
   person, because the other phones show it after a Stop. The tool prints the
   `phone_id` that it calculates.
5. Compare the 16 digits with the phone, in person or on a call. If they
   differ, delete the line.
6. Restart the checker. A restart always latches Stop.
7. Press Stop on the new phone and look for the confirmed Stop on its screen.

To revoke a phone, delete its line and restart the checker. Also remove the
phone from the tailnet. A Secure Enclave key cannot move to another device, so
a new phone needs a new pairing. The tailnet login of a person on BEVO is the
root of trust: who can edit the list can add a phone.

## What the app must do

| Phone mode | Sends |
| --- | --- |
| Open, does not hold the car | `HELLO` |
| Operator slides to arm | `ARM`, until the status shows `ARMED` for this phone, a refusal arrives or 2 s pass |
| Holds the car | `HEARTBEAT` |
| Operator presses Go | `GO`, with the same end rule. `GO` and `ARM` also prove a fresh link |
| Operator presses Stop | `STOP` only. The heartbeat ends. After a confirmed Stop, `HELLO` |

- A Stop is confirmed when a status shows `STOPPED` and copies the `seq` of
  one of the `STOP` packets. Until then, show `STOP SENT, NOT CONFIRMED` and
  continue to send.
- On the arm screen, show the reason, `stopped_by` and `stop_count`. For
  example: `STOPPED BY sam. 2 phones pressed Stop.` An Arm quotes the epoch
  of that screen, not a newer one **(c)**.
- Send heartbeats from the same thread that handles the Stop button. If the
  screen freezes, the heartbeat must stop also.
- Stop the heartbeat when the app is not in front of the operator.
- Keep the status with the greatest `seq` of this session. Ignore an older one.
- Accept a status only from BEVO's tailnet address. The status has no
  signature. Tailscale already proves which device sent it, and BEVO holds no
  private key. A false status cannot move the car, because its challenge is
  unknown to BEVO.

The phone knows how old a status is without a common clock. The status is
newer than the phone packet whose `seq` it copies. So its age is at most the
time since the phone sent that packet.

| Status age | The screen shows |
| --- | --- |
| At most `max_age_ms` | The state, the reason, the car's mission and fault, and the link numbers |
| More than `max_age_ms` | `NO LINK`. The last state is grey, with its age. Never show it as current |
| `max_age_ms` after the last status arrived | On the active phone also: `BEVO HAS STOPPED THE FEED`. BEVO cannot have a newer proof by then. Do not show "the car has stopped", because the phone cannot know that |

When the link returns, the status shows `STOPPED`, `LINK_LOST`. The operator
must arm again **(a)**.

## Logs for #200

Each end writes one record for each packet, with times from its own monotonic
clock. No record needs a common clock.

| End | Field | Meaning |
| --- | --- | --- |
| BEVO | `gap_ms` | Time since the last packet from this phone |
| BEVO | `age_ms` | Age of the challenge in this packet |
| BEVO | `peak_age_ms` | Age that the last proof reached before this packet replaced it. **`max_age_ms` must be greater than this** |
| BEVO | `rtt_ms` | `age_ms` minus `hold_ms`: the round trip without the wait on the phone. Up to 10 ms too long |
| BEVO | `lost` | Missing `seq` numbers before this packet |
| BEVO | state changes, refusals and drops | With the reason, the phone and the epoch |
| Phone | `rtt_ms` | Time from the packet to the status that copies its `seq` |
| Phone | `gap_ms` | Time since the last status |
| Phone | presses | Time of each Stop, Arm and Go, and the time to its confirmation |

Match the two logs by `session` and `seq`.

## Who builds what

| Part | Owner |
| --- | --- |
| This page, the reference checker, the app | Autonomy |
| The checker on BEVO, the key list, the tailnet access rules, the UDP port number | Telemetry |
| The hardware timer, H, the relay and its sense line | ELC |
| The CAN message that carries Go to the Orin, and the car's mission and fault to BEVO | Autonomy, ELC and telemetry |

The port on BEVO must also obey these rules:

1. Call the checker immediately before each feed. Do not keep an old decision.
2. Feed from the same loop. Do not give the feed to a PWM output or a second
   thread, because that can continue after the checker hangs.
3. Read at most 64 packets between two feeds, so that a flood cannot hold the
   loop.
4. Use a receive buffer larger than 112 bytes. A smaller buffer cuts a long
   packet to a correct length.
5. Do not let a slow disk block the loop. Drop log records first.
6. The feed output must be inactive at boot.

## Not proven yet

- No phone, BEVO or relay has run this. The checks so far are the
  [tests of the reference checker](../../ros2/src/lhr_phone_estop/README.md#tests).
- The signing rate of the Secure Enclave and the checking rate of the CM5 are
  not measured.
- The age on two cellular links is not measured.
- The telemetry team and ELC have not reviewed this page.

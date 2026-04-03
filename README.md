<p align="center">
  <img src="docs/screenshots/dashboard.png" alt="RF 433 Control Centre — Dashboard" width="900">
</p>

<h1 align="center">📡 RF 433 MHz Control Centre</h1>

<p align="center">
  <strong>A web-based GUI to control 433 MHz RF devices from your Raspberry Pi — no command line needed.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Raspberry%20Pi%205-c51a4a?logo=raspberrypi&logoColor=white" alt="Raspberry Pi 5">
  <img src="https://img.shields.io/badge/frequency-433%20MHz-blue" alt="433 MHz">
  <img src="https://img.shields.io/badge/hardware-Superheterodyne-orange" alt="Superheterodyne">
  <img src="https://img.shields.io/badge/interface-Web%20GUI-green" alt="Web GUI">
  <img src="https://img.shields.io/badge/docker-ready-2496ED?logo=docker&logoColor=white" alt="Docker">
  <img src="https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white" alt="Python 3.11">
</p>

---

## What Is This?

If you've ever tried to sniff, record, or replay 433 MHz RF signals from a Raspberry Pi, you know the drill: SSH into the Pi, run some CLI tool, copy-paste codes, hope you got the protocol right, and repeat. It's painful.

This project replaces all of that with a clean, dark-themed web GUI that runs in Docker on your Pi. You open a browser, and everything is right there — live signal monitoring, one-click transmit, blind controls, scheduling, raw signal capture, auto remote detection, and real-time charts. No terminal required.

It's built specifically for the **433 MHz Superheterodyne** transmitter and receiver modules (the ones with the little metal can on the receiver board). More on why Superheterodyne matters [below](#why-superheterodyne).

---

## ⚡ Quick Start

```bash
# Clone the repo
git clone https://github.com/gil906/rf433controllerGUI.git
cd rf433controllerGUI

# Start it up
docker compose up -d

# Open in your browser
# http://<your-pi-ip>:8433
```

That's it. The GUI will be running at `http://<your-pi-ip>:8433`.

---

## 🛒 Hardware You'll Need

You need a **433 MHz RF Transmitter and Receiver pair** — but specifically the **Superheterodyne** version of the receiver.

**👉 Buy it here:** [433MHz RF Transmitter + Superheterodyne Receiver on AliExpress](https://www.aliexpress.us/item/2251832465112397.html)

<p align="center">
  <img src="docs/hardware/rf433-product-main.png" alt="433MHz RF Superheterodyne Transmitter and Receiver Kit with Antennas" width="550">
</p>

The kit comes with everything you need:
- **1x Superheterodyne Receiver module** (the board with the metal can — that can is the local oscillator)
- **1x Transmitter module** (the small board, usually marked FS1000A)
- **2x Coil spring antennas** (short one for TX, long one for RX — solder them on, they make a huge difference)

<p align="center">
  <img src="docs/hardware/rf433-kit-overview.png" alt="Receiver and Transmitter modules close-up" width="400">
  &nbsp;&nbsp;&nbsp;
  <img src="docs/hardware/rf433-antennas.png" alt="433MHz spring antennas — short for TX, long for RX" width="300">
</p>

> **Note:** The PCB colour may vary between batches (green, blue, etc.) — it doesn't matter, the circuit is the same.

<p align="center">
  <img src="docs/hardware/rf433-receiver-variants.png" alt="Receiver module PCB colour variants" width="450">
</p>

### Why Superheterodyne?

There are two types of 433 MHz receivers you'll find online:

| Type | How it works | Sensitivity | Noise | Good for this project? |
|------|-------------|-------------|-------|----------------------|
| **Super-regenerative** | Simple oscillator circuit | Low | Very noisy, lots of false signals | ❌ Not recommended |
| **Superheterodyne** | Mixes signal with local oscillator, filters at intermediate frequency | High | Much cleaner, better range | ✅ **This is what you want** |

The super-regenerative receivers (the cheap ones without the metal can) will technically work, but you'll be swimming in noise. The Superheterodyne receiver has that little silver/metal can on the board — that's the local oscillator, and it's what gives you clean, reliable signal reception. The difference is night and day, especially when you're trying to sniff remote codes from across the room.

For a couple bucks more, just get the Superheterodyne. Trust me on this one.

### Module Pinouts

Before you wire anything up, here's what each pin does on the actual modules.

**Receiver module** — 6 pins total (30.25 x 8.5 mm):

<p align="center">
  <img src="docs/hardware/rf433-receiver-pinout.png" alt="Superheterodyne Receiver module pinout and dimensions" width="500">
</p>

| Pin | Label | Function |
|-----|-------|----------|
| 1 | ANT | Antenna — solder the long spring antenna here |
| 2 | GND | Power ground |
| 3 | VIN (VDD) | Power input — **use 3.3V!** |
| 4 | DO (DATA) | Data output — this is what you connect to the Pi |
| 5 | DO (DATA) | Data output (duplicate, either works) |
| 6 | GND | Power ground (duplicate) |

**Transmitter module** — the pin layout printed on the PCB (left to right when looking at the pin side):

<p align="center">
  <img src="docs/hardware/rf433-transmitter-pinout.png" alt="Transmitter module pinout — DAT, EN, VCC, GND, and OUT antenna pad" width="500">
</p>

| Pin / Pad | Label | Function |
|-----------|-------|----------|
| OUT | Antenna | RF signal output — solder the short spring antenna here |
| DAT | Data | Wave signal input — this is what you connect to the Pi GPIO |
| EN | Enable | Enable pin (on this module it's tied to VCC internally, so it's always on) |
| **−** | GND | Power ground |
| **+** | VCC | Power supply — **use 5V for maximum range** |

The transmitter uses **ASK/OOK modulation** with >11dBm transmit power.

### Circuit Schematics

If you're curious about what's actually going on inside these modules, here are the circuit schematics from the manufacturer.

**Receiver IC (SYN480R)** — the Superheterodyne receiver. Notice the crystal oscillator Y1 at 13.52 MHz, the antenna input with 50Ω impedance matching, and the data output pin (DO). The RSSI pin gives you signal strength, and SHDN lets you put it to sleep (though we don't use that here):

<p align="center">
  <img src="docs/hardware/rf433-receiver-ic-schematic.png" alt="Superheterodyne receiver IC (SYN480R) circuit schematic" width="550">
</p>

**Transmitter IC (WL118)** — the ASK/OOK transmitter. Much simpler circuit. The crystal Y1 at 13.56 MHz sets the carrier frequency, and the DATA pin accepts the modulation input. The 100K resistor on the output is just a pull-down:

<p align="center">
  <img src="docs/hardware/rf433-transmitter-schematic.png" alt="Transmitter IC (WL118) circuit schematic" width="550">
</p>

This is why the Superheterodyne receiver is better — that crystal and the mixing stage give you a much narrower frequency response compared to a super-regenerative receiver, which basically amplifies everything in the entire band including noise.

---

## 🔌 Wiring — Connecting to the Raspberry Pi GPIO

Here's exactly how to connect the transmitter and receiver to your Raspberry Pi's GPIO header. This works on Pi 3, 4, and 5 — same GPIO layout.

### Wiring Diagram

```
                    Raspberry Pi GPIO Header
                    ┌───────────────────────┐
          3.3V  [1] │ ●                   ● │ [2]  5V
   SDA / GPIO2  [3] │ ●                   ● │ [4]  5V
   SCL / GPIO3  [5] │ ●                   ● │ [6]  GND
         GPIO4  [7] │ ●                   ● │ [8]  GPIO14
           GND  [9] │ ●                   ● │ [10] GPIO15
  ►TX  GPIO17 [11] │ ◄── TX DATA          ● │ [12] GPIO18
  ►RX  GPIO27 [13] │ ◄── RX DATA          ● │ [14] GND
        GPIO22 [15] │ ●                   ● │ [16] GPIO23
          3.3V [17] │ ●                   ● │ [18] GPIO24
        GPIO10 [19] │ ●                   ● │ [20] GND
         GPIO9 [21] │ ●                   ● │ [22] GPIO25
        GPIO11 [23] │ ●                   ● │ [24] GPIO8
           GND [25] │ ●                   ● │ [26] GPIO7
         GPIO0 [27] │ ●                   ● │ [28] GPIO1
         GPIO5 [29] │ ●                   ● │ [30] GND
         GPIO6 [31] │ ●                   ● │ [32] GPIO12
        GPIO13 [33] │ ●                   ● │ [34] GND
        GPIO19 [35] │ ●                   ● │ [36] GPIO16
        GPIO26 [37] │ ●                   ● │ [38] GPIO20
           GND [39] │ ●                   ● │ [40] GPIO21
                    └───────────────────────┘
                          (USB ports ↓)
```

### Pin Connection Table

| Module | Module Pin | → | Pi Pin # | Pi GPIO | Notes |
|--------|-----------|---|----------|---------|-------|
| **Receiver** | VCC | → | Pin 1 | 3.3V | ⚠️ **Must be 3.3V, NOT 5V!** |
| **Receiver** | GND | → | Pin 9 | GND | Any GND pin works |
| **Receiver** | DATA | → | Pin 13 | GPIO 27 | Signal input from receiver |
| **Transmitter** | VCC | → | Pin 2 | 5V | 5V gives better TX range |
| **Transmitter** | GND | → | Pin 6 | GND | Any GND pin works |
| **Transmitter** | DATA | → | Pin 11 | GPIO 17 | Signal output to transmitter |

### Visual Wiring Summary

```
┌──────────────────────┐          ┌──────────────────┐
│   RECEIVER (RX)      │          │  Raspberry Pi     │
│   Superheterodyne    │          │  GPIO Header      │
│                      │          │                   │
│   VCC ───────────────┼──────────┤► Pin 1  (3.3V)   │
│   DATA ──────────────┼──────────┤► Pin 13 (GPIO 27) │
│   GND ───────────────┼──────────┤► Pin 9  (GND)    │
└──────────────────────┘          │                   │
                                  │                   │
┌──────────────────────┐          │                   │
│   TRANSMITTER (TX)   │          │                   │
│                      │          │                   │
│   VCC ───────────────┼──────────┤► Pin 2  (5V)     │
│   DATA ──────────────┼──────────┤► Pin 11 (GPIO 17) │
│   GND ───────────────┼──────────┤► Pin 6  (GND)    │
└──────────────────────┘          └──────────────────┘
```

> **Important notes:**
> - The **receiver must run on 3.3V**. Running it on 5V won't damage it but it'll be unreliable and noisy.
> - The **transmitter should run on 5V** for maximum range. 3.3V works but you'll get shorter range.
> - **Solder the antennas!** Those 17.3 cm coil spring antennas that came with the kit? Solder them onto the ANT pads. Without antennas, your range drops to a few centimetres. With them, you'll easily get 10-30 metres through walls.
> - Keep the receiver **away from USB 3.0 ports** on the Pi — USB 3.0 generates interference in the sub-GHz range.

---

## 🖥️ The GUI — What You Get

The interface is a dark-themed, responsive web app with a sidebar for navigation. It works great on desktop and mobile. Everything updates in real-time over WebSocket, so you see signals the moment they arrive.

### 📊 Dashboard

<p align="center">
  <img src="docs/screenshots/dashboard.png" alt="Dashboard" width="850">
</p>

The dashboard is your home screen. At a glance you can see:

- **Signal counters** — total received (RX) and transmitted (TX) signals
- **Noise level gauge** — shows how much RF noise is in the environment, with an SNR (signal-to-noise ratio) indicator
- **Signal Timeline chart** — a real-time line chart showing received and transmitted codes over time
- **Protocol Distribution** — doughnut chart breaking down which RF protocols your signals are using
- **Hourly Activity heatmap** — a 7-day heatmap showing when your RF traffic peaks (darker = more signals)
- **Top Codes** — bar chart of the most frequently seen codes
- **Detected Remotes** — the system auto-detects when someone presses an RF remote nearby
- **Live Feed** — scrolling log of signals as they arrive in real-time
- **Quick Controls** — one-tap buttons for all your configured blinds
- **Batch controls** — "All Up / All Stop / All Down" buttons across all blinds at once

### 📻 Receiver Monitor

<p align="center">
  <img src="docs/screenshots/receiver.png" alt="Receiver Monitor" width="850">
</p>

This is where you capture and analyse incoming 433 MHz signals:

- **Auto Remote Detection** — click "Calibrate Noise", then "Start Listening", press your remote a few times, and the system automatically identifies your remote's code and separates it from background noise. No guessing needed.
- **Signal vs Noise Analysis** — a real-time frequency chart that shows signal spikes vs the noise baseline, so you can visually see which code is your remote and which is just interference
- **Top Signals by Strength** — ranked table of all captured codes, sorted by hit count
- **RX Chart** — real-time chart of decoded signal codes as they come in
- **Edge Activity** — shows raw GPIO edge events per second — useful for verifying the receiver is actually picking up RF activity
- **Decoded Signals Table** — every decoded signal with timestamp, code, protocol, pulse length, and whether it matched a saved device
- **Raw Record & Replay** — this one bypasses the decoder entirely. It records the exact raw pulse train from your remote and lets you replay it pulse-for-pulse. Great for non-standard protocols that the decoder can't handle.

### 📤 Manual Transmitter

<p align="center">
  <img src="docs/screenshots/transmitter.png" alt="Transmitter" width="850">
</p>

Send any code manually:

- Enter a decimal code, pick a protocol (1-10, including several Dooya/Kincmo blind variants), set pulse length, repeat count, and bit length
- The TX uses **busy-wait timing** for ±1 microsecond accuracy — way more precise than `time.sleep()`
- **Try All Dooya Variants** — brute-force button that cycles through all Dooya protocols, pulse lengths, and bit sizes to find what works with your blind motor
- **Dooya Motor Pairing Mode** — can't sniff your remote? Pair the Pi as a brand new remote instead. Disconnect motor power, reconnect, and the Pi rapidly sends pairing sequences. When the motor jogs, you're paired.
- **TX Chart** — visual log of transmitted signals

### 🔧 Hardware Diagnostics

<p align="center">
  <img src="docs/screenshots/diagnostics.png" alt="Diagnostics" width="850">
</p>

Troubleshooting made easy:

- **Wiring table** — shows each connection's status (active, power, ground)
- **System info** — backend type, Pi model, GPIO chip, gpiod version
- **Path check** — verifies `/dev/gpiochip0`, `/dev/gpiomem`, etc. exist
- **Library status** — confirms gpiod loaded correctly
- **Hardware tests:**
  - **RX Test** — monitors edges for 3 seconds, press your remote during the test
  - **TX Test** — sends code 1234567 to verify the transmitter works
  - **Loopback Test** — TX sends a code and checks if RX decodes it, proving the entire pipeline end-to-end
- **Troubleshooting guides** — expandable sections with common fixes

### ⚙️ Settings

<p align="center">
  <img src="docs/screenshots/settings.png" alt="Settings" width="850">
</p>

All configurable from the GUI:

- **GPIO pin assignment** — change RX/TX pins without editing code
- **Antenna power** — enable/disable antennas, set auto-shutdown timer
- **Receiver toggle** — turn the receiver on/off
- **Auto-relay** — automatically retransmit received signals (for extending range)
- **Dedup window** — filter out duplicate signals within N milliseconds
- **Audio alerts** — beep on signal received (browser audio)
- **Noise threshold** — adjust noise filtering sensitivity

### Other Tabs

- **🪟 Blinds** — add, edit, remove motorised blinds with up/down/stop codes. Learn codes directly from your remote.
- **🏠 Groups** — organise blinds into rooms or groups, control them together with custom icons
- **⏰ Schedules** — automate blind actions on specific days and times (e.g., "close all blinds at sunset")
- **🔔 Custom Signals** — save any RF code as a named signal and replay it with one click
- **🎬 Recordings** — record a sequence of signals with timing, then replay the whole sequence
- **📜 History** — searchable, filterable log of all signals with CSV export

---

## 📈 Charts and Graphs

The dashboard and various tabs are packed with real-time charts powered by **Chart.js**. Here's what you get:

```
┌─────────────────────────────────────────────────────┐
│  📈 Signal Timeline                                 │
│                                                     │
│  Code ▲                                             │
│       │    ╭─╮        ╭──╮                          │
│       │  ╭─╯ ╰─╮   ╭─╯  ╰─╮    ╭──╮               │
│       │╭─╯     ╰───╯      ╰────╯  ╰──╮             │
│       │╯                              ╰──           │
│       └──────────────────────────────────► Time      │
│       RX ████  TX ████                              │
├─────────────────────────────────────────────────────┤
│                                                     │
│  🍩 Protocol Distribution     📊 Top Codes          │
│       ╭───╮                    ▐████▌ Code A        │
│     ╱  P1  ╲                   ▐███▌  Code B        │
│    │  68%   │                  ▐██▌   Code C        │
│     ╲  P6  ╱                   ▐█▌    Code D        │
│       ╰───╯                    ▐▌     Code E        │
│                                                     │
├─────────────────────────────────────────────────────┤
│                                                     │
│  🔥 Hourly Activity Heatmap (7 days)                │
│  Mon ░░▒▒▓▓██▓▓▒▒░░░░░░▒▒▓▓▓▓▒▒░░                  │
│  Tue ░░░▒▒▓▓▓▓██▒▒░░░░▒▒▓▓████▒▒░░                  │
│  Wed ░░▒▒▓▓██████▓▓▒▒░░▒▒▓▓▓▓▒▒░░                  │
│  ...                                                │
│       0  2  4  6  8 10 12 14 16 18 20 22  (hour)    │
│                                                     │
├─────────────────────────────────────────────────────┤
│                                                     │
│  📶 Edge Activity (edges/sec)                       │
│       ▐█▌                                           │
│       ▐█▌▐█▌     ▐█▌                                │
│       ▐█▌▐█▌▐█▌  ▐█▌▐█▌                             │
│       ▐█▌▐█▌▐█▌▐█▌▐█▌▐█▌▐█▌                         │
│  ─────────────────────────────► Time                │
│                                                     │
├─────────────────────────────────────────────────────┤
│                                                     │
│  🎙️ Raw Pulse Waveform (after capture)              │
│       ┌┐  ┌──┐ ┌┐ ┌──┐  ┌┐ ┌┐ ┌──┐ ┌──┐           │
│       ││  │  │ ││ │  │  ││ ││ │  │ │  │           │
│  ─────┘└──┘  └─┘└─┘  └──┘└─┘└─┘  └─┘  └───        │
│       ◄─── pulse widths define 0s and 1s ──►        │
│                                                     │
└─────────────────────────────────────────────────────┘
```

Every chart updates live over WebSocket. When signals come in, you see them appear on the charts in real time — no page refresh needed.

---

## 🎓 How to Record and Replay Signals

This is probably why you're here. Here's how to capture the codes from any 433 MHz remote and replay them from the Pi.

### Method 1: Auto Remote Detection (easiest)

1. Open the **Receiver** tab
2. Click **"Calibrate Noise"** — wait 3 seconds while the system learns the background noise
3. Click **"Start Listening"**
4. Press a button on your physical remote **5-10 times**
5. Your remote's code will appear with a 🟢 marker and a confidence score
6. Click **"Select"** to save it to a blind or custom signal

The system automatically separates your remote's signal from random noise by looking at burst patterns (same code appearing many times quickly = someone pressing a button, not random interference).

### Method 2: Manual Sniff

1. Go to the **Receiver** tab
2. Watch the **Decoded Signals** table
3. Press your remote — you'll see codes appear with protocol and pulse length
4. Note the code, protocol, and pulse length
5. Go to **Blinds** tab → **Add Blind** → enter the codes for up/down/stop
6. Or go to **Custom Signals** → save any code for one-click replay

### Method 3: Raw Record & Replay (for tricky remotes)

Some remotes use weird protocols that the decoder can't handle. No problem:

1. Go to **Receiver** tab → **Raw Record & Replay** section
2. Select duration (3-12 seconds)
3. Click **"Capture"**
4. Immediately press your remote button repeatedly during the capture window
5. When done, you'll see the raw pulse waveform visualised on a canvas
6. Click **"Replay"** to retransmit the exact same pulse pattern
7. Click **"Save Pulses"** to keep it for later

This bypasses all protocol decoding — it just records the raw HIGH/LOW timings from your remote and plays them back verbatim.

### Method 4: Dooya Motor Pairing (when sniffing fails)

If you can't sniff the remote (maybe the remote uses rolling codes, or you just don't have one):

1. Go to **Transmitter** tab → **Dooya Motor Pairing Mode**
2. Disconnect power from your blind motor for 5 seconds
3. Reconnect power — the motor enters pairing mode for ~15 seconds
4. Click **"Start Pairing"** immediately
5. The Pi sends pairing sequences across all Dooya protocols
6. When the motor jogs, you're paired — save the working code

---

## 🏗️ Architecture

```
┌──────────────────────────────────────────────────┐
│                    Browser                       │
│              (any device on LAN)                 │
│                                                  │
│   ┌──────────────────────────────────────────┐   │
│   │           Web GUI (index.html)           │   │
│   │   Chart.js · WebSocket · Dark Theme      │   │
│   └────────────────────┬─────────────────────┘   │
└────────────────────────┼─────────────────────────┘
                         │ HTTP + WebSocket
                         ▼
┌──────────────────────────────────────────────────┐
│              Docker Container                    │
│              (rf433control)                      │
│                                                  │
│   ┌──────────────────────────────────────────┐   │
│   │         FastAPI + Uvicorn                │   │
│   │         (main.py, port 8433)             │   │
│   └────────┬─────────────────────┬───────────┘   │
│            │                     │               │
│   ┌────────▼────────┐  ┌────────▼────────────┐   │
│   │   RF Manager    │  │     Database        │   │
│   │  (rf_manager.py)│  │   (database.py)     │   │
│   │                 │  │    SQLite + WAL      │   │
│   │  TX: busy-wait  │  │                     │   │
│   │  RX: edge detect│  │  blinds, signals,   │   │
│   │  multi-strategy │  │  schedules, groups, │   │
│   │  decoder        │  │  recordings, etc.   │   │
│   └────────┬────────┘  └────────────────────┘   │
│            │                                     │
│            ▼                                     │
│   ┌──────────────────┐                           │
│   │   gpiod v2.2.1   │                           │
│   │  /dev/gpiochip0  │                           │
│   └────────┬─────────┘                           │
└────────────┼─────────────────────────────────────┘
             │
             ▼
┌──────────────────────────────────────────────────┐
│           Raspberry Pi GPIO                      │
│                                                  │
│     GPIO 17 (Pin 11) ──► TX Module (5V)         │
│     GPIO 27 (Pin 13) ◄── RX Module (3.3V)       │
│                                                  │
│     )))  433 MHz Radio  (((                      │
└──────────────────────────────────────────────────┘
```

**Key design decisions:**
- **gpiod v2** instead of the deprecated `RPi.GPIO` — works properly on Pi 5 which uses a different GPIO controller
- **Busy-wait for TX timing** — `time.sleep()` has ~55µs jitter on Pi 5, which is way too much for 350µs pulses. Busy-wait (`time.perf_counter()`) gives ±1µs accuracy
- **Edge-detection for RX** — uses hardware-level GPIO edge interrupts, not polling
- **Multi-strategy decoder** — tries ratio-based, protocol-specific, and adaptive decoding on every packet to maximise compatibility
- **Docker with device passthrough** — the container gets access to `/dev/gpiochip0` for GPIO control

---

## 🛠️ Supported Protocols

The system supports 10 built-in RF protocols:

| # | Name | Pulse (µs) | Sync Ratio | Bit Ratio | Common Uses |
|---|------|-----------|------------|-----------|-------------|
| 1 | Standard (rc-switch) | 350 | 1:31 | 1:3 / 3:1 | Most cheap RF outlets, doorbells |
| 2 | Long pulse | 650 | 1:10 | 1:2 / 2:1 | Some garage doors |
| 3 | Short pulse | 100 | 30:71 | 4:11 / 9:6 | High-speed devices |
| 4 | Garage door | 380 | 1:6 | 1:3 / 3:1 | Garage door openers |
| 5 | Medium pulse | 500 | 6:14 | 1:2 / 2:1 | Various remotes |
| 6 | Dooya (sync 12) | 340 | 1:12 | 1:2 / 2:1 | Dooya motorised blinds |
| 7 | Dooya (sync 10) | 340 | 1:10 | 1:2 / 2:1 | Dooya blinds (alt sync) |
| 8 | Dooya (sync 14) | 360 | 1:14 | 1:2 / 2:1 | Dooya blinds (long sync) |
| 9 | Kincmo (sync 8) | 330 | 1:8 | 1:2 / 2:1 | Kincmo AC2100 blinds |
| 10 | Dooya (1:3 ratio) | 350 | 1:12 | 1:3 / 3:1 | Dooya blinds (1:3 variant) |

If your device uses a protocol that's not listed, use the **Raw Record & Replay** feature — it captures and replays the exact signal regardless of protocol.

---

## 📂 Project Structure

```
rf433control/
├── docker-compose.yml      # Docker Compose config
├── Dockerfile              # Python 3.11-slim + gpiod
├── README.md               # You're reading this
├── app/
│   ├── main.py             # FastAPI backend — routes, WebSocket, scheduling
│   ├── rf_manager.py       # RF transmit/receive logic, multi-strategy decoder
│   ├── database.py         # SQLite database — blinds, signals, schedules, etc.
│   ├── requirements.txt    # Python dependencies
│   ├── templates/
│   │   └── index.html      # Single-page app HTML
│   └── static/
│       ├── css/
│       │   └── style.css   # Dark theme styles
│       └── js/
│           └── app.js      # Frontend logic — charts, WebSocket, controls
├── data/
│   └── rf433control.db     # SQLite database (auto-created)
└── docs/
    ├── screenshots/        # GUI screenshots
    └── hardware/           # Hardware reference images
```

---

## ⚙️ Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `RF433_PORT` | `8433` | Web UI port |
| `DATA_DIR` | `/data` | Where the SQLite database lives |
| `RF_GPIOCHIP` | `0` | GPIO chip number (0 for Pi 5) |

### Docker Compose Options

The included `docker-compose.yml` sets sensible defaults:
- 128 MB memory limit (this is a lightweight app)
- 0.25 CPU cap
- Auto-restart on failure
- Health check every 30 seconds
- Log rotation (10 MB max, 3 files)

You can change the port by setting the `RF433_PORT` environment variable:

```bash
RF433_PORT=9000 docker compose up -d
```

---

## 🔧 Troubleshooting

### Receiver not picking up signals?

1. **Check your wiring** — RX DATA must be on GPIO 27 (pin 13), VCC on 3.3V (pin 1)
2. **Solder the antenna** — 17.3 cm wire on the ANT pad. Without it you get almost zero range.
3. **Move away from USB 3.0** — USB 3.0 ports generate interference around 433 MHz
4. **Use the Diagnostics tab** — run the RX Test and check if you're seeing edge activity
5. **Check the frequency** — some blinds/devices use 315 MHz, not 433 MHz. Make sure your receiver matches.

### Transmitter not controlling devices?

1. **TX DATA on GPIO 17 (pin 11), VCC on 5V (pin 2)** — 5V gives better range
2. **Antenna!** — seriously, solder that antenna on
3. **Increase repeat count** — try 20-30 instead of the default 10
4. **Verify the code** — use the Receiver to sniff your original remote and confirm the code/protocol/pulse
5. **Rolling codes** — some devices use rolling codes, meaning the captured code only works once. Use the Dooya Pairing mode instead.

### Container can't access GPIO?

Make sure your `docker-compose.yml` includes:
```yaml
devices:
  - /dev/gpiochip0:/dev/gpiochip0
cap_add:
  - SYS_RAWIO
```

On Pi 5, the GPIO chip is `/dev/gpiochip0` (via `pinctrl-rp1`). On older Pis it might be `/dev/gpiochip0` or `/dev/gpiochip4` — check with `ls /dev/gpiochip*`.

---

## 🤝 Contributing

Found a bug? Have a feature idea? Want to add support for a new protocol? Open an issue or submit a PR. This project started as a personal tool to control some blinds, and it's grown from there.

---

## 📄 License

MIT — do whatever you want with it.

---

<p align="center">
  <em>Built for a Raspberry Pi 5 sitting on a shelf, quietly controlling all the blinds in the house. 📡</em>
</p>

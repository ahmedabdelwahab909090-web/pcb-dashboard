# PCB Inspection Dashboard — HWD-12001B

Flask backend + dependency-free web dashboard (no CDN, works offline on the factory LAN).

```
Browser ──HTTP/SSE──▶ Flask (app.py) ──▶ inspector.py  (rpicam-still + YOLO NCNN)
                         │            └─▶ conveyor.py   (stepper via GPIO)
                         └─▶ SQLite + images in ./data
check_board.py ──POST /api/results──▶ (optional: push mode)
```

## Try it on your laptop (demo mode, no hardware)

```bash
pip install -r requirements.txt
DEMO=1 python app.py          # Windows PowerShell:  $env:DEMO=1; python app.py
# open http://localhost:5000  -> press "Inspect Now" or enable "Auto cycle"
```

## Run on the Raspberry Pi (live mode)

```bash
scp -r pcb-dashboard pi@192.168.0.116:~/
ssh pi@192.168.0.116
cd ~/pcb-dashboard
python3 -m venv venv --system-site-packages     # keeps your existing ultralytics/gpiozero
source venv/bin/activate
pip install flask requests pillow
cp -r ~/yolo11s_ncnn_model .                     # or set MODEL_PATH=/full/path/yolo11s_ncnn_model
DEMO=0 python app.py
```
Open **http://192.168.0.116:5000** from any device on the network.
Auto-start on boot: edit paths in `pcb-dashboard.service`, then
`sudo cp pcb-dashboard.service /etc/systemd/system/ && sudo systemctl enable --now pcb-dashboard`.

`DEMO` auto-detects: it is off whenever `rpicam-still` exists on the machine.

## Two ways to connect your vision pipeline

**A. Dashboard drives inspection (default).** "Inspect Now" / Auto cycle calls `inspector.py`, which does the
same steps as `check_board.py` (capture 1280×960 → YOLO conf 0.20 → count classes). Class names returned by the
model must be `Capacitor, C.capacitor, M.capacitor, IC, Transformer, Resistor, Diode, LED` (case-insensitive).

**B. Keep your script, push results.** Add two lines to `check_board.py`:

```python
from pi_push import push_result
push_result(detected_counts, inference_ms, image_path="result_checked.jpg")
```
The server judges PASS/FAIL from `REFERENCE_COUNTS` in `config.py` (single source of truth).
Test the link with `python pi_push.py`.

## REST / SSE API

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/state` | full snapshot (latest, stats, conveyor, reference) |
| GET | `/api/events` | Server-Sent Events: `result`, `stats`, `busy`, `conveyor`, `auto`, `inspect_error` |
| POST | `/api/inspect` | trigger one inspection (409 if busy) |
| POST | `/api/results` | push result: multipart `data`=JSON `{counts, inference_ms, source}` + `image`=JPEG, or plain JSON |
| GET | `/api/history?q=&status=&page=&per_page=` | searchable log |
| GET | `/api/inspection/<id>` | one record with component breakdown |
| GET | `/api/export.csv` | CSV (honours q/status filters) |
| GET | `/api/stats` | totals, rates, missing-part frequency |
| POST | `/api/conveyor` | `{action: start|stop|jog|reverse|speed, value}` |
| POST | `/api/auto` | `{enabled: true|false}` |
| DELETE | `/api/history` | wipe records |

Set `API_KEY=secret` to require `X-API-Key` on `POST /api/results` and `DELETE /api/history`.

## Conveyor wiring (A4988 / DRV8825 / TB6600 style driver)

Defaults in `config.py` (BCM numbering): STEP=17, DIR=27, EN=22 (active-low), optional ALERT_PIN for a buzzer/lamp/diverter.
Change with env vars (`STEP_PIN=…`). Without GPIO the conveyor runs in **SIM** mode (the dashboard shows "SIM").
Power the motor from its own supply, share GND with the Pi, and test at low speed first.
Software pulses from Python are fine for a prototype; for smoother motion use `pigpio` hardware-timed waveforms.

**Auto cycle** = run belt `AUTO_ADVANCE_SECONDS` → stop → settle → inspect → reject signal if FAIL → repeat.
Replace the timed advance with an IR/limit sensor for production (hook it in `auto_loop()` in `app.py`).

## Tuning

| Variable | Default | Meaning |
|---|---|---|
| `CONF` | 0.20 | YOLO confidence threshold |
| `SETTLE_SECONDS` | 0.6 | wait after belt stops before capture |
| `AUTO_ADVANCE_SECONDS` | 3.0 | belt run time per board |
| `CONVEYOR_SPEED` | 800 | steps/second |

## Files

```
app.py        routes, SQLite, SSE, inspection cycle
config.py     reference counts, pins, thresholds
inspector.py  LiveInspector (camera+YOLO) / DemoInspector
conveyor.py   stepper control + simulation
pi_push.py    helper for check_board.py
static/       index.html, style.css, app.js
```

A board is **FAIL** when any class count differs from the golden reference — fewer (MISSING) or more (EXTRA).

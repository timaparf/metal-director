# Metal Director

Metal Director monitors and switches up to eight camera inputs on a Blackmagic ATEM. Use it for manual switching, suggested cuts, or automated framing protection and timed shot rotation. Person and face detection run locally on the CPU. The original ATEM Television Studio HD has been tested on hardware. ATEM Mini Pro, Pro ISO, and Extreme Multiview presets are included and have been exercised in the simulator.

![Metal Director monitor in the simulator, with Preview on the left, Program on the right, and five camera tiles below](docs/screenshots/live-monitor.png)

*Bundled Podium demo. The monitor shows camera tallies, person boxes, shot eligibility, and the decision log.*

[Easy start](#easy-start) · [Manual install](#manual-install) · [Try the demo](#1-simulator-and-bundled-demo) · [Connect the ATEM](#3-physical-atem-and-live-multiview-capture) · [Calibrate](#calibrate-and-save) · [Move your presets](#move-your-presets-to-another-computer) · [Troubleshoot](#troubleshoot)

## Easy start

1. [Download Metal Director as a ZIP](https://github.com/timaparf/metal-director/archive/refs/heads/main.zip). Extract the **whole folder** to a writable location such as Documents. Keep the launcher inside that folder.
2. Open the file for your computer. Leave the window open while it downloads and verifies Python, installs Node.js and the app packages, and builds the switcher controls. You can choose your mode as soon as the menu appears.

   | Computer | Open this file |
   | --- | --- |
   | macOS 15 or later | Double-click **Start Metal Director.command** |
   | Windows 10 or 11, 64-bit | Double-click **Start Metal Director.cmd** (shown as a Windows Command Script if extensions are hidden) |
   | Linux, x86-64 or ARM64 with glibc | Open a terminal in the folder and run `bash "Start Metal Director.command"`. Requires Bash, curl, tar and sha256sum. |

3. Choose how to start. The dashboard opens in your browser when both services are ready.

   | Press | What opens |
   | --- | --- |
   | **Enter** | **Demo** with five camera tiles and a simulated switcher. Try **Run framing demo**. |
   | **2**, then **Enter** | **Live setup**. Enter the switcher's IP, click **Connect ATEM**, select your capture device and click **Use capture device**. [Choose the right Multiview preset](#select-the-multiview-layout) before switching. |
   | **3**, then **Enter** | **Replay**. Paste the path to a recording and press Enter. The switcher is simulated. |

**To stop**, return to the launcher window, type **Q** and press **Enter**. Closing the browser leaves the app running. To change modes, stop and reopen the same file. If the browser does not open, visit [the local dashboard](http://127.0.0.1:8765/).

**First launch needs Internet.** You do not need Git, Python, Node.js, or a second terminal. The launcher verifies the [Python](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) and [Node.js](https://nodejs.org/dist/v24.24.0/SHASUMS256.txt) archives against pinned SHA-256 checksums. It keeps its own installation under `local/launcher/`. Subsequent starts reuse the installed packages offline unless dependencies, the bridge build, or the installation path change. Install and test before going on air.

Auto and the Sermon timer start off. Live setup waits for you to choose the ATEM and capture device. It uses `local/atem-hd-presets.json`, the same live settings as the manual commands below. Demo and Replay have separate preset files. When updating from a new ZIP, [copy your saved preset files](#move-your-presets-to-another-computer) into the new folder before launching.

## How it connects

- Feed the ATEM HDMI or SDI **Multiview** into a capture device connected to the operator computer.
- Put the operator computer and ATEM on the same network for Ethernet control of M/E 1.
- The physical ATEM supplies broadcast Program video and audio. The dashboard shows tracking and framing overlays in the browser.

The dashboard and control bridge listen on the operator computer's loopback interface. The hardware-free simulator uses the same dashboard and can run with bundled footage or your own Multiview recording.

## Manual install

Skip this section and the two-terminal commands if you use **Easy start**.

Install Git, Python 3.12 or 3.13, and Node.js 22 or newer. The verified setup used macOS on Apple silicon, Python 3.13, Node 25, and Chrome. The bundled requirements use the OpenCV 5.1 wheel, which requires macOS 15 or later on Apple silicon. Choose a Python interpreter with wheels available for your OS and CPU. Setup downloads the application dependencies. Both ONNX models and all demo videos are included in the clone, so the installed app can run offline.

On macOS or Linux, run the following in a terminal. Use `python3.12` or `python3.13` explicitly if `python3 --version` reports a different version.

```sh
git clone https://github.com/timaparf/metal-director.git
cd metal-director
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix control ci
npm --prefix control run build
```

On Windows, run the following in PowerShell with the Python launcher installed.

```powershell
git clone https://github.com/timaparf/metal-director.git
cd metal-director
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm.cmd --prefix control ci
npm.cmd --prefix control run build
```

## Manual launch

Run the bridge and dashboard in separate terminals from the project directory. Open [Metal Director](http://127.0.0.1:8765/) on the computer running the dashboard. Use Ctrl+C in both terminals to shut down. The default bridge port is 8766. To run another instance, choose a different dashboard `--port` and set `ATEM_PORT` on its bridge to match the dashboard's `--bridge-port`.

### 1. Simulator and bundled demo

Terminal 1

```sh
ATEM_MODE=simulated npm --prefix control start
```

Terminal 2

```sh
.venv/bin/python -m director --demo --settings local/demo-presets.json
```

On Windows PowerShell, use these two commands in separate terminals.

```powershell
$env:ATEM_MODE = "simulated"
npm.cmd --prefix control start
```

```powershell
.\.venv\Scripts\python.exe -m director --demo --settings local/demo-presets.json
```

The 68-second Multiview loops. It starts on Center Close with Stage Left on Preview. The authored move toward the edge begins at about 5 seconds, followed by the brief re-entry near 11 seconds and the stable return near 15 seconds. Click **Run framing demo** in the Auto director to rewind, start on the preset's preferred shot, and arm the simulator in one step. Expect a cut to Stage Wide before the brief re-entry and a return around 17–18 seconds. To try periodic cuts afterward, enable **Sermon timer**. Start in **Suggest** to watch recommendations without changing Program. A manual cut during the demo starts the preset's manual hold. In **Simulator controls**, use **Panel cut**, **Disconnect ATEM**, **Stall capture**, **Stall detection**, or **Suppress next cut** to exercise the corresponding behavior.

The demo runs the person and face detectors on five views composed from the same recording. Enable **Person tracking** to see the boxes follow the detected speaker. Add `--scripted-detectors` to the demo command to reproduce the scripted observations used in automated tests. The top two areas of the bundled Multiview are fixed reference views. In the simulator, the dedicated Program and Preview panes track the actual simulated buses and label their video as **Input crop**.

Keep the simulated ATEM running and choose one of these dashboard commands to try the additional bundled scenes. Open the same dashboard URL. Stop the previous dashboard first.

```sh
.venv/bin/python -m director --demo --demo-scene stability --settings local/stability-presets.json
.venv/bin/python -m director --demo --demo-scene seminar --settings local/seminar-presets.json
.venv/bin/python -m director --demo --demo-scene lectern --settings local/lectern-presets.json
```

| Demo | What to watch |
| --- | --- |
| Camera shake | Click **Run framing demo**. The preferred camera shakes from seconds 4–8 while the other tiles stay steady. Watch its motion warning, the cut to wide, and the stable return. |
| Seminar | The presenter walks across the foreground audience. Compare the reported framing in the close and wide views and inspect the tracking zones. |
| Lectern | Compare the speaker's headroom in the different crops, including the deliberately tight Stage Right crop. |

### 2. Simulator and a recorded Multiview

Terminal 1

```sh
ATEM_MODE=simulated npm --prefix control start
```

Terminal 2, using your recording's path

```sh
.venv/bin/python -m director --playback "/absolute/path/to/your-multiview.mp4" --settings local/playback-presets.json
```

For the real-detector test sample, use the same command with the bundled recording.

```sh
.venv/bin/python -m director --playback demo/multiview.mp4 --settings local/playback-presets.json
```

Playback loops at the decoded file's rate and always runs the CPU detectors. Use a recording of the full Multiview, then adjust camera crops to its layout. The simulator controls and bus routing work the same way during playback.

On Windows, keep the PowerShell simulator bridge running and use `.\.venv\Scripts\python.exe` in place of `.venv/bin/python` in any playback or demo command.

### 3. Physical ATEM and live Multiview capture

Connect the switcher's HDMI or SDI Multiview to a capture device that accepts its video format. On the Television Studio HD, use its dedicated Multiview output. On the supported ATEM Mini models, assign the HDMI output to **Multiview** using **M/V** on the switcher or ATEM Software Control. The device must expose a video input to OpenCV through the selected OS backend. Use an HDMI or SDI UVC capture path if the available vendor capture hardware requires its own SDK and has no compatible system input. On macOS, grant the terminal or launcher camera permission. [Blackmagic ATEM Mini setup guide](https://www.blackmagicdesign.com/products/atemmini/gettingstarted)

Put the control computer on the same network as the ATEM. Read the ATEM's actual IP in ATEM Setup, and check reachability with ATEM Software Control. The bridge uses UDP 9910 to the switcher. To enter the address and choose capture interactively, run these commands in separate terminals.

```sh
ATEM_MODE=physical npm --prefix control start
```

```sh
.venv/bin/python -m director --setup --backend avfoundation --settings local/atem-hd-presets.json
```

In **Production setup**, enter the ATEM IPv4 address and press **Connect ATEM**. Connect the Multiview capture device, press **Refresh devices**, select the capture device by name, then press **Use capture device**. That single capture feed carries the ATEM Multiview. The device list uses the same OpenCV backend as capture. If the backend cannot list a device, use the **Enter device index** option. Check the Multiview image and the ATEM connection status before calibrating. Starting setup and changing either input leave Auto in Off.

On Linux, use `--backend v4l2` in the dashboard command. On Windows PowerShell, run `$env:ATEM_MODE = "physical"` and `npm.cmd --prefix control start` in the bridge terminal. Run the following in the dashboard terminal. Try `--backend msmf` if your capture device uses Media Foundation.

```powershell
.\.venv\Scripts\python.exe -m director --setup --backend dshow --settings local/atem-hd-presets.json
```

The following commands still support a preconfigured launch. Replace the example IP, capture index, and requested frame rate with the values verified in rehearsal.

Terminal 1

```sh
ATEM_MODE=physical ATEM_IP=192.168.10.240 npm --prefix control start
```

Terminal 2, for an example macOS capture device at index 0 and 1080p25

```sh
.venv/bin/python -m director --device 0 --backend avfoundation --width 1920 --height 1080 --fps 25 --settings local/atem-hd-presets.json
```

`--backend v4l2` selects Linux V4L2. On Windows, use `--backend dshow` or `--backend msmf` for a video input that supports the requested format. `--backend auto` uses OpenCV's platform default. Verify the actual frame size and rate in the dashboard because device drivers can negotiate a different format. Blackmagic documents the original unit's connectors, Multiview layouts, and front-panel controls in its [ATEM Television Studio Switchers manual](https://documents.blackmagicdesign.com/UserManuals/ATEM_Television_Studio_Switchers_Manual.pdf).

The physical **Transition** button starts disabled. During the off-air rehearsal, verify the installed firmware, transition behavior in ATEM Software Control, and the model and protocol reported by the bridge. From another terminal, use `curl -fsS http://127.0.0.1:8766/state` to see the reported model, protocol, video mode, and live bus assignments. The verified launch setting below applies to the original Television Studio HD. On ATEM Mini hardware, use **CUT** for dashboard switching and run transitions from the ATEM itself.

```sh
ATEM_MODE=physical ATEM_IP=192.168.10.240 ATEM_TRANSITION=verified npm --prefix control start
```

### Select the Multiview layout

Use the **Preset** dropdown at the top of the dashboard. The selection is saved with the preset library.

| Switcher | Preset | Match these Multiview positions |
| --- | --- | --- |
| Original ATEM Television Studio HD | **8 Cameras** | HDMI and SDI inputs 1–8 in the two rows of four |
| ATEM Mini Pro or Pro ISO | **ATEM Mini Pro / Pro ISO** | Preview upper left, Program upper right, HDMI 1–4 in the middle row. The bottom row shows status and media tiles. |
| ATEM Mini Extreme with eight HDMI inputs | **ATEM Mini Extreme (10 views)** | In ATEM Software Control, select the **10-view** layout. Assign Preview upper left and Program upper right. Assign HDMI 1–4 left to right in the middle row and HDMI 5–8 left to right in the bottom row. |

If your ATEM swaps the upper outputs or uses different tile assignments, update the crop rectangles and input IDs in **Calibration**. Mini templates start with manual camera roles so you can assign a preferred shot, alternates, and a wide fallback for your stage. The original ATEM Mini requires another source for a full Multiview. Verify the Mini hardware setup off-air before using automation. [Blackmagic ATEM Mini manual](https://documents.blackmagicdesign.com/UserManuals/ATEM_Mini_Manual.pdf#page=57)

## Calibrate and save

![Calibration view showing the return zone over the speaker with Preview and Program visible above it](docs/screenshots/calibration.png)

1. Select the layout for your switcher. A fresh production setup selects **8 Cameras**. Use **Calibration → Add camera** to extend a smaller preset or **Remove camera** to shorten it. For each camera, choose **Tile crop** and click **Draw new** to drag a rectangle on the full Multiview. Drag a rectangle's interior to move it or a corner to resize it. Save after checking the crop and ATEM input ID. Name each input and avoid the baked-in labels and tally borders where the layout permits.
2. If the physical Multiview includes composite panes, draw **Program composite** and **Preview composite** over their exact positions. Otherwise select **Use input crop**. The two panes always show the ATEM bus assignments. **Multiview composite** means the video comes from the calibrated output area, including any content already composited on the ATEM. **Input crop** means the video comes from the selected input tile.
3. Edit **Tracking region**, **Exit boundary**, **Return / selection zone**, and **Face position zone** on the camera image. The tracking region should cover the stage and exclude the audience, visible screens, and other people. The exit zone fits inside tracking. The return zone fits inside exit and should leave headroom for movement. The person box center and a small portion of its horizontal span must fit within the framing zone. Subject and face size fields are fractions of tile height. Face confidence, face size, and face center position apply when **Require a face** is enabled. Set the wide fallback to qualify on a person alone.
4. If loss of a camera feed creates a detailed slate, show that slate, click **Learn no-signal image**, and save. Uniform tiles and learned slates are filtered. Relearn the slate after moving the tile or changing the Multiview layout. Test the actual capture device's behavior when video goes away.
5. Set camera roles and priority. Enable at most one preferred camera. Cameras with the **Manual only** role or with **Enable automation** turned off stay available for manual control. The **Enabled** checkbox on a camera tile controls whether that input is available in the dashboard. Use **Presets** for timing, creation from Sermon defaults, duplication, JSON import, and export. Save before activating a different preset. Settings reload from the JSON file supplied with `--settings`.

### Move your presets to another computer

- To copy the full library and its active preset, copy the JSON file you passed to `--settings`, such as `local/atem-hd-presets.json`. Start the new dashboard with `--settings` pointing to the copy. The file contains camera mappings, crops, zones, exposure and motion checks, and timer rules.
- To move a single preset, use **Presets → Export saved preset**, then **Import preset** on the other computer. Imports require a unique name. If the name already exists on the destination, give a duplicate a new name before exporting it.
- On the destination computer, enter the ATEM IP and select its capture device in **Production setup**. Each session starts with Auto and the Sermon timer off.

## Operate

- Click a camera tile to put it on **Preview**. **CUT** takes the current ATEM Preview to Program. **Transition** runs the ATEM AUTO transition when supported. **Direct to Program** selects a camera for a direct cut. Program and Preview tallies follow switcher state, including cuts made outside the dashboard.
- Use the **Enabled** checkbox on each camera tile to exclude unused inputs from dashboard switching and Auto. The control saves to the active preset. If you disable an input that is on Program, the app leaves it on air for the operator to switch away from.
- The app starts in **Off**, with manual control active. **Suggest** displays the proposed destination and reason. **Auto** requires **Resume Auto**. **Pause Auto** stops new automatic dispatches. A manual Program change holds the new shot for the configured time. If a Program change conflicts with a pending automatic cut, Auto pauses and asks for re-arming.
- Framing protection waits for sustained edge proximity or loss of usable framing before seeking a fallback. It prefers a qualified wide shot and holds Program if none of the configured alternatives qualify. A confirmed framing fallback can return to stable preferred framing. A timed cut has its own duration and does not trigger that return.
- Each camera reports framing and steadiness independently. Framing uses the configured subject size, exit zone, face requirements, and minimum headroom. Steadiness estimates coherent background motion while masking the detected speaker and the Multiview borders and labels. Auto excludes a moving camera from selection and can cut away from sustained motion on Program. Fast deliberate pans can trigger the same check. **Looks steady** means the visible background has stayed still across recent frames, even when there are too few corners to measure its movement. **Stability unverified** means the available picture cannot establish steadiness. Adjust **Min headroom** and **Motion limit** in Calibration. A motion limit of zero turns off the motion check for that input.
- In **Calibration**, enable **Check for images that are too bright or too dark** per camera and save the preset. The check flags severe exposure when most of the tile approaches black or white, or when half of the sampled picture is nearly pure white. The sample excludes the tally border and label area. A reliable face can also flag underexposure when most of its center is below the **Face darkness cutoff**, which starts at 55 on a 0–255 brightness scale. Set the cutoff to 0 to use tile brightness alone. Suggest and Auto exclude a flagged shot from selection. With framing protection enabled, sustained bad exposure on Program can trigger a fallback after the same delay used for edge proximity. Manual switching stays available.
- **Sermon timer** is a separate switch in Auto director. It starts off each session. Enable it and arm Auto to rotate among eligible alternate cameras during a long sermon. Enabling it starts a fresh interval. Open **Shot timer** to see how long the current shot has been on Program and save a fixed duration, a random range, and a minimum shot length to the active preset. If the sermon timer is already running, saving a shorter duration can make a cut due immediately.
- **Next camera** names the current candidate and shows the estimated time until it is due. A **NEXT** badge marks its tile. The timer keeps an eligible candidate when another camera of the same role and priority only gains a better framing score. Enable **Stage next on Preview** to put upcoming timed candidates on ATEM Preview while Auto is armed. A manual Preview selection takes priority until the next Program change. Very short lead times are reserved for the actual cut.
- Timed cuts return to the eligible preferred camera when it is off Program. Otherwise they choose eligible alternates in order of priority and framing quality. **Wide shot spacing** in **Shot timer** can reserve occasional timed cuts for the eligible wide fallback, with a default cooldown of three normal intervals. **Only when no other shot qualifies** lets the timer choose an eligible wide shot at the normal interval when no regular candidate qualifies. **Off** reserves Wide for framing protection. **Avoid previous shot**, the minimum cut gap, and framing protection still apply.
- Suggest and Auto use the same rules. The state machine uses a monotonic clock and retains the frame timestamp through inference. Each automation cut has a Program guard at dispatch and needs confirmation from the ATEM Program bus. Capture loss, stale detections, control loss, confirmation timeouts, and unexpected Program state stop Auto. Restore video/control and press **Resume Auto** to re-arm. A command already sent to the switcher can still take effect, so use the physical panel to take over immediately during rehearsal if needed.
- **Person tracking** draws a cyan box around the detected speaker on camera tiles and Program and Preview input crops. It starts enabled and remembers your setting in the browser. **Face** and **Zones** are independent overlays. The app never overlays the ATEM's broadcast image. Use the status bar and decision log to inspect capture FPS, frame age, detector status, and cut reasons.

ATEM protocol 8 or later uses an acknowledged read-only clock request to check Ethernet contact. The bridge uses the ATEM library's transport keepalive for older firmware, which can take about five seconds to declare a loss. Firmware version and protocol version are separate. Since the dashboard and panel share a bus, a physical cut to the same destination at the instant an app command is in flight can appear as that command's confirmation. The [atem-connection source and documentation](https://github.com/Sofie-Automation/sofie-atem-connection) describe the control library.

Diagnostic recording is opt-in. Add `--record local/rehearsal-multiview.mp4` to a dashboard command to save a 12 fps Multiview MP4 without audio. Use a new filename and stop the dashboard cleanly to finalize it. The video is for visual diagnostics. Verify Program audio using the ATEM output or an off-air confidence monitor.

## Troubleshoot

| What you see | What to check |
| --- | --- |
| Launcher will not open | Extract the ZIP first. On macOS, if Finder lost the executable permission, open Terminal in the extracted folder and run `bash "Start Metal Director.command"`. If the OS blocks the download, check its security message and confirm the source before proceeding. On Windows, use a short local folder path and check that curl.exe, tar.exe and PowerShell are available. |
| Setup failed | Check Internet access to GitHub releases, nodejs.org, PyPI and the npm registry, then open the launcher again. For a clean reinstall, stop the app and remove **only** `local/launcher/`. Keep the JSON preset files in `local/`. |
| Already running or port busy | Return to the original launcher or dashboard. Use **Q** and **Enter** in the original launcher to stop it. If another application owns port 8765 or 8766, use the manual launch instructions with separate ports. |
| Browser cannot connect | Open the dashboard URL on the operator computer. Check the dashboard terminal for startup errors and verify its `--port` value. |
| ATEM disconnected | Check that the bridge is running in physical mode and is reachable by the dashboard on the configured bridge port. Check the ATEM IP, Ethernet connection, and whether ATEM Software Control can reach it. |
| Connected ATEM, empty Multiview | Check that the capture cable comes from **MULTI-VIEW** and that the selected OS video backend can see the capture device. Grant camera access in the OS and check the negotiated format in the status bar. |
| Wrong picture or cut destination | Compare the captured tile, saved source ID, and actual ATEM Preview tally in **Off** before arming. Recalibrate the presets if the ATEM Multiview layout changes. |
| Shot never qualifies | Read the camera's eligibility reason. Check its role, tracking and return zones, subject size, face requirements, motion, and exposure. For Wide, use person-only qualification when the face is too small. |
| Auto is paused | Read the status and decision log. Restore capture or control if it is stale, then select **Auto** and press **Resume Auto**. |
| Preset changes are missing after a restart | Start with the same `--settings` path and confirm you used **Save preset**. Relative paths resolve from the terminal's current directory. |

## Verify

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
npm --prefix control run build
```

To exercise the easy launcher, stop any instance using ports 8765 and 8766 and run `.venv/bin/python tests/launcher_smoke.py`. It downloads the runtimes in a temporary copy, checks the demo and replay with the bundled models, and opens live setup without connecting to hardware.

The optional browser smoke test starts its own simulator and dashboards on unused local ports. It verifies the four build stages in order.

```sh
.venv/bin/python -m pip install playwright==1.65.3
.venv/bin/python -m playwright install chromium
.venv/bin/python tests/dashboard_smoke.py
```

If Chrome is already installed on macOS, use it with `CHROME_EXECUTABLE='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' .venv/bin/python tests/dashboard_smoke.py` in place of the last two commands.

With a simulated ATEM on input 1 and the real-detector sample playback running, use the following to measure the start of the recording in Suggest mode. Run this against an isolated simulator. The probe changes director mode and finishes in Off.

```sh
.venv/bin/python tests/playback_probe.py --url http://127.0.0.1:8765 --duration 18 --wide-source 3
```

See the [off-air rehearsal checklist](REHEARSAL.md) and the [test report](TEST-REPORT.md).

## Local footage and models

The bundled demo is a derived five-view excerpt and timed crop sequence from [A Man Speaking on a Podium by Werner Pfennig](https://www.pexels.com/video/a-man-speaking-on-a-podium-6952135/), used under the [Pexels license](https://www.pexels.com/license/). To regenerate it, download the 1920 × 1080 source clip from the link below and run `.venv/bin/python demo/build.py /path/to/source.mp4` with FFmpeg installed. [Source clip](https://videos.pexels.com/video-files/6952135/6952135-hd_1920_1080_25fps.mp4)

The camera shake and seminar scenes use [Woman Presenting at a Business Conference by Pavel Danilyuk](https://www.pexels.com/video/woman-presenting-at-a-business-conference-8716585/). The lectern scene uses [Woman Talking in Front by Mikhail Nilov](https://www.pexels.com/video/woman-talking-in-front-8847879/). These scenes use different crops of the source recording for their simulated cameras. The camera shake is added to one tile during generation. To rebuild them, pass the downloaded clip and the corresponding `--scene stability`, `--scene seminar`, or `--scene lectern` to `demo/build.py`. [Pexels license](https://www.pexels.com/license/)

The bundled models are `models/yolox_nano.onnx` for person detection through OpenCV DNN and `models/yunet.onnx` for face detection through OpenCV FaceDetectorYN. Detection uses person boxes and face location and size to assess framing. The model license files are in `models/licenses/`. [YOLOX-Nano](https://github.com/Megvii-BaseDetection/YOLOX/tree/main/demo/ONNXRuntime) · [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet)

`director/video.py`, `director/detect.py`, and `director/bridge.py` define the interchangeable capture, detector, and control interfaces. `director/engine.py` handles decisions. `director/runtime.py` serializes switch requests and reconciles actual state.

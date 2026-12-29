# Pre-rehearsal test report · December 8, 2026

Verified on an Apple M4 Pro with Python 3.13.7, OpenCV 5.1, Node.js 25.8.1, and headless Chrome. The dashboard, bridge, models, and sample ran locally.

## Simulated ATEM and scripted observations

| Stage | Result | Evidence |
| --- | --- | --- |
| 1. Monitor and calibration | Pass | Five video canvases rendered. Program and Preview showed their assigned sources. In the dashboard, resized a tile, moved and resized a return zone, changed a camera name and input ID, and saved. Restarted the dashboard and verified the new mapping and geometry were loaded. |
| 2. Manual control | Pass | Preview selection left Program unchanged. CUT confirmed Preview as Program. Simulated AUTO transition, direct cut, and an external panel cut updated live tallies. The external cut started a manual hold. The bridge rejected a command with the wrong expected Program. |
| 3. Replay and Suggest | Pass | The scripted demo made one Stage Wide suggestion across the close-up exit and brief re-entry. Program stayed on input 1. The real-detector replay ran through the same dashboard pipeline, as recorded below. |
| 4. Armed Auto and presets | Pass | Auto cut close → wide → close exactly once in each direction. The brief re-entry left wide on Program. A separate timed run cut to a qualified alternate. The app started Off after restart. Preset creation, duplication, export, validated import, and invalid-import rejection passed. |
| Fault and operator recovery | Pass | Simulated capture stall, inference stall, ATEM disconnection, and an acknowledged command without Program confirmation each paused Auto with the right reason. Program held. Recovery required explicit re-arming. An unexpected Program change during a pending cut reset the transaction and started a manual hold. |
| Deterministic timing and eligibility | Pass | 21 pytest cases passed. The fake clock covered edge dwell, missing-subject grace, stable return, minimum timing and manual hold, fixed and random intervals, no eligible alternate, absent/undersized/misplaced/low-confidence face, loss of signal, and confirmation. Off and Suggest sent zero automatic commands. |

The optional Chrome test in `tests/dashboard_smoke.py` demonstrates the four stages in order. The dashboard also wrote an opt-in 1920 × 1080 diagnostic MP4 at 12 fps. FFprobe opened the completed 23.8-second file after shutdown.

## Real detectors on recorded Multiview

**Pass on the supplied sample.** Played the 1920 × 1080, 15 fps bundled recording through OpenCV with YOLOX-Nano and YuNet on CPU. The first 18 seconds included the close-up exit and brief re-entry. The wide crop was 480 × 270. Its calibrated tracking region excluded the audience and retained the speaker.

| Metric | Observed |
| --- | --- |
| Wide tile observations with person / face | 229 of 229 / 229 of 229 |
| Wide tile eligible after all checks | 215 of 229 observations |
| Median wide tile person / face height | 142 px / 34 px |
| Capture read age, median / p95 | 33 / 63 ms |
| Inference across all five tiles, median / p95 | 78 / 85 ms |
| Detection age at the dashboard probe, median / p95 | 134 / 171 ms |
| First edge status → Stage Wide suggestion | 5.87 s → 6.40 s into the clip |
| Program in Suggest | Remained on input 1 |

The wide tile had enough detail for person-only qualification in this sample. The proposal followed the observed edge by about 0.53 seconds, close to the 0.5-second configured dwell. At the proposed cut frame the speaker's face was already starting to clip on the right, so the cut looked slightly late for that particular move. For the stage walkthrough, move the exit line inward if the operator sees the same timing. The reported ages start when OpenCV reads a decoded frame. HDMI/SDI transport, capture-device buffering, ATEM command latency, and the actual stage lighting still need measurement.

## Physical ATEM Television Studio HD

**Read-only hardware check passed on December 9.** The bridge connected to the original ATEM Television Studio HD over the local network and reported protocol `131102` and a 1080p59.94 video standard. AVFoundation device 0, listed as Blackmagic Design, captured the 1920 × 1080 Multiview at about 60 frames per second. All eight labeled input positions matched the preset's Multiview layout. Program reported input 6 and Preview reported input 1. Input 4 showed the stage, input 2 showed a Hollyland linking screen, and the remaining inputs appeared black in the verification frame.

Auto was off during the initial check. The December 9 and 13 production logs later recorded confirmed framing and timed cuts and followed external Program changes. Confirm the installed firmware, transition support, Program audio, and physical disconnect recovery during the [off-air rehearsal](REHEARSAL.md).

## Shot quality and additional demos · December 9

- The 29-test suite passed with cases for background motion, a moving person on a fixed shot, low-detail backgrounds, headroom, and shake-based cutaways. The injected-shake recording was also processed with real detector observations. Framing protection chose wide at 4.67 s and returned to the preferred camera at 10.13 s in the sampled run. The Chrome simulator test confirmed the visible warning and both Program changes.
- The seminar recording showed the speaker going from well framed to the exit boundary on the close tile, while the wider views remained available through parts of the walk. The lectern recording flagged the deliberately tight Stage Right crop as having too little headroom at every sampled point.
- The shake threshold and headroom still need calibration on the actual cameras. These recordings simulate the Multiview tiles using crops of stock footage.

## ATEM Mini layouts

The four-input ATEM Mini Pro and Pro ISO preset and the eight-input Mini Extreme 10-view preset use HDMI source IDs starting at 1. The dashboard simulator checks preset selection and the corresponding camera tiles. Physical ATEM Mini capture, command confirmation, and transition checks are pending.

## Easy launcher · December 29, 2026

On macOS 15.8.3 (Apple silicon), the launcher downloaded Python 3.13.18 and Node.js 24.24.0 into a clean copy in a path containing spaces. With Homebrew and development tools removed from the search path, installation and the bridge build succeeded. All 51 pytest cases passed.

- **Demo** opened in Off with five current detection results. The browser handoff reached the dashboard. A second launch reported the occupied port and left the running instance alone.
- **Replay** reused the installation with downloads blocked by proxy settings and reported current detections from the sample recording.
- **Live setup** started in Off with no switcher address or capture device selected. No physical ATEM was contacted.
- **Shutdown** released both ports after each mode. Terminating the simulated bridge also stopped the dashboard.

Repeat with `tests/launcher_smoke.py` as described in the README. The Windows and Linux launch paths have not been run on those operating systems. The Python and Node.js checksums for all six OS and processor combinations were checked against the published release manifests.

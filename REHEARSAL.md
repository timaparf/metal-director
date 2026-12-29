# Off-air hardware rehearsal · Wednesday, December 9, 2026

Use the physical launch commands in the [README](README.md). Run on M/E 1 off-air or into a confidence monitor. Record **pass**, **fail**, or **not run** for each check.

| Setup | Actual value |
| --- | --- |
| Operator and rehearsal time | |
| ATEM product identifier and firmware shown in ATEM Setup | |
| Protocol and video mode reported by the bridge | |
| ATEM Software Control version and ATEM IP | |
| Multiview connector and capture device/driver | |
| Capture backend/index and observed resolution and fps | |
| Input IDs for Center Close, Stage Left, Stage Wide, Stage Right, and Room | |
| Preset name and path | |
| Recording permission and file path, if applicable | |

## 1. Capture and mapping

- [ ] Connect the available HDMI or SDI Multiview output and verify the capture device accepts its format. Confirm the entire Multiview and all five tiles display at the expected frame size and rate.
- [ ] Draw and map each crop to its real ATEM source ID. Toggle camera signals or verify one distinctive shot at a time. Map the Program and Preview composite rectangles if present. Save, restart the dashboard, and verify the mappings and Off mode.
- [ ] If rehearsal recording is permitted, launch the dashboard with `--record local/dec-09-multiview.mp4`, walk the complete test below, and stop cleanly. Open the recording and confirm that it contains the whole Multiview.

## 2. Control and audio with Auto Off

- [ ] Confirm the original Television Studio HD model and firmware in ATEM Setup. Record the bridge protocol separately. Put the computer and switcher on the same network and compare the dashboard Program and Preview indicators with the front panel and ATEM Software Control.
- [ ] Select a configured camera on Preview. Verify Program stays put. Press **CUT** and confirm the actual Program state matches. Test one direct-to-Program cut.
- [ ] Take a different source on the physical panel and make a Preview change in ATEM Software Control. Verify the dashboard follows each operation.
- [ ] Listen to the ATEM Program audio across the cuts. Confirm that the microphone stays live. If a camera input participates in audio-follow-video, check the audio routing in ATEM Software Control before continuing.
- [ ] Verify ATEM AUTO off-air in Software Control. If supported, restart the bridge with `ATEM_TRANSITION=verified`, then test the dashboard **Transition** button once and confirm the destination. If the command fails or is unavailable, restart with the default bridge command and verify the dashboard button is visibly disabled.

## 3. Framing under stage lighting

- [ ] Fit the close-up's tracking region around the speaker area. Exclude the audience, screens, and people offstage. Set Exit inside Tracking and Return inside Exit. Confirm correct camera roles and eligible shots.
- [ ] Walk toward each edge of the close-up, leave the shot, briefly re-enter, then return and stay. Confirm the wide shot covers the entire walking area. Use the overlays to inspect the speaker box and zones.
- [ ] Face the camera, then turn away. Verify the face requirement marks a tight shot ineligible when the face is absent, too small, or out of position. Verify the wide shot can qualify with person detection alone.
- [ ] Off-air, briefly move one camera and let it settle. Verify that sustained movement marks that camera ineligible while the other cameras stay available. Check that a moving speaker on a fixed camera does not routinely trigger the warning. Adjust the per-camera motion limit and headroom using the actual stage lighting and backgrounds.
- [ ] Disconnect a single camera input and verify it becomes ineligible. If its screen has a detailed loss slate, learn that screen and repeat the check.

## 4. Suggest mode

- [ ] Repeat the walk. Note the recommended camera, time, and reason. Verify Suggest makes no Program change. Compare suggested timing with the visible speaker movement and confirm it feels natural on the confidence monitor.
- [ ] Adjust zone margins, face limits, eligibility dwell, edge delay, or return delay on the actual tiles. Save the preset and repeat.

## 5. Armed Auto, off-air

- [ ] Start on the close-up and press **Resume Auto**. Verify close → wide → close. Hold wide past the brief re-entry and confirm a stable return after the configured delay.
- [ ] Keep **Sermon timer** off for the framing test. Then enable it for the timed test. Verify a cut to a qualified alternate and that the destination remains on Program for its intended shot. With no alternates eligible, verify the timer expires, Program holds, and the log shows the reason. Turn off the sermon timer after testing.
- [ ] Cut from the physical panel while Auto is armed. Verify that the dashboard follows immediately and holds the operator's shot for the configured manual hold. Test **Pause Auto** and **Resume Auto**.
- [ ] Disconnect capture while Auto is armed. Confirm the app reports stale capture or unusable video and Program holds. Restore capture and verify Auto remains paused until re-armed.
- [ ] Disconnect Ethernet control while Auto is armed. Confirm the app reports loss and Program holds at the ATEM. Reconnect and verify actual buses synchronize and Auto remains paused until re-armed. Record time to detect link loss.
- [ ] Record the relevant pass/fail, expected and observed behavior, firmware, capture format, and tuning changes below.

| Check | Result | Observed behavior or tuning |
| --- | --- | --- |
| Live capture and all five mappings | | |
| Manual cut confirmed and external changes followed | | |
| Continuous microphone audio | | |
| Dashboard transition | | |
| Framing, wide coverage, and face requirements | | |
| Suggest timing and recommendation | | |
| Armed Auto fallback, return, variety, and no eligible alternate | | |
| Manual hold, pause, and resume | | |
| Capture and control loss, recovery, and re-arm | | |
| Recording saved, if permitted | | |

If time is short, prioritize live Multiview capture, five input mappings, one confirmed manual cut with audio monitored, and an approved recording for offline tuning. Keep automation off-air until the full Auto rehearsal passes.

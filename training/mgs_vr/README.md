# VR Missions as the practice ground

The idea is Curtis's (2026-12-22): bots get good at games by practising a lot and across many titles, and Metal Gear
Solid already ships its own simulator, the VR training program. Short stages, one clear goal each, instant judgement.
So the bot practises there first, easy stages before hard ones, and carries what it learned into the main game.

This is an added track. It changes no stage, order or locked rule in `engineering/RND_PLAN.md`: input is still only the
virtual controller through the Governor, a version is still only promoted on attempts it never trained on, and NitroGen
stays deferred.

Evidence today: the loop, the learner and the checks are VERIFIED on drawn stand-in rooms (SYNTHETIC, cloud Linux).
Nothing here has touched the VR program, the speed tool, a controller or Windows. The stage list is DOCUMENTED.

## What is here

| File | What it does |
|---|---|
| `stages.json`, `catalogue.py` | The 300 stages in 45 groups: goal, what ends it, weapon, time limit, the skill, which boss it prepares for, source. In training order |
| `rewards.json`, `rewards.py` | Points per event, with changes per mode. Edit the numbers in the JSON; nothing else knows them |
| `env.py` | The shape every practice ground has. A stand-in room, the VR program or another game plugs in here |
| `practice.py` | Pick a stage, reset, observe, act, score, end. The ladder that moves up when a rung is learned |
| `senses.py`, `learner.py` | What the learner looks at, and the small network that scores a move |
| `standin.py`, `baselines.py`, `experiment.py` | The drawn rooms, players that learn nothing, and the measurement |
| `safety.py`, `speed.py`, `promote.py` | When practice must not run, running faster and proving it is still the same game, and promotion at normal speed |
| `probe.py` | Reads the VR program's file: hash, 32-bit or not, which clocks it uses |

```
python -m training.mgs_vr.catalogue
python -m training.mgs_vr.experiment show pair:5
python -m training.mgs_vr.experiment table training/mgs_vr/results/standin-2026-12-22.jsonl
```

## The stages

Konami's manual gives 60 Sneaking, 80 Weapon, 80 Advanced and 80 Special stages. Sub-modes and endings come from a
TASVideos write-up of the PS1 disc and a GameFAQs guide. On the PlayStation, Advanced and Special open up as you clear
the earlier modes; Wikipedia says the 2000 Windows program has all 300 open from the start. No source found gives maps,
guard counts, ammo or par times stage by stage, so those are listed as unknown and get filled in on the MSI. Counting
"VR Mission" as ten stages is an inference: it is what makes Special add up to 80.

Order: walk unseen, then take guards out unseen, then each weapon on targets, then each weapon on guards, then the odd
ones. Ninja and Mystery teach the main game nothing and come last or not at all.

## How learning crosses games

The learner never sees "Metal Gear Solid". For each move it could make it sees a short row: does this take me nearer
the goal, is there a wall, is that spot inside a view cone now, in one step, in three. That row is built from the same
`WorldState` the live tools already read in the main game. Any ground that can fill it can use the same weights: a VR
stage, the Dock, or another stealth game. What does not carry: aiming, menus, and anything with no guards or goal.

Missing for a real game: the free distance in each direction. The live reader does not know walls. It has to come from
the radar picture (`agent-eval/live/radar_map.py`) or from bumping into them.

## Measured on the stand-in (SYNTHETIC)

Clear rate on 200 rooms of each kind that were never trained on. Mean of 5 separate runs, lowest and highest behind it.
Rows for every run: `results/standin-2026-12-22.jsonl`.

| Room | Random | Straight at the goal | Careful rule | Learner before | Learner after |
|---|---|---|---|---|---|
| No guard | 0% | 89% | 89% | 6% (0 to 28) | 85% (80 to 90) |
| One guard who turns | 0% | 40% | 53% | 3% (0 to 9) | 87% (84 to 90) |
| One guard on patrol | 0% | 36% | 50% | 2% (0 to 8) | 79% (78 to 81) |
| Two patrols | 0% | 20% | 30% | 2% (0 to 6) | 47% (44 to 51) |

The careful rule is the bar that counts: walk at the goal and never step where a cone is or is about to be. The learner
beats it wherever there is a guard. With no guard it is slightly worse than just walking at the goal. Two patrols are
still lost more often than won, though every room can be won.

Each run was 2,000 attempts: 4.2 hours of game time at normal speed before counting restarts, about 7 hours with
5-second restarts. That is a real price, and the reason speed and restart time matter.

**Does practice on easy stages carry over?** Curtis's claim, tested: two learners get the same attempts on two-patrol
rooms, one of them after 750 attempts on easier rooms only. Mean of 5 runs, same 200 unseen rooms.

| Attempts on two patrols | 0 | 100 | 200 | 400 | 800 |
|---|---|---|---|---|---|
| Started from nothing | 2% | 36% | 41% | 42% | 44% |
| Practised easier rooms first | 45% | 47% | 46% | 45% | 46% |

Yes, as a head start: it played the harder kind as well on its first try as the other did after 800 attempts. It did
not end up better, and the 750 easy attempts were not free. This carries between kinds of room, not between games; that
is still untested.

This proves the loop, not the game. The rooms are drawn, the cone is shorter than the game's, guards never hear, chase
or react, and every reading is perfect.

## Can it be sped up?

Yes, probably, and the VR program itself comes first. How far is not known until it is measured on the MSI.

**1. The VR program with a speed tool.** Pick: OpenSpeedy.

| Tool | Scales one program's clock | 32-bit | From a script | Source and license | Watch out |
|---|---|---|---|---|---|
| OpenSpeedy | yes, attached by process number | yes | yes: its bridge program takes plain commands over a pipe | open, GPL-3.0 | Its page carries a VPN advert, unrelated to the tool; unsigned builds can set off antivirus |
| Cheat Engine | yes (speedhack) | yes | yes, in Lua | code is public, license listed as proprietary | the installer is known to bundle unwanted programs |
| DxWnd | yes (time stretch), and can force a window | yes | not documented | license not stated on its page | beta; the fallback if a window mode is needed too |

OpenSpeedy hooks the Windows clock calls (timeGetTime, GetTickCount, QueryPerformanceCounter, Sleep, waits). Three
things can still hold the game back: a clock call it does not hook (`probe.py` lists them), waiting for the screen's
refresh, and the processor. Its speed is one number for every program it is attached to, so all copies run at one speed.
`speed.py` starts only the bridge, never OpenSpeedy's own window, and sets the speed back to 1, detaches and closes it
on the way out, also after an error.

Speeding up too much breaks the game's physics, as Curtis said and OpenSpeedy's own page warns. Two rules:

- Training stays below the fastest speed at which one recorded run still ends the same way as at normal speed: same
  result, same guard positions, same distances, no decision that ran late. `find_ceiling()` tries 2, 4 and 8 times,
  trains at three quarters of the fastest match, and checks that speed too. If the run does not even repeat at normal
  speed, it says so and the answer is 1.
- A version only counts as better if it is better at normal speed. `promote()` sets the speed to 1 before it judges.

The learner acts per game frame, not per second. At 4 times speed a 6-frame decision lasts 50 ms instead of 200, so
reading the state, deciding and sending all have to fit in that. Decisions that overrun are counted, and an attempt with
more than one in ten is thrown out.

**2. Several copies side by side.** Multiplies with speed, so worth more than either alone. Unknown: whether the program
allows a second copy, and whether each copy can be given its own virtual pad. A program from 2000 may simply read the
first controller, and then every copy would do the same thing.

**3. "Headless".** A Direct3D game from 2000 needs a window and a graphics device, so the plan is a small, muted window
at the side, not none. Unknown: whether the VR program keeps running when it is not in front. Many games of that age
stop. If it does stop, one copy in front is the limit.

**4. A PS1 copy in an emulator.** Only from Curtis's own disc. Save states would make a reset instant, which nothing
above does. Stable-Retro does not list PlayStation; a research project called PSXLE wraps an older PS1 emulator with
save states and memory reading. More work, other memory addresses, and a disc to dump first. Second choice.

### Attempts an hour

Nobody has measured it. These are ESTIMATES from `per_hour()`, for attempts of 10 to 30 seconds and restarts of 3 to 8
seconds that do not get faster:

| | One copy | Two copies |
|---|---|---|
| Normal speed | 95 to 280 | 190 to 550 |
| 3 times | 200 to 570 | 400 to 1,140 |
| 6 times | 280 to 770 | 550 to 1,540 |

Above about 3 times the restart is most of the wait, so a fast restart matters more than more speed.

## The safety check

The speed tool changes a running game, so it may touch exactly one file: `mgsvr.exe` with the hash that was checked.
Practice refuses to start when Rocket League, an anti-cheat, or another speed tool is running, or when Windows will not
say what is running. While practising it looks again every two seconds and stops, which closes the tool. Never open an
online game while practice runs.

## The MSI session

Attended, one session, 45 minutes. Stop at the first step that fails and write down what it said.

Before: MGS and VR closed, `SavedGames` copied to a dated folder outside the repository. Close Rocket League and Epic.

1. **Is it there?** Look for `mgsvr.exe` in the GOG game folder. GOG users start it from Galaxy, Customize, Additional
   executables, or by running that file. Then `python -m training.mgs_vr.probe "<folder>/mgsvr.exe"`. Keep the output:
   the hash pins every later step. **Done 2026-12-30, see "What the MSI showed".**
2. **Does it run and is it all open?** Start it. Are Advanced and Special selectable? Note the menu path to Sneaking, No
   weapon, Practice, stage 1.
3. **Does it read the virtual pad?** Through the Governor, one press at a time: move, crouch, pause.
4. **How does a stage restart?** After being seen, after dying and from the pause menu: which presses, and how many
   seconds until Snake can move. Ten times each, with a stopwatch in the recording. This number decides everything.
5. **Can its state be read?** `game-packs/mgs1/telemetry-profile.json` belongs to the main game's file and the reader
   refuses any other hash, which is right. Search for stage, position, life and alert in this program the way they were
   found before (`agent-eval/live/memscan.py`, read-only), check each against the picture, and write a separate profile
   for this hash. If position or guards cannot be found, use the radar picture.
6. **Attempts an hour at normal speed.** Twenty attempts at stage 1 with the careful rule from `baselines.py`, no learning.
7. **When it is not in front.** Click another window. Does it keep moving, does the sound stop, does the pad still work?
   Then start a second copy.
8. **Speed.** OpenSpeedy 3.5.1 is installed (2026-12-30) and has never been started. Record one clear of stage 1, then
   run `find_ceiling()` at 2, 4 and 8. Report the table.
9. **First practice.** Sneaking, No weapon, Practice, stages 1 to 12, one hour, stages 13 to 15 never trained on. Judge at
   normal speed on 13 to 15 before and after.

What has to be written for that: a ground for the VR program (the methods in `env.py`), with its reset from step 4 and
its reader from step 5. It is not written now because both would be guesses.

### What the MSI showed (2026-12-30)

The VR program's file, read by `probe.py` without starting it. The game folder was the same before and after.

| | |
|---|---|
| File | `mgsvr.exe`, 2,940,928 bytes, 32-bit |
| SHA-256 | `6037d40def319ef19470a5bd52fc29c4bd996ebb3bcf12aed44d1bd7c7c9a3e3`, the same in Æther's own copies |
| Clock calls | GetSystemTimeAsFileTime, QueryPerformanceCounter, Sleep, WaitForSingleObject, timeGetTime. OpenSpeedy hooks all five |
| Screen, sound, controller | ddraw, dsound, dinput |
| Second copy | it calls FindWindowA, which programs of that age often use to refuse one. Step 7 settles it |

The probe sees only what the file asks Windows for by name. A clock it looks up while running would not show, so step 8
still decides whether the speed changes at all.

OpenSpeedy 3.5.1 was installed for one user from the publisher's release through winget. Installer SHA-256
`BB1BC1284531E01AE61993170ACC0EC251BE2E2CAC63352DA911F8A2792BEB97`, `bridge32.exe` SHA-256
`97D0F57A4A0CC33681016481850DE8BBBB8D07C007D4E29461EFBDC80FF8BFCA`. Nothing of it was running and nothing starts with
Windows. winget already offers 3.6.1: stay on 3.5.1 until the speed test has run. `speed.py` follows the bridge commands
in the source at commit 3d0b948, and has not been tried against this build.

## Sources

- Konami, VR Missions online manual, training modes: https://metalgear.konami.net/manual/mc1/mgs1_vr_missions/pc/en/page09.html
- TASVideos submission 4130, all missions on the PS1 disc: https://tasvideos.org/4130S
- GameFAQs guide 10246: https://gamefaqs.gamespot.com/ps/197911-metal-gear-solid-vr-missions/faqs/10246
- Wikipedia, Metal Gear Solid (1998), Windows port: https://en.wikipedia.org/wiki/Metal_Gear_Solid_(1998_video_game)
- GOG forum, starting VR Missions: https://gog.com/forum/metal_gear_series/how_to_access_vr_missions_in_mgs1
- OpenSpeedy, source read at commit 3d0b948: https://github.com/game1024/OpenSpeedy
- Cheat Engine: https://en.wikipedia.org/wiki/Cheat_Engine
- DxWnd: https://sourceforge.net/projects/dxwnd/
- Stable-Retro's system list: https://pypi.org/project/stable-retro/
- PSXLE: https://arxiv.org/pdf/1912.06101

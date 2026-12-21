# Metal Gear Solid (1998) gameplay video catalogue

Catalogue for the imitation-learning dataset, built 2026-12-14 from public listings. No video was downloaded.
Data: `engineering/mgs1-video-catalogue.csv` (one row per video link).

## What is in it

- 2,505 video links: 2,497 from speedrun.com verified runs (2,400 runs, newest first; the listing has older runs
  beyond that, not fetched), 2 TASVideos movies, 6 YouTube walkthrough or tutorial videos found by search.
- 1,908 links cover the Dock to the Heliport. Every full-game category starts there, so the stretch is the first
  few minutes of each run; the listings give no exact timestamp. Boss and VR level runs do not cover it.
- Build match: speedrun.com's "Played On: PC (2000)" is the build GOG sells, so `gog_build_match=yes` (1,329 links,
  1,034 of them full-game runs). "PC (2023) & Console" is the Master Collection and console releases; emulator runs
  are PS1.
- Hosts: YouTube (1,979), Twitch (518). Twitch past broadcasts expire, so many Twitch links may be dead.
- Video length and resolution are not in the listings; the CSV says "not given". `run_time` is the run's timed
  length.

## Best for the Dock to the Heliport

1. Big Boss rank runs on the PC (2000) build, Extreme: the rank allows few alerts, so the Dock is played close to
   stealth. Fastest: NickRPGreen 0:36:28 (https://youtu.be/X90QvBhs5FE), MetalGlennSolid 0:36:55
   (https://youtu.be/EIXe3aXKjaA). Filter the CSV on `rank=Big Boss` for the rest.
2. No-alert walkthrough on Extreme, 4K (https://www.youtube.com/watch?v=2Ih_9vjyc70): the target behaviour; build
   not stated.
3. PC Dock speedrun tutorial (https://www.youtube.com/watch?v=hJsBzcVyHyM): the whole video is the Dock on PC, with
   difficulty variants. It farms alerts on purpose, so use it for map and control timing, not for stealth.
4. Top PC (2000) Any% runs (for example JN_sc2 0:28:46, https://www.youtube.com/watch?v=jEWzFEIYRHQ): fastest
   movement, Very Easy, alerts taken freely; useful for movement only.
5. TAS (https://tasvideos.org/1004G, video https://www.youtube.com/watch?v=edP5n7QA3a4): PS1; its input file can
   be replayed frame by frame in an emulator, which gives exact actions with no labelling.

Speedrun behaviour differs from careful stealth (deliberate alerts, damage boosts, skips). For imitation, weight
Big Boss and no-alert runs highest and treat Any% as movement data.

## How a vision model would take them in

- Speed: the model does not watch in real time. Frames are decoded offline and processed as fast as the GPU allows;
  "watching fast" means sampling.
- Sampling: the game draws about 30 frames a second. Keep every frame around the Dock (about 3 to 5 minutes per
  run) and 2 to 5 frames a second elsewhere. Cut the Dock span with the existing screen classifier (start when the
  Dock is first playable, end on the first Heliport frame).
- Normalise: crop overlays and timers, fit the game area to 4:3, tag the build from `played_on`.
- Actions (VPT, https://arxiv.org/abs/2206.11795): videos carry no controller data. Train a small inverse-dynamics
  model on the owner's own recorded runs, where the console logs frames and inputs together, then use it to label
  the public videos with the inputs that most likely produced each frame change. Behaviour cloning then trains on
  those labels. The TAS input file is ground truth for one route.
- The existing tools fit this: `agent-eval/live/footage.py` and `labelling.py` (frame sheets, labels) and the
  referee in `engineering/RND_PLAN.md` to score whatever the cloned policy does.

## Licensing and terms

- The videos belong to their uploaders; the game footage is Konami's. The catalogue stores only public links and
  listing data.
- YouTube's and Twitch's terms do not allow downloading video except through features they provide or with
  permission from the rights holder. Before any download: use a permitted route, ask the runners (many speedrunners
  agree for research), or work only from the owner's own recordings and the TAS input file.
- Whatever is used stays in the local footage cache and is never committed, as the repository already requires.

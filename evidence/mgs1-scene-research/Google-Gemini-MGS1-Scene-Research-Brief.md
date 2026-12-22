# Google/Gemini research brief: original PC Metal Gear Solid campaign

Research the supplied queue, one batch at a time, using web search with direct citations. Return UTF-8 JSONL, one object per requested visit ID, no Markdown fences. Do not omit revisits. The target is offline MGS1 original Windows PC Integral/GOG build, Normal, Glitchless. Cite other editions only as comparison. Put Easy, Any%, OOB, altered game timing and other variants in separate reference notes, never baseline steps. Do not claim source footage was viewed if only a title, description or chapter listing was accessible. No raw addresses, OS keys/macros, automated game input, game files or save modification.

Required shape per row:
{
  "schema": "aether.mgs1.visit-research.v1",
  "visit_id": "exact supplied ID",
  "stage_id": "exact supplied ID",
  "status": "reference_only",
  "entry": [{"fact":"provider.fact_id","expected":true,"cue":"what is visibly present","locate":"viewport/HUD/radar region and stable landmark","counterexample":"look-alike not sufficient","sources":["s1"]}],
  "prerequisites": [{"fact":"provider.fact_id","expected":true,"cue":"inventory/story/alert evidence", "sources":["s1"]}],
  "paths": [{"id":"route-branch-id","to_visit":"exact supplied visit or null","availability_cues":[],"category":"glitchless","steps":[{"objective":"semantic objective, not OS input","verb":"MOVE|INTERACT|WAIT|EQUIP|COMBAT_SKILL|OBSERVE|RECOVER","landmark":"observable anchor","exit_cue":"what changes after the action","sources":["s1"]}],"exclusion_conditions":[]}],
  "hazards":[{"kind":"guard/searchlight/camera/fall/boss/hazard","visible_cue":"observable","safe_release_cue":"what must change","sources":["s1"]}],
  "waits":[{"reason":"why wait","release_cue":"fresh evidence","abort_cues":["alert","cue lost"],"hard_cap_ms":null,"timeout_recovery":"neutral stop or observable checkpoint; no invented reset","sources":["s1"]}],
  "exit": [{"to_visit":"exact supplied visit or null","fact":"provider.fact_id","cue":"positive playable state or results proof","counterexample":"fade, menu, prior room, cutscene or mistaken HUD cue","sources":["s1"]}],
  "recovery": [{"failure":"observable failure","first_action":"bounded semantic response","reacquire_cue":"proof of route or checkpoint identity","sources":["s1"]}],
  "fixtures": {"positive":[],"negative":[],"local_capture_needed":[]},
  "sources":[{"id":"s1","url":"https://direct-source","locator":"page/chapter or exact checked video timestamp","build":"original-PC|other|unknown","difficulty":"normal|other|unknown","basis":"read_text|watched_footage|metadata_only","supports":["specific claims"]}],
  "variant_notes":[],
  "unresolved":[]
}

Keep source IDs local to each row. Cite at the claim level, paraphrase in your own words, and distinguish observed footage, written claims, and inference. Unavailable fields become null or [], with a reason under unresolved. Do not guess map coordinates, frame counts, guard timing, input acknowledgement, render fingerprints, or button bindings. Only set a timing number if measured for the declared build with a stated method. A visual cue description isn't a working detector.

For reused rooms, explain why this visit differs (entry direction/floor, preceding event, inventory, PAL temperature, story choice, or exit). Include both Heliport duct branches and label their Tank Hangar entry differences as candidates until confirmed. For bosses, include phase starts, vulnerability windows, resource checkpoints, defeat and regain-control cues. For menus and story, separate playable, Codec, cutscene, inventory and results. For every hazard wait, provide an observable release, abort and timeout recovery; never "wait until safe" without evidence. For terminal output, identify result screen vs credits/menu and list statistics actually visible on this build.

Research is complete only when every queued visit gets one row, all claims are traceable, all gaps are explicit, and positive/negative replay fixtures have been specified. Gameplay readiness is a separate gate: verify those fixtures locally and reproduce transitions with the Governor. Keep planner-only, NitroGen-assisted and Pixel2Play-assisted A/B comparisons on identical observations and deadlines. No model may directly emit inputs, renew a wait or confirm success.

Source starting points:
- Original PC walkthrough (contemporary): https://download.gamestar.de/public/32100/32150/01_2001_tipps_metalgearsolid.pdf
- PC room-specific runner guides: https://www.speedrun.com/mgs1/guides/vp5fe
- Runner's declared PC/GOG Normal full run: https://www.speedrun.com/mgs1/runs/y8v8nrwz (Any%; compare only normal progression, VOD availability unknown).
- Konami related-edition manual: https://metalgear.konami.net/manual/mc1/mgs1_integral/pc/en/page20.html (cross-edition only).
- NickRPGreen PC Any% full video: https://www.youtube.com/watch?v=rcGCeNjoT2Y (variant footage, chapters are not proof).

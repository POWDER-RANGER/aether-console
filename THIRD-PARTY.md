# Third-party components and licenses

Æther's own code and documents are under the MIT license (`LICENSE`). The components below keep their own licenses. None of them is copied into this repository unless the table says so.

| Component | License | In this repository | How Æther uses it |
| --- | --- | --- | --- |
| Big Shoulders Display (subset) | SIL Open Font License 1.1 | Yes: `interfaces/shared/design/fonts/` with `OFL.txt` | Display typeface |
| NitroGen (code and model weights) | NVIDIA License: **non-commercial research use only**; excludes military, surveillance, nuclear and biometric purposes | **No.** Installed separately; weights are never committed | A separate server process PR-REX talks to over a local socket. Anyone running PR-REX with NitroGen is bound by NitroGen's license, so that configuration is research-only |
| PyBoy 2.9.1 | GNU LGPL 3.0 | No. Optional: `pip install pyboy` (extra `retro`) | Game Boy emulator for the Retro arcade shelf, used unmodified as a library |
| PySDL2 0.9.17, pysdl2-dll 2.32.10 with SDL 2 | Public domain or zlib; MPL 2.0 for the packaging; zlib for SDL 2 itself | No. Installed with PyBoy | Window, controller and sound of a retro game |
| Libbet and the Magic Floor, by Damian Yerrick | zlib | **No.** Downloaded only when the player presses its button | Retro arcade shelf |
| Tobu Tobu Girl, by Tangram Games | MIT for the code, CC BY 4.0 for art, sound and music | **No.** Same | Retro arcade shelf |
| Carazu, by Martin Holtkamp | GNU GPL 3.0 | **No.** Same | Retro arcade shelf |

The MIT license covers only the code written for Æther. It does not relax any third-party license. A backend added later is listed here with its license before it is used.

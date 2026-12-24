# How the iAquaLink web portal talks to an AquaLink RS

Worked out from the portal's own public web page, and checked against one AquaLink RS in December 2026. Unofficial: it can
change at any time. `T` is the sign-in token. Commands are button presses, so what a number does depends on the screen.

- Login `POST https://prod.zodiac-io.com/users/v1/login` {api_key, email, password} gives `userPoolOAuth.IdToken` = T.
- `GET https://prm.iaqualink.net/v2/userId`, then `GET /v2/users/{session_user_id}/locations`, both `Authorization: Bearer T`;
  take `touchLink` from the `locations[]` entry with `device_type` "iaqua" (ask which, if several).
- `GET /v2/webtouch/init?actionID={touchLink}`, `Authorization: T` (no Bearer), Origin/Referer `https://webtouch.iaqualink.net`
  -> `serverConnection`, `actionIdMasterStart`, `actionIdMasterId`, `actionIdMasterSTB`.
- `GET serverConnection` is an endless stream of `<script ...>parent.printNL('CODE','a||b||c')</script>`.
  MUST send `accept-encoding: identity`; otherwise updates arrive about 11 s late (0.4 s with it).
- `POST /v2/webtouch/command`, JSON strings `{actionID, command, dt}`. Send command 1 with the Start id once, then use the Id id.
  Typed numbers: the STB id, `command:"128"`, `text:"1750"`.
- Codes: `23` = new screen number (clears old items). `24` = `index||state||icon||line1||line2`, pressed with command 17+index.
  `25` = `index||text`. `26` = list row `0||row||tab-separated text`. `28` = clock (ignore).

| Screen | Commands and data |
|---|---|
| any | 1 Home, 2 Menu, 6 Status |
| 1 Home | 24/0 Filter Pump (17), 24/4 Waterfall (21); state 0 = off. These are toggles |
| 15 Menu | 21 System Setup |
| 20 System Setup | 24/0 VSP Setup (17) |
| 42 Status | code 25 lines: "FREEZE PROTECT", pump names, RPM, Watts |
| 45 VSP Setup | 24/4..7 application of pumps 1..4; 41 Save; **42 Restore Speed Defaults, forbidden**; 43 Speed Setup |
| 46 pump list | rows 18..21 select pumps 1..4; code 40 = highlight; 17 Next |
| 47 speed list | 24/8 = slot 1 RPM (press 25); 24/24 = "Pump: N" / "Selected"; 42 Freeze Protect Spd; 43 Back; 44 Save (goes to 45) |
| 70 Set RPM | 25/1 = current value; send text to enter it, returns to 47 |

- Status (42) example lines: `*** FREEZE PROTECT ***`, `Filter Pump`, `Jandy ePUMP 1`, `RPM: 1750` or `*** Priming ***`, `Watts: 300`, `(Offline)`.
- Timing seen: a pump lists at once, draws power after 20-40 s, reaches its set speed after 70-80 s.

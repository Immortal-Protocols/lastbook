# A defibrillator (AED) layer: why it is not shipped, and what was measured

[Risdon8's region builders](https://github.com/Immortal-Protocols/lastbook/pull/555) make it possible to build a map set
for a place outside the United States, so a layer of public defibrillators looks like a small addition. This note records
the measurement that decides against it for now, so the next person does not have to repeat it, and says what would
change the answer.

Nothing here is a change to the app: there is no AED class in `tools/build_map.py`, no layer in `web/map.js`, and no
code anywhere that reads a defibrillator. The proposal and its discussion are in
[#564](https://github.com/Immortal-Protocols/lastbook/issues/564).

## What was measured

Greater London, from Geofabrik's `greater-london-latest.osm.pbf` (extract cut **2026-11-28T21:20:38Z**), counted with
pyosmium on 29 November 2026. Every object tagged `emergency=defibrillator` in that extract: **655**.

| What the data says | Entries | Share |
|---|---|---|
| `access` **not recorded at all** | **338** | **52%** |
| `access=yes` | 247 | 38% |
| `access=customers`, `permissive`, `permit`, `private` | 33, 27, 2, 8 | 11% |
| `opening_hours` recorded | **93** | **14%** |
| Any check or survey date (`check_date` 147, `survey:date` 37) | **184** | **28%** |
| `defibrillator:location` free text ("reception, by the main door") | 484 | 74% |
| `operator` recorded | 97 | 15% |
| `indoor` yes / no / not recorded | 292 / 314 / 49 | — |
| **Public access, hours and a check date, all three** | **28** | **4.3%** |
| **None of the three** | **297** | **45%** |

Nationwide the count is larger and the proportions are a different measurement: the United Kingdom extract holds 23,489
`emergency=defibrillator` objects (Geofabrik's UK taginfo instance, data to 2026-11-28). The GB-wide shares of `access`,
`opening_hours` and check dates have **not** been measured — only London's have.

## Why it stays out of the live emergency map

One entry in twenty says someone may be able to get in, at these hours, on this date. A pin that only says "a
defibrillator is here" is read as somewhere to go in the worst ten minutes of someone's life, and half the entries cannot
even say whether the cabinet is on the public side of a door. A stale or restricted pin is worse than no pin, because it
spends time that cannot be got back.

So no AED layer is proposed for the emergency path. If one is ever added it should be a **preparation** feature — "before
you need it, this is where the nearest mapped ones are and how much is known about each" — and the pin has to carry the
uncertainty itself, not just a colour.

## The states, and the words for them

If a layer is built later, these are the four states the data supports, named for what is *recorded* rather than for what
is *true*, so no state can be read as a promise that the cabinet is still there:

| State | Means | In the mock |
|---|---|---|
| **Access and hours recorded** | `access` is public and `opening_hours` is present; a check date may also be present | solid pin, `A+H` |
| **Access recorded, hours unknown** | `access` says public, but nothing says when it is open | amber pin, `A` |
| **Listed only** | no `access` tag at all — half of London | dashed pin, `?` |
| **Restricted** | `customers`, `permit` or `private` | outlined pin, `!` |

A [fictional-places mock](https://github.com/Immortal-Protocols/lastbook/issues/564#issuecomment-7273277570) shows those
four states carried by a letter in the pin, a shape, and the same words in a list beside the map, with the snapshot date in
the header — so the state does not depend on colour, and each pin carries an `aria-label` with the same sentence.

## The national register is not usable for this

The Circuit, run by the British Heart Foundation with the ambulance services, is the national defibrillator register, and
its download page ([bhf.org.uk/defibdata](https://www.bhf.org.uk/defibdata), opened 30 November 2026) says:

> This data is not to be used for commercial and/or marketing purposes. This is an essential condition of the use of any
> download. **This data is not to be used by any party for the creation of an app or other service without our express
> prior written consent.**

> This data is not intended for use in an emergency. If you witness a cardiac arrest, you should call 999 immediately and
> the ambulance service can provide yo[u…]

That excludes both things a Lastbook layer would be — an app, and emergency use — without prior written consent, which
nobody has sought. So OpenStreetMap is the only source this note measures, and it is a volunteer survey, not a register:
it records what someone mapped, not what an ambulance service would send you to.

## What would change the answer

- **A measured GB-wide share**, not just London's, of entries with `access`, `opening_hours` and a check date together.
  If it were, say, four in five, the emergency argument would weaken considerably.
- **A dated, redistributable feed** from an ambulance service or The Circuit under written terms, with a freshness date
  per entry.
- **A preparation-only surface** in the app, where a missing or stale pin costs nothing at the time.

Until one of those exists, this stays a gap rather than a layer.

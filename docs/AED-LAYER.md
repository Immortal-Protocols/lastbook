# A defibrillator (AED) layer: why it is not shipped, and what was measured

[Risdon8's region builders](https://github.com/Immortal-Protocols/lastbook/pull/555) make it possible to build a map set
for a place outside the United States, so a layer of public defibrillators looks like a small addition. This note records
the measurement that decides against it for now, so the next person does not have to repeat it, and says what would
change the answer.

This note is the whole record: it is repository documentation, and nothing about it appears in the app. There is no AED
class in `tools/build_map.py`, no layer in `web/map.js`, no code anywhere that reads a defibrillator, and no line about it
in `content/gaps.json` — the First Aid guide's "Not in this library" panel is for missing readings, not for map research. The proposal and its discussion are in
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

"Public access" here means one record, not a judgement: a node tagged `access=yes` or `access=permissive`, **and**
carrying an `opening_hours` value, **and** carrying a `check_date` or a `survey:date`. That is what the 28 are: records
with all three fields present. 338 records carry no `access` tag at all, so for those the question of whether the cabinet
is behind a locked door has no answer in the data either way.

### Nationwide, the same measurement

The whole United Kingdom, from Geofabrik's `united-kingdom-latest.osm.pbf` (extract cut **2026-11-30T21:26:17Z**),
counted the same way on 1 December 2026: **23,490** objects. Two independent counts agree: this pyosmium pass over the
full 2.2 GB extract (225 s), and count-only Overpass queries against the same data. Both give 23,490 in total and 4,498
for public access with hours. On dates, Overpass asked for the two fields separately: 671 entries with public access,
hours and a `check_date`, and 1,134 with public access, hours and a `survey:date`, which sum to 1,805. Thirty-three
entries carry both fields, so the exact figure from the pyosmium pass is **1,772** — 1,805 less those 33, not a
different measurement.

| What the data says | Entries | Share |
|---|---|---|
| `access` **not recorded at all** | 10,614 | 45% |
| `access=yes` | 11,977 | 51% |
| `access=permissive` | 262 | 1.1% |
| other recorded values: `customers` 362, `private` 187, `code` 20, `no` 18, `permit` 16, `unknown` 14, `restricted` 13, `emergency` 2, `employees` 2, `destination`/`fixme`/`staff` 1 each | 637 | 2.7% |
| **public access** = the `yes` and `permissive` rows added together (derived, not a separate category) | **12,239** | **52%** |
| `opening_hours` recorded | 5,250 | 22% (4,498 with public access alone) |
| `check_date` 1,896 / `survey:date` 1,743 / either | 3,587 | 15% |
| **Public access, hours and a check date, all three — United Kingdom** | **1,772** | **7.5%** |
| **None of the three** | **9,764** | **42%** |

The access rows are disjoint and add up: 10,614 + 11,977 + 262 + 637 = 23,490. `public access` is not a fifth category
but the `yes` and `permissive` rows added together (11,977 + 262 = 12,239), shown once and never added on top.

### How old those dates are

A date on an entry says a check happened once; it does not say when. Read the same extract again and take each entry's
most recent `check_date`, `survey:date` or `last_checked` (3,580 dates parse; 7 do not, for example `22:08:2023` and two
entries dated `2043`), measured against 1 December 2026:

| Age of the most recent date | Entries | Share of the dated |
|---|---|---|
| Under 1 year | 690 | 19% |
| 1–2 years | 668 | 19% |
| 2–5 years | 2,045 | 57% |
| Over 5 years | 177 | 5% |
| **Older than 2 years** | **2,222** | **62%** |

By year, the dated entries peak in 2024 (1,007) and 2023 (874), with 669 so far in 2026.

So **62% of the 3,580 entries with a usable recorded date are more than two years old**, and against the whole country
690 of 23,490 entries — **2.9%** — carry a date from the past year. A recorded date says when someone last wrote the entry
down, not that anyone inspected the cabinet; what the age figure establishes is that most of these records are not recent,
whichever of the two they are.

By nation, from the same Overpass counts (they agree with the UK total exactly: 19,892 + 1,903 + 1,346 + 349 = 23,490):

| | Mapped | No `access` | `opening_hours` | Public + hours | With a `check_date` |
|---|---|---|---|---|---|
| England | 19,892 | 8,701 (44%) | 4,553 (23%) | 3,997 (20%) | 1,708 (8.6%) |
| Scotland | 1,903 | 1,023 (54%) | 361 (19%) | 259 (14%) | 97 (5.1%) |
| Wales | 1,346 | 659 (49%) | 254 (19%) | 229 (17%) | 82 (6.1%) |
| Northern Ireland | 349 | 231 (66%) | 82 (23%) | 13 (3.7%) | 9 (2.6%) |

Northern Ireland is the thinnest: two thirds of its entries record no access at all, and 13 of 349 pair public access with
hours. The four nations are counted with `check_date` only, not the union with `survey:date`, so their date column is
lower than the 15% national figure above and is not the same measure.

So London is *worse* than the country on hours (14% against 22%) and better on dates (28% against 15%), and both land in
the same place: about one entry in thirteen can say someone may get in, at these hours, on a date. Seven and a half per
cent is not enough to put a pin on a map that reads as somewhere to go in an emergency, and it is the same conclusion
the London figures reached at 4.3%.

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

The Circuit, run by the British Heart Foundation with the ambulance services, is the national defibrillator register.
Its download page ([bhf.org.uk/defibdata](https://www.bhf.org.uk/defibdata), opened 30 November 2026) attaches **two
separate conditions**, and they answer different questions:

1. **Using it in an app needs prior written consent.** "This data is not to be used by any party for the creation of an
   app or other service without our express prior written consent." That is about *who may build with it*: a Lastbook
   layer would be exactly that app, and nobody has asked.
2. **The published dataset is meant for purposes other than emergencies.** "This data is not intended for use in an
   emergency. If you witness a cardiac arrest, you should call 999 immediately and the ambulance service can provide
   you with information on defibrillators in your area." That is about *when it may be relied on*, and it points people
   to the ambulance service instead.

Either condition alone would keep it out of an emergency surface; together they mean it is not a source this project can
use at all today. So OpenStreetMap is the only source measured here, and it is a volunteer survey rather than a register:
it records what someone mapped, not what an ambulance service would send you to.

## What would change the answer

- **A much higher share of entries with `access`, `opening_hours` and a check date together.** Nationwide it is 7.5%,
  and 62% of the dates that exist are more than two years old. At something like four in five, with recent dates, the
  emergency argument would weaken considerably; at one in thirteen and mostly stale it does not.
- **A dated, redistributable feed** from an ambulance service or The Circuit under written terms, with a freshness date
  per entry.
- **A preparation-only surface** in the app, where a missing or stale pin costs nothing at the time.

Until one of those exists, this stays a gap rather than a layer.

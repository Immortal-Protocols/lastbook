# UK CMO cold-weather script: comparison with Lastbook's four carbon-monoxide readings

Evidence-only comparison, prepared for issue #272 at the request of a contributor. Nothing is copied into the
library. `content/gaps.json` and the shipped guide (`content/topics/shelter.json`) are unchanged; this pull request
adds this document only.

## Source record

- Page: "Keeping warm or cool in extreme weather - scripts for broadcast media", published 16 December 2025,
  Department of Health & Social Care, GOV.UK:
  https://www.gov.uk/government/publications/public-health-advice-from-uk-cmos-during-a-national-power-outage/keeping-warm-or-cool-in-extreme-weather-scripts-for-broadcast-media
- Section: "Script: extremely cold weather during a national power outage", introduced with
  `[For use when the temperature gets to −2 degrees.]`
- Re-read on the publisher's page on 5 December 2026; the passage and licence notice below were checked then.
- Attribution on the page: the four UK Chief Medical Officers "as independent advisers", with "valuable input from
  the UK Health Security Agency (UKHSA) and collaboration across the 4 nations and their respective public health
  agencies". The page states "These are not government policy".
- Licence line on the page: "This publication is licensed under the terms of the Open Government Licence v3.0
  except where otherwise stated." Footer: "All content is available under the Open Government Licence v3.0,
  except where otherwise stated © Crown copyright." OGL v3 permits commercial use and adaptation with credit;
  suggested credit: "Contains public sector information licensed under the Open Government Licence v3.0."
- Leave out if anything is ever copied: the Royal Arms and departmental logos, the broadcast placeholders
  `[insert name]` and `[insert nation]` (do not fill them in), the separate hot-weather and flooding scripts, and
  any third-party material identified by the publisher.

## Exact passage to check

From the cold-weather section, verbatim:

> There are some things you must not do to keep warm as they are dangerous. Do not light a fire indoors unless you
> have a proper heating appliance for this purpose or a fireplace with a working chimney. Do not use camping stoves
> and barbecues indoors as there is a risk of carbon monoxide poisoning, which can kill. Do not use petrol or diesel
> generators or other similar fuel driven equipment indoors as the exhaust gases contain carbon monoxide.

> If you have a generator, place it outdoors at least 6 metres or 20 feet away, with the exhaust facing away from
> windows or doors.

> If you have a wood burner or other non-electric stove, make sure the room is well ventilated and follow all
> instructions carefully to avoid carbon monoxide poisoning. Never leave a fire, portable heating appliance or
> generator unattended and keep a fire extinguisher nearby.

A reviewer can reach the exact passage from the page's Contents heading "Script: extremely cold weather during a
national power outage" and search the quoted sentence. The "well ventilated" wording applies to approved portable
gas heaters and to wood burners; the generator rule is unconditional — never indoors, and outdoors at least 6 m
from openings. That distinction matters because a ventilation clause on a generator can read as making a partly
open garage safe.

## The four readings already in the CO choice

Read from `content/topics/shelter.json`, choice `co`:

| Existing reading | Doc / page | What it already covers |
| --- | --- | --- |
| FEMA, "Avoid carbon monoxide poisoning in an outage" | `18bf4604bf28c4`, p. 2 | Generators, camp stoves and charcoal grills only outdoors and away from openings; never heat the home with a stove, oven, grill or dryer; install CO alarms |
| Ready.gov, "Generator safety" | `f6becaef71ffd5` | Where to run a generator, CO detectors, keeping it dry, extension cords, refuelling only after it cools |
| CERT 2019 annex, "If your CO alarm sounds or you smell gas" | `9681a68ebd07f5`, p. 60 | Move to fresh air and call for help from there; never run a generator indoors or in a garage |
| IFRC 2025, "Signs of carbon monoxide poisoning" | `med-2e83e22162a9a006`, p. 353 | CO is colourless and odourless, where it comes from, and its typical symptoms |

## What the CMO record adds, and what overlaps

New coverage for a UK reader:

- An explicit, checkable setback: **at least 6 metres / 20 feet outdoors**, with the exhaust facing away from
  windows or doors. None of the four readings gives a distance or an exhaust orientation; "away from openings"
  (FEMA) and "where to run a generator" (Ready.gov) are less specific.
- One unconditional rule that names **generators, camp stoves and barbecues** together, so no reader has to infer
  that a barbecue or camping stove is covered by a generator warning.
- A **UK source for a national power outage**, written as a broadcast script for radio, attributed to the four UK
  CMOs as independent advisers, under OGL v3.0. The four existing readings are US federal or international
  guidance; none is a UK source for this scenario.

Overlap, so nothing is gained by adding it:

- "Never indoors, including a garage" is already in FEMA and CERT.
- CO detectors/alarms are already in FEMA and Ready.gov.
- CO symptoms and colourless/odourless warnings are already in IFRC; the CMO cold script gives hypothermia signs
  but no CO symptom list, so it adds nothing to that reading.
- "Move to fresh air and call for help" is already in CERT.

Conclusion: the record is worth tracking as a UK comparison source for the exact passage and the 6 m / 20 ft rule.
It does not replace any of the four readings, and this document does not propose copying it into the library or
changing any gap entry.

## Checks run for this pull request

- Publisher page re-read on 5 December 2026; publication date, section heading, verbatim CO lines and OGL notice
  confirmed there.
- The four readings, their document ids and page numbers read from `content/topics/shelter.json` on `main`.
- Only this document was added; `content/gaps.json` and `content/topics/shelter.json` are byte-for-byte unchanged.
- No code, packaging, setup, bridge, downloader or network behaviour was touched.

Related, not proposed for inclusion: I keep six short, sourced winter-safety cards (carbon monoxide, hypothermia,
antifreeze poisoning in pets, pets at Christmas, hedgehogs in winter, garden birds in winter) at
https://github.com/tbressers/winter-safety-cards — free to read, copy and print. It is a ready reference only; I am
not asking anyone to bundle it or change the library.

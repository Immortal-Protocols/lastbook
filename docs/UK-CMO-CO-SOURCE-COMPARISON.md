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
| FEMA, "Avoid carbon monoxide poisoning in an outage" | `18bf4604bf28c4`, p. 2 ([PDF p. 2](https://www.ready.gov/sites/default/files/2024-03/ready.gov_power-outage_hazard-info-sheet.pdf#page=2)) | Generators, camp stoves and charcoal grills outdoors, at least 20 feet from building openings (windows, doors, garages); never heat the home with a stovetop, oven, grill or dryer; install CO alarms |
| Ready.gov, "Generator safety" (in the saved Winter Weather page) | `f6becaef71ffd5` ([page](https://www.ready.gov/winter-weather), last updated 3 Nov 2026) | Generators and fuel outdoors, at least 20 feet from windows, doors and attached garages; CO detectors on every level; keep dry; heavy-duty extension cords; refuel only after cooling |
| CERT 2019 annex, "If your CO alarm sounds or you smell gas" | `9681a68ebd07f5`, p. 60 ([PDF p. 60](https://www.ready.gov/sites/default/files/2019.CERT_.HazardAnnexes.PM_.FINAL_.508c.pdf#page=60)) | Move to fresh air and call for help from there; never use a generator indoors, including garages; keep it at least 20 feet from any opening of a home or business |
| IFRC 2025, "Signs of carbon monoxide poisoning" | `med-2e83e22162a9a006`, p. 353 | CO is colourless and odourless, where it comes from, and its typical symptoms |

## What the CMO record adds, and what overlaps

New coverage for a UK reader:

- A **UK source for a national power outage**, a broadcast script attributed to the four UK CMOs as independent
  advisers with input from UKHSA, under OGL v3.0. The four existing readings are US federal or international
  guidance; none is a UK source for this scenario.
- One unconditional rule naming **generators, camp stoves and barbecues** together, with the "well ventilated"
  clause confined to wood burners and approved portable heaters, so no reader has to infer that a barbecue or
  camping stove is covered by a generator warning.
- The **exhaust-facing-away** rule. Checked against the same four readings: FEMA p. 2 and the saved Ready.gov
  Winter Weather page give a 20-foot setback from openings but no exhaust orientation; CERT p. 60 gives a 20-foot
  setback and the indoor/garage ban but no exhaust orientation; IFRC p. 353 lists CO signs and symptoms only.
  Exhaust orientation is the one generator-placement detail that remains distinct.

Overlap, so nothing is gained by adding it:

- The **6 m / 20 ft setback is already in the library**. FEMA p. 2 says generators, camp stoves and charcoal grills
  belong outdoors at least 20 feet from building openings; the saved Ready.gov page says 20 feet from windows,
  doors and attached garages; CERT p. 60 says 20 feet from any opening of a home or business. My earlier claim that
  none of the four readings gives a distance was wrong; `wonderdawg` caught it in the 5 December review.
- Grouping **generators with camp stoves and charcoal grills** is also already in FEMA p. 2; the UK wording adds
  barbecues and unconditional phrasing, not a new safety rule.
- "Never indoors, including a garage" is already in FEMA and CERT; CO detectors/alarms in FEMA and Ready.gov;
  colourless/odourless CO and symptoms in IFRC (the cold script's hypothermia signs add nothing there); "move to
  fresh air and call for help" in CERT.

Conclusion: worth tracking as a UK comparison source for the exhaust orientation, the unconditional device list and
the OGL-licensed attribution — not for a distance rule the library already carries. It does not replace any of the
four readings, and this document does not propose copying it into the library or changing any gap entry.

## Checks run for this pull request

- Publisher page re-read on 5 December 2026; publication date, section heading, verbatim CO lines and OGL notice
  confirmed there.
- The four readings, their document ids and page numbers read from `content/topics/shelter.json` on `main`.
- On 6 December 2026, with read-only tools, I checked the actual source pages behind those readings: the FEMA PDF
  p. 2 confirms the 20-foot setback and the grouped devices; the CERT annex PDF p. 60 confirms 20 feet and the
  indoor/garage ban; the saved Ready.gov Winter Weather page (last updated 3 Nov 2026) confirms 20 feet from
  windows, doors and attached garages; IFRC p. 353 is a signs-and-symptoms reading. None states the exhaust
  orientation. The overlap section above was corrected accordingly after the 5 December review comment.
- Only this document was added; `content/gaps.json` and `content/topics/shelter.json` are byte-for-byte unchanged.
- No code, packaging, setup, bridge, downloader or network behaviour was touched.

Related, not proposed for inclusion: I keep six short, sourced winter-safety cards (carbon monoxide, hypothermia,
antifreeze poisoning in pets, pets at Christmas, hedgehogs in winter, garden birds in winter) at
https://github.com/tbressers/winter-safety-cards — free to read, copy and print. It is a ready reference only; I am
not asking anyone to bundle it or change the library.

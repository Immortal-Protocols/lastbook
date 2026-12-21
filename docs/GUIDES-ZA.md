# South African preparedness readings: source intake

Proposed reading list for regional guides, checked on 20 December 2026. These are acquisition candidates,
not new guide cards. A public PDF or webpage is not necessarily licensed for redistribution. Before an item
is added to the library, the library maintainer must check permissions, retain the dated edition and record its
catalog ID. Then a guide editor can read the actual file and run `tools/validate_topics.py --data ...`.
No catalog IDs or PDF pages are guessed. The contributor checkout has no real library catalog.

| Existing guide | South African source | What to look for in the source |
| --- | --- | --- |
| Power | [Eskom load shedding FAQ](https://loadshedding.eskom.co.za/loadshedding/FAQ), [Electricity tips](https://www.eskom.co.za/about-eskom/about-electricity/public-safety/electricity-tips/) | Preparation for outages; domestic appliances and battery-dependent equipment; distinction between planned cuts and faults. Do not freeze schedules or imply an outage is always load shedding. |
| Water | [Department of Health, Treatment Literacy Flip Chart (May 2026)](https://knowledgehub.health.gov.za/system/files/elibdownloads/2026-05/Treatment%20Literacy%20Flip%20Chart%20Final_May%202026%20Web.pdf), PDF p. 11 | Clean drinking water; seek additional local material on contamination and emergency storage. |
| Water | [City of Cape Town, water restrictions explained](https://www.capetown.gov.za/family-and-home/greener-living/water-wise-in-the-home/water-restrictions-explained/) | Municipal water conservation and drought-response context. Restrictions change by place and date; do not ship a live restriction level as permanent guidance. |
| Disaster | [Western Cape Government, Wildfire Readiness Booklet (2024)](https://www.westerncape.gov.za/local-government/fire-and-rescue-services-promotional-material) (English PDF, including printed p. 15) | Wildfire risk around homes and preparations for wildfire season; use the public booklet, not the firefighting training manual. |
| Disaster | [Western Cape Government, Gerry the Flood Guide](https://www.westerncape.gov.za/local-government/files/wcg-blob-files?file=2025-03%2F01_29-gerry-giraffe-pamphlet-eng-print.pdf&type=file), PDF p. 1 | Types of flooding and family flood preparedness. |
| Land | [SANParks, Table Mountain safe hiking](https://www.sanparks.org/parks/table-mountain/useful-information/safe-hiking) | Route planning, weather exposure and group safety. This is a park-specific source; don't treat its contact details as national. |
| Land | [NSRI, Heading to the Coast? Know Your Rip Currents](https://www.nsri.org.za/2026/12/heading-to-the-coast-know-your-rip-currents/) (14 Dec 2026) | Coastal risk recognition and response, for a South African audience. |
| Grow | [City of Cape Town, What to grow in your food garden](https://www.capetown.gov.za/family-and-home/personal-health/nutritional-health/what-to-grow-in-your-food-garden/) | Local planting calendar; explicitly label as Cape Town, not a national or Northern Hemisphere calendar. |
| Grow | [SANBI, Water-wise Gardening](https://pza.sanbi.org/sites/default/files/info_library/water%20wise%20gardening%20poster%20white%20A3%20web.pdf), PDF p. 1 | Regional rainfall and water-wise planting. This is gardening material, not a food-safety or edible-plant identification guide. |
| Communications | [ICASA radio frequency spectrum regulations, Annexure B amendment (2023)](https://www.icasa.org.za/uploads/files/Notice-to-amend-Annexure-B-of-the-Radio-Frequency-Spectrum.pdf), PDF p. 4 onwards | Local licence-exempt apparatus requirements; check later amendments and current licence rules before using in a guide. Do not apply US FRS/GMRS rules to South Africa. |
| Hurt | [Department of Health, Primary Healthcare Standard Treatment Guidelines and Essential Medicines List, updated March 2026](https://www.health.gov.za/wp-content/uploads/2026/04/Primary-Healthcare-Standard-Treatment-Guidelines-and-Essential-Medicines-List-8th-Edition-Updated-March-2026-v2.0.pdf), PDF p. 665 onwards | Clinical context for local snakebites. This is for healthcare professionals; find a reviewed public first-aid source before adding public-facing instructions. |

The URLs are for acquiring and reviewing material on a build machine, not for the shipped app to fetch.
Do not include links to online material as a substitute for offline readings. A safe first set of acquisitions
would cover outages, drought, wildfire, floods and coastal safety. Localised emergency numbers are a separate
data contribution (see #261). Identification of edible or poisonous wild plants requires specialist, region-specific
sources and review; neither ordinary gardening material nor the absence of a toxicity warning is evidence of edibility.

## Proposed regional reading gaps

These are planning notes about the current guide citations, not a verified audit of any installed
pack. Before exposing a gap to readers, check the actual library catalog and files for that pack,
verify rights and decide where a South African regional notice belongs. The global gap notices
remain unchanged.

- **water:** No verified South African municipal drought, emergency storage or drinking-water readings cited here; restrictions and notices vary by municipality.
- **hurt:** No reviewed public first-aid reading cited specifically for South African snakebites.
- **power:** No South African utility guide cited for load shedding, planned outages and preparation for failures of domestic equipment.
- **comms:** No current ICASA licence-exempt radio reference cited for South Africa.
- **disaster:** No South African-facing wildfire readiness or flood preparedness source cited here, including material from provincial disaster management.
- **grow:** No South African climate-specific food-garden planting calendar or water-wise growing source cited here.
- **land:** No South African coastal rip-current, mountain hiking or regional wild-plant identification source cited here.

## Acceptance for a future guide card

- Confirm redistribution permissions, language, date, public versus professional audience, and geographic scope.
- Add the verified file to the maintainer's library and retain its source/version metadata.
- Cite its actual catalog ID and PDF file page (for HTML, the relevant whole saved document).
- Read the source page and write a brief descriptive card, following content/SCHEMA.md.
- Run the full contributor test suite and the library topic validator; confirm the card opens from an offline pack.

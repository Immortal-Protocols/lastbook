# Guide prefix pairs (#333)

The guide search (`web/words.js`) lets a search word match the start of a longer guide word. That is how
`ash` finds `ashfall` and `after` finds `aftershocks`, and also how `war` finds `warm` and `gas` would find `gash`.
Spelling can't tell a compound from a coincidence, so every such pair in the guide text is reviewed once, by a
person, and kept here. When guide text changes, or a language is added (#54), the pairs are regenerated and
compared mechanically; only what changed needs a person again.

| File | What it is |
| --- | --- |
| `check.py` | Generator and check. Deterministic, no model, no network. |
| `compounds.<locale>.json` | The reviewed list, committed. `compounds.en.json` for English. |
| `pending.json` | Written by `check.py` every run: what needs review, with example sentences, for CI and tools. Not committed. |
| `review.html` | Written by `check.py` every run: the reviewer page with that run's pairs inside. Open it in a browser; nothing is sent anywhere. Not committed. |
| `review_template.html` | The page `review.html` is made from (its data slot is `/*DATA*/null`). |
| `test_compound_pairs.py` | Fails when the guide has pairs the reviewed list doesn't. Optional: not one of the tests contributors must run. |
| `joined.py` | Copies the `same` pairs into `JOINED` in `web/words.js`, where they count as whole words. `--check` only reports. |

**Optional by design.** The search reads only `JOINED` in `web/words.js`. A guide change that adds a pair nobody has
reviewed changes nothing for the contributor: the new pair counts half, like any other start-of-word match, until
someone reviews it here and runs `joined.py`. Keeping the list current is upkeep for whoever maintains the search,
not a gate on guide PRs.

**Regenerating the shipped pairs bumps the asset versions.** When a maintainer runs `joined.py` and it rewrites
`web/words.js`, the same PR must raise `words.js?v=` in `web/index.html` and `SHELL` in `web/sw.js`. Otherwise
installed copies keep the cached `words.js` with the old `JOINED`. `joined.py` prints this reminder whenever it
writes. `--check` writes nothing and needs no bump.

## What counts as a pair

Words come from every text in `content/topics/*.json` (titles, keywords, labels, hints, phrases, notes, texts…),
split and folded the way `words.js` `splitWords`/`fold` do it for scripts written with spaces (the test checks
this against `words.js` itself in Node). Identifier and link keys are skipped: `id icon href doc zim goto related
mode page`. Web addresses in the text are reduced to their names first: `Ready.gov` gives `ready`,
`https://www.weld.com/first-aid` gives `weld first aid`, never `gov`, `com` or `www` (generator 1 had them, and
`com` paired with 37 words from `combined` to `compressors`).

`short|long` is a pair when `short` is a guide word of 3+ characters with a letter in it, `long` is a longer
guide word that starts with it, and what follows is more than an ending:

- not one of the `ENDINGS` of the #333 rule: `s es d ed n en ing er ers y ies ion ions al ity ness`;
- and `long` isn't another form of `short` by `words.js` `forms()` (`stopped`: `stop`). The rule counts both of
  those as the same word already, so they need no review.

Each pair records `in`: the topics (`hurt`) and choices (`hurt/poison`) whose text has the long word.
`pending.json` also has one example sentence for each word and `split`: the leftover is itself a guide word of
3+ characters (`ash|ashfall`: `fall`), the likeliest compounds.

`GENERATOR` in `check.py` is the version of all this. Bump it whenever `ENDINGS`, `forms()`, the skipped keys or
the splitting change; the test then fails until the reviewed file is regenerated.

## The reviewed file

```json
{"generator": 1, "locale": "en", "vocab_sha256": "…",
 "pairs": {"ash|ashfall": {"decision": "same", "in": ["disaster/volcano"]}}}
```

`decision` is `same` (same meaning: a compound or a longer form), `coincidence`, or `pending` (not reviewed yet).
`built_from` says which Lastbook the list was built from: `version` (`VERSION` in `packaging/lastbook_setup.py`),
`describe` (`git describe --tags`, e.g. `v1.1.19-5-g70a0acc`: five commits after the 1.1.19 release), the full
`commit` hash, and `dirty` when the topics folder had uncommitted changes. Each is null when git can't tell (topics
read from a folder outside the repo). It's informational: neither check uses it. `check.py` prints it, the review
page shows it at the top ("List built from Lastbook 1.1.19 (…)"), and the export writes it.
`vocab_sha256` is the SHA-256 of the sorted vocabulary, one word per line in UTF-8.

## Checking

```
python tools/compound_pairs/check.py                 # origin/main against compounds.en.json
python tools/compound_pairs/check.py --topics-dir content/topics
python -m unittest tools/compound_pairs/test_compound_pairs.py
```

Every run does two independent checks and reports both:

- **The diff.** The pairs are regenerated and sorted against the reviewed file: **new**, **moved** (`in`
  changed), **gone**, **unchanged**, and **undecided** (still `pending`).
- **The hash.** `hash changed: yes/no` compares the reviewed file's `generator` and `vocab_sha256` with the
  current ones.

They should agree. When they don't, the run prints `DISAGREE` and exits 2:

- the hash changed but no pair is new, moved or gone: a word was added or dropped without making or losing a pair
  (or the file was edited by hand). Look, then `--stamp` records the current hash (it also drops gone pairs, and
  refuses while anything is new or moved);
- the hash is the same but pairs are new, moved or gone: usually a word moved between topics. Review it.

Then every run writes `pending.json` (new, moved and undecided) and `review.html`, and exits 1 when anything is
new or moved (with `--strict`, also while anything is undecided), else 0.

Other options: `--ref <git ref>` (default `origin/main`), `--locale xx` (reads and writes `compounds.xx.json`;
with `--topics-dir` pointing at that language's topics), `--reviewed`/`--pending`/`--page` for other paths, and
`--seed` to start a new locale's file with every pair `pending` (it won't overwrite an existing file).

## Reviewing

1. `python tools/compound_pairs/check.py` (or with `--topics-dir`) writes `review.html` with the pairs inside.
2. Open `review.html` in a browser. ("Other files" still loads a reviewed file and a `pending.json` by hand.)
3. For each pair: **s** same meaning, **c** coincidence, **u** undo, **j/k** or arrows to move, **n** next
   pair with no choice yet. Pairs are grouped by short word (`act`: `activated`, `active`, `actually`), the short
   word's example shown once; each row is still decided on its own. Moved pairs come with their old decision
   already chosen. The filter shows one bucket
   ("still pending in the file" is check.py's undecided bucket: fixed for the run), "no choice made here yet"
   (live: any pair you haven't pressed s or c on, of any bucket), or pairs whose leftover is a word.
4. **Export** downloads the merged file (gone pairs dropped, new `in` and hash, keys sorted, same layout as
   `check.py` writes). Replace `compounds.en.json` with it and run the check again: it should report nothing new
   or moved.

Undecided pairs can be exported as they are (`pending`) and finished later.

**Autosave.** Every choice is also kept in the browser's localStorage, under the locale and the vocabulary hash,
so a reload or a closed tab loses nothing; the header says how many are kept, and "Forget autosaved choices" drops
them. It's a safety net only: the decisions count once exported into `compounds.<locale>.json`. After exporting
and rerunning `check.py`, the decided pairs leave the list and their saved choices are simply not used. If the
browser blocks storage for local files, the header says so; export before closing then.

## Adding a language (#54)

```
python tools/compound_pairs/check.py --locale es --topics-dir <that language's topics> --seed
python tools/compound_pairs/check.py --locale es --topics-dir <that language's topics>
```

then review as above. `ENDINGS` and `forms()` are English; another language's pairs will include its own endings
until the rule gets per-language endings (bump `GENERATOR` when it does).

## Review by an LLM, and comparing reviews

`LLM_PROMPT.md` is a short prompt any LLM can follow. `llm_input.py` writes it with the pairs and their example
sentences, one per line, built from the guide text only (never from a reviewed file, so a blind comparison stays
blind). `--chunk 100` splits it for models with a small context. The answer is one JSON line per pair,
`{"key": "ash|ashfall", "decision": "same"}`.

```
python tools/compound_pairs/llm_input.py                 # -> llm_input.txt (not committed)
python tools/compound_pairs/compare.py compounds.en.json llm.jsonl claude.jsonl --skip "acid|acidified"
```

The prompt and the input are plain ASCII: Windows PowerShell 5.1 pipes text to programs as ASCII and turns
anything else into `?` (an arrow, a dash, "café"). The guide's punctuation gets ASCII stand-ins (`…` → `...`,
`°` → ` deg`), accents are dropped, and a pair key that isn't ASCII stops the script. A local model can be fed a
chunk at a time:

```powershell
Get-Content -Raw tools\compound_pairs\llm_input.01.txt | ollama run <model> | Out-File answers.01.jsonl
```

`compare.py` reads answers saved as UTF-8, UTF-16 (what `>` and `Out-File` write in PowerShell 5.1) or ANSI, and
skips code fences or chatter around the JSON lines. It takes reviewed files and LLM answers alike, and prints the agreement of every two and the pairs
they split on. `--skip` leaves out pairs a reviewer saw before reviewing blind.

`recheck.py` builds `review-recheck.html` from the pairs where one reviewer differs from all the others, who
agree: each opens with that reviewer's decision chosen and tags with the others' votes; the export is that
reviewer's whole file with the changes. Its autosave is kept apart from the main review's.

```
python tools/compound_pairs/recheck.py --mine tools/compound_pairs/compounds.en.json --other "Claude Opus 5.5=claude.jsonl" --other "Qwen 3.5 9B=llm.json" --skip "acid|acidified,acid|acidifying"
```

## Review status: one human review, not settled

`compounds.en.json` holds one person's decisions (STAirye, 2026-11-28): 363 same, 421 coincidence. They were
compared blind with two models, and **the three never agreed on every pair**. Another human review would be very
welcome: run `check.py`, open `review.html` (or `recheck.py` against your own export) and send the pairs you'd
decide differently.

- **Blind comparison** (generator 2, 782 pairs; `acid|acidified` and `acid|acidifying` left out because Claude
  had seen STAirye's choices for them): STAirye vs Claude Opus 5.5 80.7% agree (kappa 0.60), Qwen 3.5 9B vs
  Claude 73.1% (0.47), STAirye vs Qwen 65.5% (0.33). All three agreed on 465 pairs; Qwen alone differed on 164
  (121 of them calling a coincidence "same"), STAirye alone on 105, Claude alone on 46.
- **Re-check, not blind:** STAirye then looked again at the 105, with the two models' votes shown, and changed
  88 (70 to same, 18 to coincidence). After that: STAirye vs Claude 91.9%, STAirye vs Qwen 76.8%; all three
  agree on 553 pairs, 227 still split (Qwen alone 164, Claude alone 46, STAirye alone 17).
- **STAirye's remaining calls against both models**, kept on purpose:
  - `can|canned`, `can|canner`, `can|canners`, `can|canning` are coincidence: in this guide "can" is the verb
    (you can, it can), and those words are about the metal container.
  - also coincidence: `cut|cuttings`, `talk|talkie`;
  - same: `the|their`, `the|them`, `the|themselves`, `the|these`, `free|freebirth`, `hot|hotlines`,
    `makes|makeshift`, `other|otherwise`, `quick|quicksand`, `winds|windshield`, `wind|windlass`.

Every pair the three split on is listed by `compare.py ... --list 9999`.

## Counts on upstream main (2026-11-28, 70a0acc)

Generator 2: 784 pairs, 188 of them with a leftover that is a guide word of 3+ characters. Generator 1 had 822
(the 38 more were `com|…` and `gov|government`, from `Weld.com` and `Ready.gov`). Without the `forms()` exclusion
generator 1 would have had 841; counting all-digit short words (`112|1122`) too, 847.

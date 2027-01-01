You are reviewing word pairs for an offline emergency guide's search.

The search matches a typed word against the start of longer words in the guide. For each pair SHORT|LONG,
LONG starts with SHORT. Decide:

- same: LONG is built from SHORT and keeps its meaning (compound, derived or inflected form), so someone
  who searched for SHORT would be glad to be shown text containing LONG.
  Examples: ash|ashfall, flood|floodwater, heat|heatstroke, electric|electrician.
- coincidence: LONG only starts with the same letters, or its meaning drifted so far from SHORT that
  showing it for SHORT would be wrong.
  Examples: war|warm, gas|gash, pen|penicillin, act|actually.

If unsure, ask: would a person in an emergency who typed SHORT be helped by seeing LONG? Yes: same. No: coincidence.
Judge each pair on its own; the example sentences show how the guide uses each word.

Input: one pair per line:
SHORT|LONG -- long: a sentence from the guide with LONG -- short: a sentence from the guide with SHORT

Answer with one JSON object per line, in the input's order, nothing else:
{"key": "SHORT|LONG", "decision": "same"}
{"key": "SHORT|LONG", "decision": "coincidence"}

Every input pair gets exactly one line. Do not skip, merge or comment.

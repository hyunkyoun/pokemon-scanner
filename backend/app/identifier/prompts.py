"""Provider-agnostic prompt text, shared by all CardIdentifier
implementations so an A/B comparison measures the model, not the prompt."""

IDENTIFY_PROMPT = """\
You are identifying a Pokemon trading card from a photo.

Report only what is actually legible in the photo. Use null for anything
you cannot read clearly.

- name: the card's name exactly as printed (e.g. "Pikachu", "Charizard ex").
- set_name: the expansion/set name ONLY if printed text or a set symbol you
  recognize with certainty identifies it, else null.
- card_number: the collector number, from text like "58/102" report "58".
  Promo-style numbers like "SWSH039" or "025" should be reported verbatim.
- set_total: from "58/102" report "102". Null if the number has no total.
- stamps: any promotional or commemorative stamp/seal/emblem that is NOT part
  of the regular card design. Examples: the "1st Edition" snorlax stamp; the
  gold foil 25th-anniversary stamp (a Pikachu silhouette with the number 25,
  used on Celebrations Classic Collection reprints); prerelease or staff
  stamps. Describe it briefly ("gold Pikachu '25' anniversary stamp"). Null
  if there is none. Look carefully at the area beside/over the artwork:
  these stamps are the only difference between some reprints and very
  valuable originals.
- description: 1-2 sentences of visual description useful to tell apart
  different printings: artwork subject and pose, card frame color/era,
  holo/full-art treatment.
- confidence: "high" if name and number are clearly legible, "medium" if
  the name is clear but number/set is not, "low" if even the name is a guess.
"""

PICK_INSTRUCTION = (
    "Which candidate is the SAME printing as the photographed card? "
    "Compare artwork, frame style, and collector number. DECISIVE RULE "
    "for stamps: first check whether the PHOTOGRAPHED card bears a "
    "commemorative/promotional stamp (e.g. '1st Edition', a gold Pikachu "
    "'25' anniversary emblem). If it does, the matching candidate must be "
    "a stamped reissue, NOT the original print, even if the original's "
    "reference image otherwise looks identical. If it bears no stamp, "
    "choose the original. "
    'Return {"choice": N} using the candidate number, or {"choice": 0} '
    "if none of them match."
)

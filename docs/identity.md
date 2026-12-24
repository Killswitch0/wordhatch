# Vocabulary identity and matching

An occurrence is what was submitted. A term is a language and a conservative normalized surface. A purpose distinguishes a learning goal on a draft, such as "river edge" versus "financial institution". Do not assign meanings automatically. A homograph can have several notes, all visible under one term. A lemma is a clue, never the database primary key.

## Normalization v1

1. Keep raw input intact. Parse HTML only for explicitly marked fields as described in [Anki mapping](anki.md). Validate language from the chosen mapping or capture setting. Study language is independent of translation language and voice locale.
2. Build a display suggestion using [Unicode NFC](https://docs.python.org/3.13/library/unicodedata.html), trimming and collapsing whitespace, including NBSP. Preserve case. Remove an initial transport BOM in the parsing copy only. Do not silently strip joiners, directional controls, variation selectors or zero-width spaces in arbitrary scripts. Surface suspicious formatting for review, with a cleaned preview.
3. For English, fold U+2019 to ASCII apostrophe between letters, U+2010 and U+2011 to ASCII hyphen between letters. Apply [casefold](https://docs.python.org/3.13/library/stdtypes.html#str.casefold) and NFC again. Preserve diacritics, apostrophes, periods, plus signs and meaningful dashes. No global NFKC, transliteration, stemming or punctuation removal. Warn on likely acronym/proper-name collisions such as US/us. Preserve raw distinctions.
4. Other languages start with NFC and spaces only until tested language rules exist. In particular do not assume English casing for Turkish I or collapse German ß/ss without review. Never deduplicate across languages. A rule or Unicode version change requires a collision preview and transactional reindex before activation.
5. For English, the offline fallback combines the reviewed table of irregular forms, expressions and spelling pairs with bounded candidate generation for regular plurals, past forms and -ing forms. It handles common y/e spelling changes, doubled final consonants and selected phrasal particles. The explanation names the possible shared base. All such matches require review. Generate candidate keys from the original normalized surface and its aliases, then use SQLite's unique `(language,key)` index. Existing keys and stored historical rule versions remain valid. The broader dictionary candidate [getAllLemmas](https://lemminflect.readthedocs.io/en/latest/lemmatizer/) awaits ARM64 installation and coverage validation. General comparative and global spelling inference remain deferred.

## Decision contract

Return category (new, duplicate, possible, review), action, matched IDs, ordered reasons, rule and policy versions, scan ID/time/scope and any user resolution. Show all strong reasons even when one controls the action. Never silently drop a submission. Compute against already committed records and earlier positions in the same batch. In a batch with competing forms, show the relationship on both rows before bulk approval.

| Evidence | Default result and explanation |
|---|---|
| Empty, corrupt, ambiguous extraction or missing language | Review the saved row. No pending note until corrected. |
| Exact raw or same key with explicit ignore | Duplicate, ignored by user. Offer Restore. |
| Exact or normalized, matching open purpose | Attach to open work even offline. Show batch and draft. Never allocate a second pending copy. |
| Current mapped note or confirmed receipt | Duplicate. Show raw/key difference, note count, decks and evidence date. Hold a possible acronym collision for review. |
| Former mapped or exported term | Historical duplicate, including a deleted export. Explain last observation and offer deliberate re-add. |
| Only earlier rejected, skipped or unresolved encounter | Show prior encounter and offer Reopen. Default review once, no permanent ban. Repeated current batch positions attach to first decision. |
| Shared lemma, approved spelling variant, uncertain formatting or ambiguous phrase | Possible duplicate. Require link, keep separate or defer. Never silently merge. |
| None | New, create one editable draft. When coverage is stale label it provisional and require recheck before delivery. |

Exact surface takes priority over hints. Unknown coverage is never a negative assertion. If a refresh finds a match for a pending draft, keep its edits and block bulk export. During recheck, exclude the draft's own source encounters, its attached repeats and its own intent from historical self-matches. Preserve other pending purposes and external evidence. For possible matches, recheck accepted decisions against the same evidence IDs. Fresh conflicting evidence invalidates the override.

New decisions use the latest complete scan under the current binding revision when available, recording its ID, date and whether mapped coverage is incomplete. A failed scan or replaced binding leaves coverage unknown until refreshed. The selected duplicate policy is recorded with the decision. The inbox distinguishes an offline connection from a dated scan result.

### Examples and choices

| Input and existing item | Disposition |
|---|---|
| "  Take   off " and "take off" | One English key. Attach repeated encounter. |
| runs/running/ran and run, goes/went/gone and go, children and child | Possible inflection. Running can be a noun. Show POS alternatives. |
| better and good, best and good | Only suggest with attested relation. Better is also a verb. |
| took off and take off, looked up and look up | Possible expression match. Never collapse to take or look. |
| walked and walking, boxes and box, stopped and stopping, turned off and turn off | Possible regular inflection with a named candidate base. Review ambiguity and keep different meanings or grammatical roles when useful. |
| analyse and analyze | Reviewed spelling pair, possible match. |
| résumé and resume, re-sign and resign, C++ and C | Distinct strict keys. |
| bank, lead, light, record, bear, set | Same surface blocks a default repeat. New meaning or learning purpose requires a label, reason and explicit exception. |

Anki observations, receipts and imported evidence belong to one Anki profile. Only those of the open profile make a word a duplicate. The term page still shows the others with their profile. Skip and ignore decisions apply everywhere.

Settings start with all mapped decks across the bound profile and historical mapped/exported evidence. Strict surface mode limits automatic suppression to normalized matches. Optional current-only scope releases former items after verified absence but still shows history. Optional exclude-all-history also suppresses prior valid collection-only encounters. Ignore and pending guards always apply. A deck filter controls Anki observation evidence, never erases history or bypasses export safety. Include children explicitly by resolved deck IDs and show excluded coverage. A multi-deck note counts if any membership qualifies. Use a verified home deck for temporary cards or mark membership uncertain.

An explicit historical Anki list import records a decided occurrence with the batch's historical option. It suppresses new default work under the historical policies. Current-only displays review because neither live presence nor absence has been established. Optional HTML extraction operates on an inert copy and keeps the original input. A later correction or skip retains the original decision. Conflicting open approvals are invalidated; existing edited fields remain intact.

Optional lemma-level suppression is a later choice for a single unambiguous attested relation or a learner-confirmed link. Keep the surface and visible reason. Ambiguity still requires review. Fuzzy, if later added, is review-only. No vector or generated equivalence.

**Overrides are narrow.** Link this encounter to existing work without changing future matching, or create a separately labeled purpose. Reuse the normalized label to detect repeated exceptions against open drafts and past receipts. A re-add after verified deletion requires an explicit new draft and reason. Store who decided (user), when, the resolution and what evidence was acknowledged. A typed reason is optional for Link, Keep and Skip. Correction, merging, distinct purposes and re-add retain their explicit reason requirements. Check for an unresolved earlier send first. Never globally enable duplicates in Anki. See [export](anki.md) for second-layer checks.

The reviewed English regular-form rules now treat the article “the” as non-inflecting and exclude “news” from the generated forms of “new”. Existing recorded decisions remain historical. Short genuine forms such as cat/cats, box/boxes, use/using and die/dying retain review warnings. Hint version english-reviewed-regular-3 identifies subsequent decisions. Rule version `english-reviewed-regular-4` also excludes see/seed, nee/need, fee/feed, wee/weed and even/evening. One-syllable words ending in a single vowel and consonant now produce only doubled forms, so car/caring, not/noted and hop/hoping are no longer related. Words ending in c or s keep both spellings, as in bus/bused.

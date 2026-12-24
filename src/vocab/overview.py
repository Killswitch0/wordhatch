"""Plain-language view of the learner's current work, and the defaults that drive it."""

from datetime import datetime
import json

from . import drafts, registry, storage, sync
from .identity import normalize, related

PREFERENCES = {"auto_audio": True, "auto_meaning": True, "auto_image": True, "meaning_language": "", "ipa_brackets": "//"}
CARD_LIMIT = 100      # Cards on the page.
PREPARE_LIMIT = 500   # Newest cards that are made ready in the background.
CARD_PARTS = ("term", "ipa", "answer", "example", "image", "audio", "audio_meaning", "audio_example")

WORD_FIELDS = ("word", "expression", "term", "vocabulary", "headword", "front")
MEANING_FIELDS = ("meaning", "definition", "gloss", "translation", "back", "answer")
EXAMPLE_FIELDS = ("example", "sentence", "context", "usage")
IPA_FIELDS = ("ipa", "transcription", "phonetic", "pronunciation", "reading")
IMAGE_FIELDS = ("image", "picture", "img", "photo", "illustration")
SOUND_NAMES = ("sound", "audio", "voice")


def preferences(db):
    row = db.execute("SELECT value_json FROM settings WHERE key='preferences'").fetchone()
    return {**PREFERENCES, **(json.loads(row[0]) if row else {})}


def save_preferences(database, values):
    language = values["meaning_language"].strip().lower()
    if language and not normalize("word", language).key:
        raise ValueError("Use a language code such as en, de or ru.")
    with storage.connection(database) as db:
        value = {**preferences(db), "meaning_language": language,
                 **{name: bool(values[name]) for name in ("auto_audio", "auto_meaning", "auto_image") if name in values}}
        db.execute("""INSERT INTO settings(key,value_json,revision) VALUES ('preferences',?,1)
                      ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,
                      revision=settings.revision+1""", (storage.encode(value),))


def ago(value):
    if not value:
        return "never"
    seconds = (datetime.fromisoformat(storage.now()) - datetime.fromisoformat(value)).total_seconds()
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return "just now"


def card_state(db, draft):
    """Return (kind, message). The target is checked when sending, because defaults fill it in."""
    probe = dict(draft, target={}, fields=dict(draft["fields"], answer=draft["fields"]["answer"].strip() or "-"))
    error = drafts.approval_error(db, probe)
    if error:
        if error.startswith("Anki history conflicts"):
            return "known", "Already in Anki."
        if error.startswith(("Resolve the possible duplicate", "Review newly related")):
            return "related", "Looks like a word you already have."
        if error.startswith("Resolve the uncertain export"):
            return "blocked", "Waiting for a check in Anki."
        if "stale media" in error:
            return "media", "The audio or picture no longer matches this card. Open More to replace it."
        return "blocked", plain(error)
    if not draft["fields"]["answer"].strip():
        return "meaning", "Add a meaning"
    return "ready", "Ready"


PLAIN_REASONS = (
    ("Active profile does not match", "Anki has another profile open now. Switch back to continue, or start again with this one."),
    ("Collection changed or has", "Anki was changing profiles. Try again."),
    ("Anki connection failed", "Anki did not answer. Open it, bring its window to the front and try again."),
    ("Review unresolved Anki notes", "First decide about the unclear Anki notes shown on this page."),
    ("A complete current mapping", "Anki could not be fully checked. Try again."),
    ("Review restored data", "First check the restored backup against Anki."),
    ("Approve the current draft", "It changed just now. Check it and add it again."),
    ("Approval evidence changed", "It changed just now. Check it and add it again."),
    ("Resolve the earlier uncertain", "An earlier try may have reached Anki. Check that one first."),
    ("Resolve the uncertain export", "An earlier try may have reached Anki. Check that one first."),
    ("Vocabulary has a confirmed", "It is already in Anki."),
    ("Anki history conflicts", "It is already in Anki."),
    ("Anki found an unacknowledged", "Anki already has a note that starts with the same text."),
    ("Anki note validation rejected", "Anki did not accept it. Check the note type in Anki setup."),
    ("Media export awaits", "Sending audio and pictures is off. Remove them from this card, or turn it on."),
    ("Resolve the possible duplicate", "First decide if it is a duplicate."),
    ("Review newly related", "First decide if it is a duplicate."),
    ("Enter a term and", "It needs a meaning."),
)


def plain(reason):
    return next((text for start, text in PLAIN_REASONS if reason.startswith(start)), reason)


def open_drafts(database, limit=CARD_LIMIT, *, ids=None):
    """Open cards, newest first. No limit means all of them, or all of the given ones."""
    with storage.connection(database) as db:
        rows = []
        for row in db.execute("""SELECT id FROM draft WHERE state IN ('draft','approved')
                                 AND (:ids IS NULL OR id IN (SELECT value FROM json_each(:ids)))
                                 ORDER BY id DESC LIMIT :limit""",
                              {"ids": None if ids is None else storage.encode(sorted(ids)),
                               "limit": -1 if limit is None else limit}).fetchall():
            draft = drafts.get(db, row["id"])
            draft["kind"], draft["message"] = card_state(db, draft)
            rows.append(draft)
        return rows


def where(db, term_id):
    """Say where the learner already has this word."""
    current = [row for row in sync.matching_observations(db, term_id) if row["current"]]
    if current:
        paths = sorted({card["path"] for row in current for card in row["decks"]})
        return "in Anki" + (f" · {', '.join(paths[:2])}" if paths else "")
    if db.execute("SELECT 1 FROM draft WHERE term_id=? AND state IN ('draft','approved')", (term_id,)).fetchone():
        return "in your cards"
    return "deleted in Anki" if registry.gone(db, term_id) else "in your library"


def known_reason(db, decision, term_id):
    reason = decision["reason"].split(". ", 1)[-1] if decision["reason"].startswith("Merged spelling") else decision["reason"]
    for prefix, text in (("Already waiting", "already in your cards"), ("Ignored", "on your ignore list"),
                         ("Confirmed Anki export", "you added it to Anki"),
                         ("Previously observed", "was in Anki before, not there now"),
                         ("Previously imported", "in your imported Anki words"),
                         ("Imported as previously", "saved as an existing Anki word")):
        if reason.startswith(prefix):
            return text
    return where(db, term_id) if term_id and "Anki" in reason else reason


def describe_relation(db, display, language, match):
    names = [match["key"], *(row["key"] for row in db.execute("SELECT key FROM term WHERE merged_into=?", (match["id"],)))]
    kinds = " ".join(kind for name in names for kind in related(normalize(display, language), normalize(name, language)))
    link = ("another spelling of" if "variant:" in kinds and "inflection" not in kinds else
            "a form of" if "inflection" in kinds or "expression:" in kinds else "related to")
    return f"looks like {link} “{match['display']}”, {where(db, match['id'])}"


def decisions(db, cards):
    """One row per word that genuinely needs the learner."""
    ids = [row["id"] for row in db.execute(
        "SELECT id FROM occurrence WHERE state='review' ORDER BY id DESC LIMIT ?", (CARD_LIMIT,))]
    for card in cards:
        if card["kind"] in ("known", "related"):
            row = db.execute("""SELECT max(id) AS id FROM occurrence WHERE state!='superseded' AND term_id IN
                                (SELECT id FROM term WHERE id=? OR merged_into=?)""",
                             (card["term_id"], card["term_id"])).fetchone()
            if row["id"]:
                ids.append(row["id"])
    result, seen, asked = [], set(), set()
    for identifier in dict.fromkeys(ids):
        row = db.execute("SELECT * FROM occurrence WHERE id=?", (identifier,)).fetchone()
        decision = json.loads(row["decision_json"])
        term = registry.canonical_term(db, row["term_id"]) if row["term_id"] else None
        key = term["id"] if term else f"row-{identifier}"
        if key in seen:
            continue
        seen.add(key)
        item = {"id": identifier, "word": term["display"] if term else row["raw_form"][:200],
                "term_id": term["id"] if term else None, "kind": "fix", "text": decision["reason"]}
        matches = registry.related_ids(db, term["id"]) if term else []
        if matches and set(matches) <= asked:
            continue  # One answer settles both sides of a pair.
        if term:
            asked.add(term["id"])
        if term and registry.gone(db, term["id"]):
            item.update(kind="gone", text="was deleted in Anki")
        elif term and sync.matching_observations(db, term["id"]):
            item.update(kind="known", text=f"is already {where(db, term['id'])}")
        elif matches:
            match = db.execute("SELECT * FROM term WHERE id=?", (matches[0],)).fetchone()
            item.update(kind="keep", text=describe_relation(db, term["display"], term["language"], match))
        elif "case distinction" in decision["reason"]:
            item.update(kind="keep", word=row["raw_form"][:200],
                        text=f"has the same letters as “{term['display']}” but different capitals")
        elif decision["reason"].startswith("Previously collected"):
            item.update(kind="keep", text="is a word you removed or skipped before")
        elif decision["category"] == "possible":
            item.update(kind="keep", text="looked like a word you had, but that word is gone")
        result.append(item)
    return result


def last_paste(db):
    batch = db.execute("""SELECT id,state,received_at,issues_json,json_extract(options_json,'$.describe') AS describe
                          FROM batch WHERE confirmed_at IS NOT NULL AND json_extract(options_json,'$.asked') IS NULL
                          ORDER BY id DESC LIMIT 1""").fetchone()
    if not batch:
        return None
    rows = [dict(row, decision=json.loads(row["decision_json"])) for row in db.execute(
        """SELECT o.raw_form,o.term_id,o.state,o.decision_json,t.display FROM occurrence o
           LEFT JOIN term t ON t.id=o.term_id WHERE o.batch_id=? AND o.state!='superseded' ORDER BY o.id""",
        (batch["id"],))]
    described = [row for row in rows if row["decision"]["action"] == "describe"]
    known = [row for row in rows if row["decision"]["category"] == "duplicate" and row["state"] != "review"
             and row not in described]
    return {"id": batch["id"], "working": batch["state"] in ("saved", "processing"), "total": len(rows),
            "describe": bool(batch["describe"]),
            "new": sum(row["decision"]["category"] == "new" for row in rows),
            "issues": json.loads(batch["issues_json"]), "described": len(described), "known_count": len(known),
            "known": [{"word": row["display"] or row["raw_form"][:200], "term_id": row["term_id"],
                       "gone": bool(row["term_id"]) and registry.gone(db, row["term_id"]),
                       "reason": known_reason(db, row["decision"], row["term_id"])} for row in known[:50]]}


def anki_status(db, reader, watch=None):
    if reader is None:
        return {"state": "off", "text": "Anki is off"}
    binding = sync.get_binding(db)
    profile = watch.state(binding) if watch else "unknown"
    if not binding:
        return {"state": "setup", "text": "Connect Anki", "profile": profile}
    scan = sync.latest_scan(db)
    current = bool(scan and scan["state"] == "complete" and scan["config_revision"] == binding["revision"])
    status = {"state": "ok" if current else "stale", "binding": binding, "scan": scan,
              "profile": profile, "open": watch.open if watch else None,
              "text": f"Anki checked {ago(scan['last_complete'])}" if scan and scan["last_complete"] else "Anki not checked yet",
              "unreadable": scan["counts"].get("unresolved", 0) if current else 0,
              "unsure_decks": scan["counts"].get("scope_unknown", 0) if current else 0,
              "count_drop": scan["coverage"] if scan and scan["coverage"].get("error") == "CountDropError" else None}
    if scan and scan["state"] == "failed" and profile != "other":
        status.update(state="failed", text="Anki isn't answering")
    return status


def destination(db):
    target = drafts.default_target(db)
    note_type = next((item for item in drafts.target_choices(db)["note_types"]
                      if item["id"] == target.get("note_type_id")), None)
    return {"target": target if note_type else {}, "note_type": note_type}


def card_target(db, draft):
    """The card's own note type if it still fits, otherwise the one from Anki setup. Never a deck."""
    target = drafts.without_deck(draft["target"])
    if target:
        try:
            drafts.validate_target(drafts.catalog(db), target, binding=sync.get_binding(db), language=draft["language"])
            return target
        except ValueError:
            pass
    return drafts.default_target(db, draft["language"])


def board(database, reader, watch=None):
    cards = open_drafts(database)
    with storage.connection(database) as db:
        total = db.execute("SELECT count(*) FROM draft WHERE state IN ('draft','approved')").fetchone()[0]
        unsure = [json.loads(row[0])["term"] for row in db.execute(
            """SELECT d.fields_json FROM delivery e JOIN draft d ON d.id=e.draft_id WHERE e.state='uncertain' AND
               COALESCE(json_extract(e.attempts_json,'$[#-1].event'),'')!='dismissed from active review' ORDER BY e.id""")]
        restored = db.execute("""SELECT 1 FROM settings WHERE key='restore_review_required'
                                 AND value_json='true'""").fetchone()
        asks = decisions(db, cards)
        shown = [card for card in cards if card["kind"] not in ("known", "related")]
        return {"cards": shown, "ready": sum(card["kind"] == "ready" for card in shown),
                "more_cards": max(0, total - len(cards)), "decisions": asks, "paste": last_paste(db),
                "anki": anki_status(db, reader, watch), "destination": destination(db),
                "unsure": unsure, "restored": bool(restored)}


def settle(database, occurrence_id, action):
    """Apply one keep or skip answer to a word, its repeats and the word it resembles."""
    if action not in ("keep", "skip"):
        raise ValueError("Choose to keep or skip this word.")

    def resolve(identifier, choice):
        row = registry.get_occurrence(database, identifier)
        registry.resolve_occurrence(database, identifier, choice, "",
                                    acknowledged_ids=[match["id"] for match in row["matches"]])
        return row

    row = resolve(occurrence_id, action)
    if not row["term_id"]:
        return
    with storage.connection(database) as db:
        term_id = registry.canonical_term(db, row["term_id"])["id"]
        repeats = [item["id"] for item in db.execute(
            """SELECT id FROM occurrence WHERE state='review' AND id!=? AND term_id IN
               (SELECT id FROM term WHERE id=? OR merged_into=?)""", (occurrence_id, term_id, term_id))]
        partners = [item["id"] for match in row["matches"] for item in db.execute(
            """SELECT max(o.id) AS id FROM occurrence o WHERE o.term_id=? AND o.state!='superseded'
               AND COALESCE(json_extract(o.decision_json,'$.action'),'')!='skip'
               AND EXISTS (SELECT 1 FROM draft d WHERE d.term_id=o.term_id AND d.purpose=''
                           AND d.state IN ('draft','approved'))""", (match["id"],)) if item["id"]]
    for identifier in repeats:
        resolve(identifier, action)
    if action == "skip":
        with storage.connection(database) as db:
            left = db.execute("""SELECT id,revision FROM draft WHERE term_id=? AND purpose=''
                                 AND state IN ('draft','approved')""", (term_id,)).fetchall()
        for draft in left:
            drafts.reject(database, draft["id"], draft["revision"])
    for identifier in partners:
        try:
            resolve(identifier, "keep")
        except ValueError:
            pass  # The other word keeps its own question.


def settle_spelling(database, identity, occurrences):
    """Drop a duplicate question that only pointed at the misspelling. Keep a card behind a real one."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        term = db.execute("""SELECT o.term_id FROM occurrence o WHERE o.id=? AND o.state='review'
                             AND json_extract(o.decision_json,'$.category')='possible'""", (occurrences[0],)).fetchone()
        if not term:
            return
        related_now = registry.related_ids(db, term["term_id"])
        registry.create_draft(db, registry.canonical_term(db, term["term_id"]))
    if not related_now:
        for identifier in occurrences:
            registry.resolve_occurrence(database, identifier, "keep", "")


def save_card(database, draft_id, revision, fields):
    """Save visible text. A changed word is corrected at its source, so duplicates are checked again."""
    with storage.connection(database) as db:
        draft = drafts.get(db, draft_id)
        fields = {**draft["fields"], **fields}
        identity = normalize(fields["term"], draft["language"])
        occurrences = [row["id"] for row in db.execute(
            """SELECT id FROM occurrence WHERE state!='superseded' AND term_id IN
               (SELECT id FROM term WHERE id=? OR merged_into=?) ORDER BY id""",
            (draft["term_id"], draft["term_id"]))]
    if identity.key in {draft["key"], *draft["alias_keys"]}:
        revision, _ = drafts.update(database, draft_id, revision, fields, draft["tags"], draft["target"], autosave=True)
        return revision, False
    if draft["revision"] != revision:
        raise ValueError("Draft changed in another tab. Review the current revision.")
    if not identity.key or identity.warning:
        raise ValueError(identity.warning or "Enter a word.")
    if draft["purpose"] or not occurrences:
        raise ValueError("This card belongs to a word from Anki or a separate meaning. Remove it and add the new word instead.")
    for identifier in occurrences:
        registry.resolve_occurrence(database, identifier, "correct", "Word corrected on the card.",
                                    corrected=fields["term"])
    settle_spelling(database, identity, occurrences)
    with storage.connection(database) as db:
        row = db.execute("""SELECT d.id FROM draft d JOIN term t ON d.term_id=COALESCE(t.merged_into,t.id)
                            WHERE t.key=? AND t.language=? AND d.purpose='' AND d.state IN ('draft','approved')""",
                         (identity.key, draft["language"])).fetchone()
        replacement = drafts.get(db, row["id"]) if row else None
    if replacement:
        # Keep the learner's own text. Generated text described the misspelled word.
        own = {name: fields[name] for name in ("answer", "example") if fields[name].strip() and (
            fields[name] != draft["fields"][name]
            or draft["field_meta"].get(name, {}).get("source", "manual") == "manual")}
        merged = {name: value if value.strip() else own.get(name, "") for name, value in replacement["fields"].items()}
        drafts.update(database, replacement["id"], replacement["revision"], merged,
                      replacement["tags"] or draft["tags"], replacement["target"], autosave=True)
    return revision, True


def lock_media(database, draft_id, slot):
    """Remember that the learner removed this, so it is not made again."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        meta = drafts.get(db, draft_id)["field_meta"]
        meta[slot] = {**meta.get(slot, {}), "source": "manual", "at": storage.now(), "manual_lock": True}
        db.execute("UPDATE draft SET field_meta_json=? WHERE id=?", (storage.encode(meta), draft_id))


def fill_ipa(database, draft_id, term, value):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = drafts.get(db, draft_id)
        fields, meta = draft["fields"], draft["field_meta"]
        if draft["state"] not in ("draft", "approved") or fields["ipa"].strip() or fields["term"] != term:
            return False
        storage.guard_term_edits(db, draft["term_id"])
        storage.cancel_ready(db, draft_id)
        fields["ipa"] = value
        meta["ipa"] = {"source": "voice", "at": storage.now(), "manual_lock": False}
        db.execute("""UPDATE draft SET fields_json=?,field_meta_json=?,state='draft',approved_revision=NULL,
                      revision=revision+1,updated_at=? WHERE id=?""",
                   (storage.encode(fields), storage.encode(meta), storage.now(), draft_id))
        return True


def keep_revision(database, draft_id, attach, tries=3):
    """Finished media is cached, so an edit in the meantime costs only a second attach."""
    for left in range(tries, 0, -1):
        with storage.connection(database) as db:
            revision = drafts.get(db, draft_id)["revision"]
        try:
            return attach(revision)
        except ValueError as exc:
            if left == 1 or not str(exc).startswith("Draft changed"):
                raise


def set_destination(database, target):
    """Save the note type and fields for new cards, and move open cards that used the previous default."""
    target = drafts.without_deck(target)
    with storage.connection(database) as db:
        previous = drafts.default_target(db)
        rows = [drafts.get(db, row["id"]) for row in db.execute(
            "SELECT id FROM draft WHERE state IN ('draft','approved')").fetchall()]
    drafts.save_default_target(database, target)
    for draft in rows:
        if drafts.without_deck(draft["target"]) in ({}, previous) and draft["target"] != target:
            try:
                drafts.update(database, draft["id"], draft["revision"], draft["fields"], draft["tags"], target)
            except ValueError:
                pass  # A different language or an unsure export keeps its own target.


def ready_to_send(database, selections, deck_id):
    """Give each chosen card the confirmed deck, then approve exactly the revision the learner saw."""
    approved, problems, other_meanings = [], [], set()
    for draft_id, revision in dict.fromkeys(selections):
        try:
            with storage.connection(database) as db:
                draft = drafts.get(db, draft_id)
                target = card_target(db, draft)
            if draft["revision"] != revision:
                raise ValueError("It changed just now. Check it and add it again.")
            if not target:
                raise ValueError("Choose a note type for this language in Anki setup.")
            target = dict(target, deck_id=deck_id)
            if target != draft["target"]:
                revision = drafts.update(database, draft_id, revision, draft["fields"], draft["tags"], target)
            outcome = drafts.approve(database, [(draft_id, revision)])[0][1]
            if outcome != "Approved":
                raise ValueError(outcome)
            approved.append((draft_id, revision))
            if draft["purpose"]:
                other_meanings.add(draft_id)
        except ValueError as exc:
            problems.append((draft_id, str(exc)))
    # A labeled second meaning may join a word in Anki. The plain card would then count as a duplicate, so it goes first.
    approved.sort(key=lambda item: item[0] in other_meanings)
    return approved, problems


def pick_field(fields, names, taken=()):
    free = [field for field in fields if field not in taken]
    for name in names:
        for field in free:
            if field.casefold() == name:
                return field
    for name in names:
        for field in free:
            if name in field.casefold():
                return field
    return ""


def guess_fields(note_type):
    names = [field["name"] if isinstance(field, dict) else field for field in note_type["fields"]]
    sounds = [name for name in names if any(sound in name.casefold() for sound in SOUND_NAMES)]
    media_fields = sounds + [name for name in names if any(word in name.casefold() for word in IMAGE_FIELDS)]
    fields = [name for name in names if name not in media_fields]
    term = pick_field(fields, WORD_FIELDS) or names[0]
    ipa = pick_field(fields, IPA_FIELDS, (term,))
    answer = pick_field(fields, MEANING_FIELDS, (term, ipa)) or next(
        (name for name in fields if name not in (term, ipa)), "")
    if names[0] not in (term, answer):
        term = names[0]
        if answer == term:
            answer = next((name for name in fields if name not in (term, ipa)), "")
    audio_meaning = pick_field(sounds, MEANING_FIELDS)
    audio_example = pick_field(sounds, EXAMPLE_FIELDS, (audio_meaning,))
    return {"term": term, "answer": answer, "example": pick_field(fields, EXAMPLE_FIELDS, (term, answer, ipa)),
            "ipa": ipa, "image": pick_field(names, IMAGE_FIELDS, (term, answer)),
            "audio": next((name for name in sounds if name not in (term, answer, audio_meaning, audio_example)), ""),
            "audio_meaning": audio_meaning, "audio_example": audio_example}


def guess_setup(snapshot, language, target):
    """Suggest a note type and field meanings. The learner sees and confirms them."""
    counts = {}
    for note in snapshot.notes.values():
        counts[note["noteType"]["id"]] = counts.get(note["noteType"]["id"], 0) + 1
    usable = [item for item in snapshot.note_types.values() if item["kind"] == "normal" and len(item["fields"]) > 1
              and not any(template.get("deck") for template in item["templates"])]
    chosen = (target.get("note_type_id") if target.get("note_type_id") in {item["id"] for item in usable} else
              max(usable, key=lambda item: (counts.get(item["id"], 0), item["name"] == "Basic"))["id"] if usable else "")
    mappings, fields = {}, {}
    for identifier, note_type in snapshot.note_types.items():
        fields[identifier] = guess_fields(note_type)
        if identifier == chosen or (note_type["kind"] == "normal" and counts.get(identifier)):
            mappings[identifier] = {"field": fields[identifier]["term"], "language": language, "mode": "text"}
        else:
            mappings[identifier] = {"exclude": True}
    if target.get("note_type_id") == chosen and target.get("mapping"):
        fields[chosen] = {**fields[chosen], **target["mapping"]}
    return {"note_type": chosen, "usable": [item["id"] for item in usable],
            "mappings": mappings, "fields": fields}

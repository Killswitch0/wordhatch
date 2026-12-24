"""Select mappings and publish complete Anki observations without remote writes."""

from html.parser import HTMLParser
import hashlib
import json
import re
import sqlite3
from uuid import uuid4

from . import registry, storage
from .identity import normalize
from .anki import AnkiReadError


class CountDropError(AnkiReadError):
    def __init__(self, previous, observed):
        super().__init__("Collection count dropped substantially. Inspect before replacing evidence.")
        self.previous, self.observed = previous, observed


class FieldText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "object", "iframe", "svg", "template", "audio", "video"}:
            self.hidden.append(tag)
        elif not self.hidden and tag in {"br", "p", "div", "li", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
        elif tag in {"p", "div", "li", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def extract_field(raw, mode="text"):
    if len(raw) > 65_536:
        raise ValueError("Mapped field is too large for headword extraction.")
    parser = FieldText()
    parser.feed(raw)
    parser.close()
    text = re.sub(r"\[sound:[^\]\r\n]*\]", "", "".join(parser.parts)).strip()
    if "{{" in text or "}}" in text:
        if mode != "cloze":
            raise ValueError("Cloze syntax needs an explicit extraction mode.")
        matches = re.findall(r"\{\{c[1-9][0-9]*::([^{}:]+)(?:::[^{}]*)?\}\}", text)
        if len(matches) != 1 or text.count("{{") != 1 or text.count("}}") != 1:
            raise ValueError("Ambiguous or nested cloze.")
        text = matches[0].strip()
    if not text or len([line for line in text.splitlines() if line.strip()]) != 1:
        raise ValueError("Mapped field is empty or spans multiple lines.")
    return text


def get_binding(db):
    row = db.execute("SELECT * FROM settings WHERE key = 'anki_binding'").fetchone()
    if not row:
        return None
    value = json.loads(row["value_json"])
    value.setdefault("included_decks", None)
    value.setdefault("note_resolutions", {})
    value.setdefault("earlier_sources", [])
    return dict(value, revision=row["revision"])


def saved_profiles(db):
    """Setups of the Anki profiles that are not in use now, by profile name."""
    row = db.execute("SELECT value_json FROM settings WHERE key='anki_profiles'").fetchone()
    return json.loads(row[0]) if row else {}


def profile_sources(db):
    """Only evidence from the profile in use decides about duplicates."""
    binding = get_binding(db)
    return [binding["source"], *binding["earlier_sources"]] if binding else []


def source_names(db):
    """Which Anki profile each stored source belongs to."""
    bindings = [item["binding"] for item in saved_profiles(db).values()]
    current = get_binding(db)
    return {source: item["profile"] for item in [*bindings, *([current] if current else [])]
            for source in (item["source"], *item["earlier_sources"])}


def receipts(db, term_id):
    """Confirmed exports of this word and its merged forms into the profile in use."""
    return db.execute(
        """SELECT e.id,e.confirmed_at,e.remote_note_id,d.purpose FROM delivery e JOIN draft d ON d.id=e.draft_id
           WHERE d.term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?) AND e.state='confirmed'
           AND e.source IN (SELECT value FROM json_each(?)) ORDER BY e.id""",
        (term_id, term_id, storage.encode(profile_sources(db)))).fetchall()


def known_elsewhere(db, term_id):
    """The word is explained by another Anki profile, so it says nothing about this one."""
    here = storage.encode(profile_sources(db))
    return db.execute(
        """SELECT 1 FROM observation WHERE term_id IN (SELECT id FROM term WHERE id=:term OR merged_into=:term)
           AND source NOT IN (SELECT value FROM json_each(:here))
           UNION ALL SELECT 1 FROM delivery e JOIN draft d ON d.id=e.draft_id
           WHERE d.term_id IN (SELECT id FROM term WHERE id=:term OR merged_into=:term) AND e.state='confirmed'
           AND e.source NOT IN (SELECT value FROM json_each(:here)) LIMIT 1""",
        {"term": term_id, "here": here}).fetchone() is not None


def clean_mappings(mappings):
    if not isinstance(mappings, dict) or not mappings:
        raise ValueError("Choose vocabulary field mappings or explicit exclusions.")
    mappings = {key: dict(mapping) if isinstance(mapping, dict) else mapping
                for key, mapping in mappings.items()}
    for mapping in mappings.values():
        if not isinstance(mapping, dict):
            raise ValueError("Invalid mapping.")
        if mapping.get("exclude") is True:
            continue
        if (not isinstance(mapping.get("field"), str) or not mapping["field"]
                or not isinstance(mapping.get("language"), str)
                or not normalize("word", mapping["language"]).key
                or mapping.get("mode", "text") not in ("text", "cloze")):
            raise ValueError("Choose a field, language and extraction mode.")
        mapping["language"] = normalize("word", mapping["language"]).language
    return mappings


def bind(database, profile, mappings, *, replace_source=False, included_decks=None, expected_revision=None):
    if not isinstance(profile, str) or not profile.strip():
        raise ValueError("Select a profile.")
    if included_decks is not None:
        if not included_decks or any(not isinstance(identifier, str) or
                                    not re.fullmatch(r"[1-9][0-9]{0,18}", identifier)
                                    for identifier in included_decks):
            raise ValueError("Select at least one normal deck for duplicate checking.")
        included_decks = sorted(set(included_decks))
    mappings = clean_mappings(mappings)
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = get_binding(db)
        if expected_revision is not None and expected_revision != (existing["revision"] if existing else 0):
            raise ValueError("Collection mapping changed in another tab. Review it again.")
        known = (existing if existing and existing["profile"] == profile else
                 saved_profiles(db).get(profile, {}).get("binding"))
        keep = bool(known) and not replace_source
        earlier = known["earlier_sources"] if known else []
        value = {"source": known["source"] if keep else str(uuid4()), "profile": profile, "mappings": mappings,
                 "included_decks": included_decks,
                 "earlier_sources": earlier if keep or not known else [known["source"], *earlier],
                 "note_resolutions": known["note_resolutions"] if keep else {}}
        if existing and all(existing[key] == value[key] for key in value):
            return existing
        return write_binding(db, value, existing)


def activate(database, profile):
    """Return to the saved setup of a profile. Its decks and note types stay unusable until a new check."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = get_binding(db)
        if existing and existing["profile"] == profile:
            return existing
        saved = saved_profiles(db).get(profile)
        if not saved:
            return None
        binding = write_binding(db, saved["binding"], existing)
        if saved["target"]:
            storage.set_setting(db, "default_target", {"source": binding["source"], "revision": binding["revision"],
                                                       "target": saved["target"]})
        return binding


def carry_target(db, existing, current):
    """Keep the chosen note type and fields. They are checked against the mapping on every use."""
    saved = db.execute("SELECT value_json FROM settings WHERE key='default_target'").fetchone()
    target = json.loads(saved["value_json"]) if saved else {}
    if target.get("source") == existing["source"] and target.get("revision") == existing["revision"]:
        storage.set_setting(db, "default_target", dict(target, revision=current["revision"]))


def include_deck(database, deck_id):
    """Check a deck this app just made too, when the learner limited the check to some decks."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = get_binding(db)
        if existing["included_decks"] is None or deck_id in existing["included_decks"]:
            return
        value = dict(existing, included_decks=sorted([*existing["included_decks"], deck_id]))
        del value["revision"]
        storage.set_setting(db, "anki_binding", value)
        carry_target(db, existing, get_binding(db))


def leave_profile(db, existing):
    """Save the setup of the profile that was in use, so returning to it needs no work."""
    saved = db.execute("SELECT value_json FROM settings WHERE key='default_target'").fetchone()
    target = json.loads(saved["value_json"]) if saved else {}
    usable = target.get("source") == existing["source"] and target.get("revision") == existing["revision"]
    binding = {key: value for key, value in existing.items() if key != "revision"}
    storage.set_setting(db, "anki_profiles", {**saved_profiles(db), existing["profile"]: {
        "binding": binding, "target": target["target"] if usable else {}}})


def write_binding(db, value, existing, *, note_review=False):
    # Another profile keeps its own source, so its uncertain exports can still be checked after returning.
    switching = bool(existing) and value["profile"] != existing["profile"]
    same_scope = existing and all(existing[key] == value[key]
                                  for key in ("source", "profile", "mappings", "included_decks"))
    if note_review:
        if not same_scope:
            raise ValueError("Note review must preserve the collection binding and scope.")
        if db.execute("SELECT 1 FROM delivery WHERE state='sending'").fetchone():
            raise ValueError("Finish the sending export before reviewing notes.")
    elif switching:
        if db.execute("""SELECT 1 FROM delivery WHERE state='sending'
                         UNION ALL SELECT 1 FROM deck_creation WHERE state='sending'""").fetchone():
            raise ValueError("Wait until the current export finishes.")
        leave_profile(db, existing)
    elif db.execute("SELECT 1 FROM delivery WHERE state IN ('sending','uncertain')").fetchone():
        raise ValueError("Reconcile uncertain exports before changing the binding.")
    if existing and not switching and value["source"] != existing["source"] and db.execute(
            "SELECT 1 FROM deck_creation WHERE state IN ('sending','uncertain')").fetchone():
        raise ValueError("Reconcile uncertain deck creation before replacing the collection source.")
    db.execute("UPDATE delivery SET state='cancelled' WHERE state='ready'")
    db.execute("UPDATE deck_creation SET state='cancelled' WHERE state='ready'")
    db.execute("""UPDATE draft SET state='draft',approved_revision=NULL,revision=revision+1,
                  updated_at=? WHERE state='approved'
                  AND NOT EXISTS (SELECT 1 FROM delivery e WHERE e.draft_id=draft.id
                                  AND e.state IN ('sending','uncertain'))""", (storage.now(),))
    if existing and value["source"] != existing["source"]:
        # Deck and note type IDs can repeat in another collection. Never carry them over.
        db.execute("""UPDATE draft SET target_json='{}' WHERE state='draft'""")
        db.execute("DELETE FROM settings WHERE key='card_designs'")
    storage.set_setting(db, "anki_binding", value)
    current = get_binding(db)
    if existing and value["source"] == existing["source"]:
        carry_target(db, existing, current)
    return current


def set_note_resolution(database, note_id, action, revision, scan_id=None, *, term="", reason=""):
    return set_note_resolutions(database, [note_id], action, revision, scan_id, term=term, reason=reason)


def set_note_resolutions(database, note_ids, action, revision, scan_id=None, *, term="", reason="", limit=100):
    """Review a specific unresolved mapped field, tied to its observed contents."""
    note_ids = list(dict.fromkeys(note_ids))
    if not note_ids or len(note_ids) > limit or (action == "term" and len(note_ids) != 1):
        raise ValueError("Select up to 100 notes for exclusion or one for a manual term.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        binding = get_binding(db)
        if not binding or binding["revision"] != revision:
            raise ValueError("Collection mapping changed. Refresh the review.")
        resolutions = dict(binding["note_resolutions"])
        if action == "restore":
            for note_id in note_ids:
                if note_id not in resolutions:
                    raise ValueError("This note has no saved resolution.")
                del resolutions[note_id]
        elif action in ("term", "exclude"):
            scan = latest_scan(db)
            if (not scan or scan["id"] != scan_id or scan["state"] != "complete"
                    or scan["config_revision"] != revision):
                raise ValueError("Review the unresolved field in the latest complete scan.")
            reason = reason.strip()
            if not reason or len(reason) > 1000:
                raise ValueError("Enter a reason for this note resolution.")
            for note_id in note_ids:
                detail = scan["coverage"].get("issue_details", {}).get(note_id)
                if not detail or not detail.get("fingerprint"):
                    raise ValueError("Resolve the note type mapping or deck scope before reviewing this note.")
                resolution = {"action": action, "fingerprint": detail["fingerprint"], "reason": reason,
                              "at": storage.now(), "scan_id": scan_id, "type_id": detail["type_id"],
                              "field": detail["field"]}
                if action == "term":
                    identity = normalize(term, detail["language"])
                    if not identity.key or identity.warning or len(term) > 32_768:
                        raise ValueError("Enter a valid vocabulary term.")
                    resolution["term"] = identity.display
                resolutions[note_id] = resolution
        else:
            raise ValueError("Unknown note resolution action.")
        value = dict(binding, note_resolutions=resolutions)
        del value["revision"]
        return write_binding(db, value, binding, note_review=True)


def scope_membership(cards, included_decks):
    if included_decks is None:
        return True
    unknown = not cards
    for card in cards:
        if card["kind"] == "filtered":
            if card["home"] is None:
                unknown = True
                continue
            identifier = card["home"]["id"]
        else:
            identifier = card["deck_id"]
        if identifier in included_decks:
            return True
    return None if unknown else False


def expand_scope(snapshot, selected, include_children):
    selected = set(selected)
    if not selected or any(identifier not in snapshot.decks
                           or snapshot.decks[identifier]["kind"] != "normal" for identifier in selected):
        raise ValueError("Select normal decks from the current catalog.")
    if include_children:
        names = [snapshot.decks[identifier]["name"] for identifier in selected]
        selected.update(deck["id"] for deck in snapshot.decks.values() if deck["kind"] == "normal"
                        and any(deck["name"].startswith(name + "::") for name in names))
    return sorted(selected)


def unresolved_detail(snapshot, note, cards, mapping, reason, scoped):
    type_id = note["noteType"]["id"]
    field = mapping.get("field") if mapping else None
    raw = note["fields"].get(field) if field else None
    detail = {"type_id": type_id, "type_name": snapshot.note_types[type_id]["name"],
              "field": field, "reason": reason, "decks": sorted({card["path"] for card in cards}),
              "preview": raw[:1000] if raw is not None else None,
              "preview_truncated": raw is not None and len(raw) > 1000}
    if raw is not None and scoped is True and cards:
        content = {"note_id": note["id"], "type_id": type_id, "mapping": mapping,
                   "raw": raw, "reason": reason,
                   "cards": [{"id": card["card_id"], "deck_id": card["deck_id"],
                              "home_id": card["home"]["id"] if card["home"] else None}
                             for card in sorted(cards, key=lambda card: card["card_id"])]}
        detail["language"] = mapping["language"]
        detail["fingerprint"] = hashlib.sha256(storage.encode(content).encode()).hexdigest()
    return detail


def stage(snapshot, binding):
    if snapshot.profile != binding["profile"]:
        raise AnkiReadError("Unexpected Anki profile.")
    entries = {}
    excluded = set()
    issues = {}
    issue_details = {}
    applied_resolutions = {}
    scope_excluded = set()
    scope_unknown = set()
    for identifier, note in snapshot.notes.items():
        cards = []
        for card_id in note["cardIds"]:
            card = snapshot.cards[card_id]
            deck = snapshot.decks[card["deck"]["id"]]
            cards.append({"card_id": card_id, "deck_id": deck["id"], "path": deck["name"],
                          "kind": deck["kind"], "home": card["homeDeck"]})
        scoped = scope_membership(cards, binding.get("included_decks"))
        if scoped is False:
            scope_excluded.add(identifier)
        elif scoped is None:
            scope_unknown.add(identifier)
        type_id = note["noteType"]["id"]
        mapping = binding["mappings"].get(type_id)
        if mapping and mapping.get("exclude"):
            excluded.add(identifier)
            scope_unknown.discard(identifier)
            continue
        if not mapping:
            if scoped is False:
                excluded.add(identifier)
            else:
                issues[identifier] = "Note type has no mapping."
                issue_details[identifier] = unresolved_detail(snapshot, note, cards, None, issues[identifier], scoped)
            continue
        field = mapping["field"]
        if field not in note["fields"]:
            if scoped is False:
                excluded.add(identifier)
            else:
                issues[identifier] = "Mapped field is missing."
                issue_details[identifier] = unresolved_detail(snapshot, note, cards, mapping, issues[identifier], scoped)
            continue
        raw = note["fields"][field]
        try:
            identity = normalize(extract_field(raw, mapping.get("mode", "text")),
                                 mapping["language"])
            if not identity.key or identity.warning:
                raise ValueError(identity.warning or "Empty vocabulary.")
            if not note["cardIds"]:
                raise ValueError("Note has no cards.")
        except ValueError as exc:
            if scoped is False and cards:
                excluded.add(identifier)
            else:
                detail = unresolved_detail(snapshot, note, cards, mapping, str(exc), scoped)
                resolution = binding.get("note_resolutions", {}).get(identifier)
                if detail.get("fingerprint") and resolution and resolution["fingerprint"] == detail["fingerprint"]:
                    if resolution["action"] == "exclude":
                        excluded.add(identifier)
                        applied_resolutions[identifier] = resolution
                        continue
                    identity = normalize(resolution["term"], mapping["language"])
                    if identity.key and not identity.warning:
                        entries[identifier] = (identity, raw, type_id, storage.encode(cards))
                        applied_resolutions[identifier] = resolution
                        continue
                issues[identifier] = str(exc)
                issue_details[identifier] = detail
            continue
        entries[identifier] = (identity, raw, type_id, storage.encode(cards))
    return entries, excluded, issues, scope_excluded, scope_unknown, issue_details, applied_resolutions


def save_designs(db, note_types):
    """Keep only the latest templates. They are display data, not vocabulary evidence."""
    value = {item["id"]: {"css": item.get("css", ""), "templates": [
        {"front": template.get("questionHtml", ""), "back": template.get("answerHtml", "")}
        for template in item["templates"]]} for item in note_types if item["kind"] == "normal"}
    db.execute("""INSERT INTO settings(key,value_json,revision) VALUES ('card_designs',?,1)
                  ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,revision=settings.revision+1""",
               (storage.encode(value),))


def refresh(database, reader, *, snapshot=None, expected_binding=None, confirmed_count=None, on_read=None):
    """Read and stage outside the transaction. Failed scans retain prior evidence.

    on_read gets the complete read once it is saved.
    """
    with storage.connection(database) as db:
        binding = get_binding(db)
        if not binding:
            raise ValueError("Bind a collection and field mappings first.")
        if expected_binding is not None and binding != expected_binding:
            raise AnkiReadError("Collection binding changed during the read.")
        scan_id = db.execute(
            """INSERT INTO scan(source, started_at, state, config_revision)
               VALUES (?, ?, 'running', ?)""",
            (binding["source"], storage.now(), binding["revision"]),
        ).lastrowid
    try:
        snapshot = snapshot if snapshot is not None else reader.read_snapshot(binding["profile"])
        entries, excluded, issues, scope_excluded, scope_unknown, issue_details, applied_resolutions = stage(snapshot, binding)
        with storage.connection(database) as db:
            db.execute("BEGIN IMMEDIATE")
            current = get_binding(db)
            if current != binding:
                raise AnkiReadError("Mapping or source changed during the scan.")
            if db.execute("SELECT 1 FROM scan WHERE source = ? AND id > ?",
                          (binding["source"], scan_id)).fetchone():
                raise AnkiReadError("A newer scan superseded this read.")
            previous = db.execute(
                "SELECT counts_json FROM scan WHERE source = ? AND state = 'complete' ORDER BY id DESC LIMIT 1",
                (binding["source"],),
            ).fetchone()
            if previous:
                prior_count = json.loads(previous["counts_json"]).get("notes", 0)
                if (prior_count > 0 and len(snapshot.notes) < prior_count / 2
                        and confirmed_count != len(snapshot.notes)):
                    raise CountDropError(prior_count, len(snapshot.notes))
            existing = {row["note_id"]: row for row in db.execute(
                "SELECT * FROM observation WHERE source = ? AND ended_scan IS NULL",
                (binding["source"],))}
            prior_coverages = {}
            for identifier, row in existing.items():
                if identifier not in entries:
                    reason = ("removed_note" if identifier not in snapshot.notes else
                              "excluded" if identifier in excluded else "coverage_unknown")
                    close_interval(db, row["id"], scan_id, reason)
            for identifier, (identity, raw, type_id, decks) in entries.items():
                term = registry.claim_term(db, identity)
                prior = existing.get(identifier)
                if prior and (prior["term_id"], prior["raw_form"], prior["type_id"],
                              prior["decks_json"]) == (term["id"], raw, type_id, decks):
                    db.execute("UPDATE observation SET last_scan = ? WHERE id = ?", (scan_id, prior["id"]))
                    continue
                if prior:
                    if prior["term_id"] != term["id"]:
                        if prior["last_scan"] not in prior_coverages:
                            prior_scan = db.execute("SELECT coverage_json FROM scan WHERE id=?", (prior["last_scan"],)).fetchone()
                            prior_coverages[prior["last_scan"]] = json.loads(prior_scan["coverage_json"])
                        previous_coverage = prior_coverages[prior["last_scan"]]
                        same_mapping = (prior["type_id"] == type_id and
                                        previous_coverage.get("mappings", {}).get(type_id) == binding["mappings"].get(type_id))
                        if registry.canonical_term(db, prior["term_id"])["id"] == term["id"]:
                            reason = "merged_identity"
                        elif not same_mapping or prior["raw_form"] == raw:
                            reason = "changed_evidence"
                        else:
                            reason = "changed_field"
                    else:
                        reason = "changed_evidence"
                    close_interval(db, prior["id"], scan_id, reason)
                db.execute(
                    """INSERT INTO observation(source, note_id, slot, term_id, raw_form, type_id,
                                               decks_json, first_scan, last_scan)
                       VALUES (?, ?, 'headword', ?, ?, ?, ?, ?, ?)""",
                    (binding["source"], identifier, term["id"], raw, type_id, decks,
                     scan_id, scan_id),
                )
            coverage = {"profile": binding["profile"], "excluded_count": len(excluded),
                        "issues": issues, "issue_details": issue_details, "note_resolutions": applied_resolutions,
                        "mappings": binding["mappings"],
                        "included_decks": binding["included_decks"],
                        "catalog": {
                            "decks": list(snapshot.decks.values()),
                            "note_types": [
                                {"id": note_type["id"], "name": note_type["name"],
                                 "kind": note_type["kind"],
                                 "fields": [field["name"] for field in note_type["fields"]],
                                 "template_decks": [template.get("deck") for template in note_type["templates"]]}
                                for note_type in snapshot.note_types.values()
                            ],
                        }}
            counts = {"notes": len(snapshot.notes), "cards": len(snapshot.cards),
                      "mapped": len(entries), "excluded": len(excluded), "unresolved": len(issues),
                      "terms": len({(entry[0].language, entry[0].key) for entry in entries.values()})}
            if binding["included_decks"] is not None:
                counts.update(scope_excluded=len(scope_excluded), scope_unknown=len(scope_unknown))
            db.execute("""UPDATE scan SET state = 'complete', finished_at = ?, coverage_json = ?,
                          counts_json = ? WHERE id = ?""",
                       (storage.now(), storage.encode(coverage), storage.encode(counts), scan_id))
            save_designs(db, snapshot.note_types.values())
            refresh_pending_conflicts(db, scan_id)
    except (AnkiReadError, ValueError, sqlite3.Error, KeyError, TypeError) as exc:
        with storage.connection(database) as db:
            failure = {"error": type(exc).__name__}
            if isinstance(exc, CountDropError):
                failure.update(previous_count=exc.previous, observed_count=exc.observed)
            db.execute("UPDATE scan SET state = 'failed', finished_at = ?, coverage_json = ? WHERE id = ?",
                       (storage.now(), storage.encode(failure), scan_id))
        raise
    if on_read:
        on_read(snapshot)
    return scan_id


def close_interval(db, observation_id, scan_id, reason):
    db.execute("UPDATE observation SET ended_scan = ?, end_reason = ? WHERE id = ?",
               (scan_id, reason, observation_id))


def recover_interrupted(database):
    """A process restart cannot complete an unpublished in-memory scan."""
    with storage.connection(database) as db:
        db.execute("""UPDATE scan SET state='failed',finished_at=?,coverage_json=?
                      WHERE state='running'""",
                   (storage.now(), storage.encode({"error": "InterruptedScan"})))


def observations(db, term_id, *, every_profile=False):
    binding = get_binding(db)
    here = profile_sources(db)
    term_id = registry.canonical_term(db, term_id)["id"]
    rows = db.execute(
        """SELECT o.*, s.finished_at, s.config_revision,
                  json_extract(s.coverage_json,'$.note_resolutions."' || o.note_id || '"') AS resolution_json
           FROM observation o
           JOIN scan s ON s.id = o.last_scan WHERE o.term_id IN
           (SELECT id FROM term WHERE id=? OR merged_into=?)
           AND (? OR o.source IN (SELECT value FROM json_each(?)))
           ORDER BY o.id DESC""", (term_id, term_id, every_profile, storage.encode(here)),
    ).fetchall()
    result = []
    for row in rows:
        cards = json.loads(row["decks_json"])
        same_source = binding and row["source"] == binding["source"]
        result.append(dict(row, decks=cards, other_profile=row["source"] not in here,
                           resolution=json.loads(row["resolution_json"]) if row["resolution_json"] else None,
                           in_scope=scope_membership(cards, binding["included_decks"]) if same_source else True,
                           current=bool(same_source and row["ended_scan"] is None
                                        and row["config_revision"] == binding["revision"])))
    return result


def matching_observations(db, term_id):
    return [row for row in observations(db, term_id) if row["in_scope"] is not False]


def latest_scan(db):
    binding = get_binding(db)
    if not binding:
        return None
    row = db.execute("SELECT * FROM scan WHERE source = ? ORDER BY id DESC LIMIT 1",
                     (binding["source"],)).fetchone()
    if not row:
        return None
    previous = db.execute(
        "SELECT finished_at FROM scan WHERE source = ? AND state = 'complete' ORDER BY id DESC LIMIT 1",
        (binding["source"],)
    ).fetchone()
    return dict(row, coverage=json.loads(row["coverage_json"]), counts=json.loads(row["counts_json"]),
                last_complete=previous["finished_at"] if previous else None)


def refresh_pending_conflicts(db, scan_id):
    rows = db.execute(
        """SELECT DISTINCT d.id, d.term_id, d.purpose FROM draft d JOIN observation o ON o.term_id = d.term_id
           WHERE d.state IN ('draft', 'approved') AND o.ended_scan IS NULL
           AND o.first_scan = ?
           AND NOT EXISTS (SELECT 1 FROM delivery e WHERE e.draft_id=d.id
                           AND e.state IN ('sending','uncertain'))""", (scan_id,)
    ).fetchall()
    for row in rows:
        if not matching_observations(db, row["term_id"]):
            continue
        storage.cancel_ready(db, row["id"])
        db.execute("""UPDATE draft SET state = 'draft', approved_revision = NULL,
                      revision = revision + 1, updated_at = ? WHERE id = ? AND state = 'approved'""",
                   (storage.now(), row["id"]))
        if row["purpose"]:
            continue  # A card for another meaning was made on purpose. The word in Anki is no news for it.
        labeled = {other["id"] for other in db.execute("SELECT id FROM draft WHERE term_id=? AND purpose!=''",
                                                       (row["term_id"],))}
        for occurrence in db.execute(
            "SELECT id, decision_json FROM occurrence WHERE term_id = ? AND state != 'superseded'",
            (row["term_id"],)
        ).fetchall():
            old = json.loads(occurrence["decision_json"])
            if old.get("category") == "new" and old.get("draft_id") not in labeled:
                new = registry.decision("duplicate", "Anki observation found. Review existing work.",
                                        [row["term_id"]], "review", previous=old,
                                        draft_id=old.get("draft_id"))
                db.execute("UPDATE occurrence SET decision_json = ?, state = 'review' WHERE id = ?",
                           (storage.encode(new), occurrence["id"]))

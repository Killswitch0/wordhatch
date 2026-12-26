"""Manual note preparation and revision-bound approval."""

import json
import hashlib
from random import randrange
from uuid import uuid4

from . import storage, sync
from .identity import normalize
from .parsing import MAX_PROMPT


FIELDS = ("term", "ipa", "answer", "example")
SPOKEN = {"audio": "term", "audio_meaning": "answer", "audio_example": "example"}


def fixed_prompt(meta):
    """A picture description that the learner wrote or imported. The local AI never changes it."""
    return meta.get("image", {}).get("prompt_source") in ("manual", "external")


def mark_stale(db, draft_id, changed):
    """Media made from changed text no longer matches the card."""
    slots = [slot for slot, field in SPOKEN.items() if field in changed]
    if "term" in changed or ("answer" in changed and not fixed_prompt(get(db, draft_id)["field_meta"])):
        slots.append("image")
    db.execute("""UPDATE draft_asset SET stale=1 WHERE draft_id=?
                  AND slot IN (SELECT value FROM json_each(?))""", (draft_id, storage.encode(slots)))


def catalog(db):
    binding = sync.get_binding(db)
    if not binding:
        return {"decks": [], "note_types": [], "finished_at": None}
    scan = db.execute("""SELECT coverage_json,finished_at FROM scan WHERE source=?
                        AND config_revision=? AND state='complete' ORDER BY id DESC LIMIT 1""",
                      (binding["source"], binding["revision"])).fetchone()
    if not scan:
        return {"decks": [], "note_types": [], "finished_at": None}
    return dict(json.loads(scan["coverage_json"]).get("catalog", {"decks": [], "note_types": []}),
                finished_at=scan["finished_at"])


def target_choices(db, language=None):
    selected = catalog(db)
    binding = sync.get_binding(db)
    if not binding:
        return {"decks": [], "note_types": [], "fields": []}
    decks = [item for item in selected["decks"] if item["kind"] == "normal" and
             (binding["included_decks"] is None or item["id"] in binding["included_decks"])]
    note_types = []
    for item in selected["note_types"]:
        mapping = binding["mappings"].get(item["id"], {})
        if (item["kind"] == "normal" and not any(item.get("template_decks", []))
                and not mapping.get("exclude") and mapping.get("mode", "text") == "text"
                and mapping.get("field") in item["fields"]
                and (language is None or mapping.get("language") == language)):
            note_types.append(dict(item, vocabulary_field=mapping["field"], language=mapping["language"]))
    return {"decks": decks, "note_types": note_types,
            "fields": sorted({field for item in note_types for field in item["fields"]}),
            "finished_at": selected["finished_at"]}


def get(db, draft_id):
    row = db.execute(
        """SELECT d.*, t.language, t.key, t.display, t.ignored_at FROM draft d
           JOIN term t ON t.id = d.term_id WHERE d.id = ?""", (draft_id,)
    ).fetchone()
    if not row:
        raise ValueError("Unknown draft.")
    from .media import attachments
    return dict(row, fields={**dict.fromkeys(FIELDS, ""), **json.loads(row["fields_json"])}, tags=json.loads(row["tags_json"]),
                target=json.loads(row["target_json"]), field_meta=json.loads(row["field_meta_json"]),
                assets=attachments(db, draft_id),
                alias_keys=[alias["key"] for alias in db.execute("SELECT key FROM term WHERE merged_into=?",
                                                                (row["term_id"],))])


DRAFT_STATES = ("all", "draft", "approved", "rejected", "exported")
BATCH_DRAFTS = """(? IS NULL OR id IN (
    SELECT json_extract(decision_json,'$.draft_id') FROM occurrence
    WHERE batch_id=? AND state!='superseded' AND COALESCE(json_extract(decision_json,'$.action'),'')!='skip'))"""


def list_drafts(database, state="all", page=0, limit=100, *, batch_id=None):
    if state not in DRAFT_STATES:
        raise ValueError("Unknown draft filter.")
    with storage.connection(database) as db:
        ids = db.execute(
            "SELECT id FROM draft WHERE (? = 'all' OR state = ?) AND " + BATCH_DRAFTS +
            " ORDER BY id DESC LIMIT ? OFFSET ?",
            (state, state, batch_id, batch_id, limit, max(0, page) * limit),
        ).fetchall()
        return [get(db, row["id"]) for row in ids]


def matching_selections(database, state, *, batch_id=None):
    if state not in DRAFT_STATES:
        raise ValueError("Unknown draft filter.")
    with storage.connection(database) as db:
        return [(row["id"], row["revision"]) for row in db.execute(
            """SELECT id,revision FROM draft WHERE state IN ('draft','approved')
               AND (?='all' OR state=?) AND """ + BATCH_DRAFTS + " ORDER BY id", (state, state, batch_id, batch_id))]


def selection_fingerprint(selections):
    return hashlib.sha256(storage.encode(selections).encode()).hexdigest()


def next_pending(database, draft_id, *, batch_id=None):
    with storage.connection(database) as db:
        row = db.execute("""SELECT id FROM draft WHERE state='draft' AND id!=? AND """ + BATCH_DRAFTS +
                         " ORDER BY (id<?) DESC,id DESC LIMIT 1", (draft_id, batch_id, batch_id, draft_id)).fetchone()
        return row["id"] if row else None


def without_deck(target):
    return {key: value for key, value in target.items() if key != "deck_id"}


def default_target(db, language=None):
    """The note type and fields for new cards. A deck is chosen for each export and never remembered."""
    row = db.execute("SELECT value_json FROM settings WHERE key='default_target'").fetchone()
    if row:
        value = json.loads(row[0])
        binding = sync.get_binding(db)
        if binding and value.get("source") == binding["source"] and value.get("revision") == binding["revision"]:
            target = without_deck(value.get("target", {}))
            mapping = binding["mappings"].get(target.get("note_type_id"), {})
            if (target and not mapping.get("exclude") and mapping.get("mode", "text") == "text"
                    and mapping.get("field") == target.get("mapping", {}).get("term")
                    and (language is None or mapping.get("language") == language)):
                return target
    return {}


def save_default_target(database, target):
    target = without_deck(target)
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        binding = sync.get_binding(db)
        if not binding:
            raise ValueError("Map the collection first.")
        validate_target(catalog(db), target, binding=binding)
        value = {"source": binding["source"], "revision": binding["revision"], "target": target}
        storage.set_setting(db, "default_target", value)


def assign_target(database, selections, target):
    results = []
    for draft_id, revision in dict.fromkeys(selections):
        try:
            with storage.connection(database) as db:
                draft = get(db, draft_id)
            update(database, draft_id, revision, draft["fields"], draft["tags"], target)
            results.append((draft_id, "Target saved"))
        except ValueError as exc:
            results.append((draft_id, str(exc)))
    return results


def validate_target(selected, target, *, binding=None, language=None):
    """A missing deck is fine here. Export refuses it."""
    if not target:
        return
    deck_id = target.get("deck_id")
    deck = next((d for d in selected["decks"] if d["id"] == deck_id), None)
    note_type = next((t for t in selected["note_types"] if t["id"] == target.get("note_type_id")), None)
    if (deck_id and (not deck or deck["kind"] != "normal")) or not note_type or note_type["kind"] != "normal":
        raise ValueError("Choose a verified normal deck and note type.")
    if any(note_type.get("template_decks", [])):
        raise ValueError("This note type has template deck overrides. Choose another type.")
    mapping = target.get("mapping", {})
    fields = [value for value in mapping.values() if value]
    if (not mapping.get("term") or not mapping.get("answer") or
            len(set(fields)) != len(fields) or not set(fields) <= set(note_type["fields"]) or
            not note_type["fields"] or note_type["fields"][0] not in (mapping["term"], mapping["answer"])):
        raise ValueError("Map distinct fields for each part of the card, including the note type's first field.")
    if binding is not None:
        if deck_id and binding["included_decks"] is not None and deck_id not in binding["included_decks"]:
            raise ValueError("The export deck must be inside the checked collection scope.")
        source_mapping = binding["mappings"].get(note_type["id"], {})
        if (source_mapping.get("field") != mapping["term"] or source_mapping.get("exclude")
                or source_mapping.get("mode", "text") != "text"):
            raise ValueError("Export term field must match the collection vocabulary mapping.")
        if language is not None and source_mapping.get("language") != language:
            raise ValueError("The selected note type is mapped to a different study language.")


def validate_edit(draft, fields, tags):
    if any(not isinstance(fields.get(name), str) or len(fields[name]) > 32_768
           for name in FIELDS):
        raise ValueError("Each field must contain text of up to 32,768 characters.")
    identity = normalize(fields["term"], draft["language"])
    if identity.key not in {draft["key"], *draft["alias_keys"]} or identity.warning:
        raise ValueError("This is a different word now. Press Done to save it as the new word.")
    if (len(tags) > 100 or any(not tag or len(tag) > 100 or any(ch.isspace() for ch in tag)
                              or tag.casefold().startswith("vocabop") for tag in tags)):
        raise ValueError("Use at most 100 space-separated tags without the reserved operation prefix.")


def update(database, draft_id, revision, fields, tags, target, *, autosave=False):
    tags = list(dict.fromkeys(tags))
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = get(db, draft_id)
        if draft["revision"] != revision or draft["state"] not in ("draft", "approved"):
            raise ValueError("Draft changed in another tab. Review the current revision.")
        fields = {name: fields.get(name, draft["fields"][name]) for name in FIELDS}
        storage.guard_term_edits(db, draft["term_id"])
        validate_edit(draft, fields, tags)
        status = "Saved"
        if target or target != draft["target"]:
            try:
                validate_target(catalog(db), target, binding=sync.get_binding(db), language=draft["language"])
            except ValueError:
                if not autosave:
                    raise
                target = draft["target"]
                status = "Target not complete. Text and tags saved; previous target retained."
        if (fields, tags, target) == (draft["fields"], draft["tags"], draft["target"]):
            return (revision, status) if autosave else revision
        storage.cancel_ready(db, draft_id)
        meta = draft["field_meta"]
        for field, value in fields.items():
            if value != draft["fields"].get(field):
                meta[field] = {"source": "manual", "at": storage.now(), "manual_lock": True}
        if fields["term"] != draft["fields"]["term"] and draft["field_meta"].get("ipa", {}).get("source") == "voice":
            fields["ipa"] = fields["ipa"] if fields["ipa"] != draft["fields"]["ipa"] else ""
            if not fields["ipa"]:
                meta.pop("ipa", None)
        mark_stale(db, draft_id, [name for name in FIELDS if fields[name] != draft["fields"][name]])
        db.execute("""UPDATE draft SET fields_json = ?, tags_json = ?, target_json = ?, field_meta_json=?,
                      state = 'draft', approved_revision = NULL, revision = revision + 1,
                      updated_at = ? WHERE id = ?""",
                   (storage.encode(fields), storage.encode(tags), storage.encode(target), storage.encode(meta),
                    storage.now(), draft_id))
        return (revision + 1, status) if autosave else revision + 1


def outdate_picture(db, draft_id, picture):
    """A generated picture must match its description. It goes at once if the description says there is nothing to draw."""
    change = "UPDATE draft_asset SET stale=1" if picture.get("prompt") != "" else "DELETE FROM draft_asset"
    db.execute(change + " WHERE draft_id=? AND slot='image' AND json_extract(provenance_json,'$.source')='generated'",
               (draft_id,))


def describe(database, draft_id, revision, text):
    """Save the learner's own picture description. Empty text brings back the imported one or a new local one."""
    text = text.strip()
    if len(text) > MAX_PROMPT:
        raise ValueError(f"Use a picture description of up to {MAX_PROMPT} characters.")
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = get(db, draft_id)
        if draft["revision"] != revision or draft["state"] not in ("draft", "approved"):
            raise ValueError("Draft changed in another tab. Review the current revision.")
        meta = draft["field_meta"]
        picture = dict(meta.get("image", {}))
        if text == picture.get("prompt", ""):
            return revision
        storage.guard_term_edits(db, draft["term_id"])
        storage.cancel_ready(db, draft_id)
        if text:
            picture.update(prompt=text, prompt_source="manual")
        elif "imported_prompt" in picture:
            picture.update(prompt=picture["imported_prompt"], prompt_source="external")
        else:
            for name in ("prompt", "prompt_for", "prompt_source"):
                picture.pop(name, None)
        if not any(asset["slot"] == "image" for asset in draft["assets"]):
            picture.pop("manual_lock", None)  # Whoever describes a picture wants one again.
        outdate_picture(db, draft_id, picture)
        meta.pop("describe", None)
        db.execute("""UPDATE draft SET field_meta_json=?,state='draft',approved_revision=NULL,revision=revision+1,
                      updated_at=? WHERE id=?""", (storage.encode(dict(meta, image=picture)), storage.now(), draft_id))
        return revision + 1


# A new picture beside the current one. It is kept in the field meta, and the card changes only when the learner chooses it.

def shown_picture(draft):
    return next((asset for asset in draft["assets"] if asset["slot"] == "image" and not asset["stale"]), None)


def redescribed(meta):
    """Whether an assistant was asked for a better description of a picture that the card already has."""
    return bool(meta.get("describe", {}).get("redo"))


def set_trial(db, draft_id, trial):
    meta = get(db, draft_id)["field_meta"]
    picture = {name: value for name, value in meta.get("image", {}).items() if name != "trial"}
    if redescribed(meta):
        del meta["describe"]  # The learner decided, or the new description is here.
    meta["image"] = {**picture, "trial": trial} if trial else picture
    db.execute("UPDATE draft SET field_meta_json=? WHERE id=?", (storage.encode(meta), draft_id))


def new_trial(prompt, source=None):
    """With a source, the description is new too and is saved together with the picture."""
    return {"id": str(uuid4()), "prompt": prompt, "seed": randrange(2**32), **({"prompt_source": source} if source else {})}


def try_picture(database, draft_id, text=None):
    """Draw another picture, from the same description or from the learner's text. Empty text means the imported one."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = get(db, draft_id)
        if draft["state"] not in ("draft", "approved", "exported"):
            raise ValueError("This card was removed.")
        picture = draft["field_meta"].get("image", {})
        last = picture.get("trial", {})
        if text is None:
            trial = new_trial(last.get("prompt") or picture.get("prompt") or draft["fields"]["term"], last.get("prompt_source"))
        else:
            text = text.strip()
            if len(text) > MAX_PROMPT:
                raise ValueError(f"Use a picture description of up to {MAX_PROMPT} characters.")
            source = "manual" if text else "external"
            text = text or picture.get("imported_prompt") or picture.get("prompt", "")
            if last and text == last.get("prompt"):
                return
            trial = new_trial(text, source) if text and text != picture.get("prompt") else None
        set_trial(db, draft_id, trial)


def waiting_trials(database):
    with storage.connection(database) as db:
        return [get(db, row["id"]) for row in db.execute(
            """SELECT id FROM draft WHERE state IN ('draft','approved','exported')
               AND json_extract(field_meta_json,'$.image.trial.prompt') IS NOT NULL
               AND json_extract(field_meta_json,'$.image.trial.digest') IS NULL
               AND json_extract(field_meta_json,'$.image.trial.error') IS NULL ORDER BY updated_at,id""").fetchall()]


def finish_trial(database, draft_id, identifier, result):
    """Add the drawn picture or the error, unless the learner went on to something else meanwhile."""
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        meta = get(db, draft_id)["field_meta"]
        trial = meta.get("image", {}).get("trial", {})
        if trial.get("id") == identifier:
            trial.update(result)
            db.execute("UPDATE draft SET field_meta_json=? WHERE id=?", (storage.encode(meta), draft_id))


def use_trial(database, draft_id, revision):
    """Put the new picture on the card, together with its description."""
    from .media import attach_asset
    with storage.connection(database) as db:
        draft = get(db, draft_id)
    if draft["state"] == "exported":
        raise ValueError("This card is in Anki. Save the picture and put it on the note there.")
    trial = draft["field_meta"].get("image", {}).get("trial", {})
    if not trial.get("digest"):
        raise ValueError("There is no new picture to use.")
    revision = attach_asset(database, draft_id, revision, "image", trial["digest"],
                            {"source": "generated", "recipe_key": trial["recipe_key"]}, trial["recipe_key"])
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        meta = get(db, draft_id)["field_meta"]
        picture = meta.get("image", {})
        if picture.get("trial", {}).get("id") != trial["id"]:
            return revision
        del picture["trial"]
        picture.pop("manual_lock", None)
        if trial.get("prompt_source"):
            picture.update(prompt=trial["prompt"], prompt_source=trial["prompt_source"])
            if trial["prompt_source"] == "external":
                picture["imported_prompt"] = trial["prompt"]
        if redescribed(meta):
            del meta["describe"]
        db.execute("UPDATE draft SET field_meta_json=? WHERE id=?", (storage.encode(dict(meta, image=picture)), draft_id))
    return revision


def drop_trial(database, draft_id):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        set_trial(db, draft_id, None)


def approval_error(db, draft):
    if draft["ignored_at"]:
        return "Restore ignored vocabulary before approving."
    if not draft["fields"]["term"].strip() or not draft["fields"]["answer"].strip():
        return "Enter a term and a useful answer."
    if any(asset["stale"] for asset in draft["assets"]):
        return "Review, replace or remove stale media before approving."
    try:
        validate_edit(draft, draft["fields"], draft["tags"])
        validate_target(catalog(db), draft["target"], binding=sync.get_binding(db), language=draft["language"])
    except ValueError as exc:
        return str(exc)
    observed = sync.matching_observations(db, draft["term_id"])
    receipt = sync.receipts(db, draft["term_id"])
    from .registry import AGAIN_REASON, offline_anki_evidence
    if draft["reason"] == AGAIN_REASON and any(row["current"] for row in observed):
        return "This word is back in Anki. Remove this card, or it would be there twice."
    if (observed or receipt or offline_anki_evidence(db, draft["term_id"])) and not (draft["purpose"] and draft["reason"]):
        return "Anki history conflicts with this default draft. Choose a separate purpose."
    if db.execute("""SELECT 1 FROM delivery e JOIN draft d ON d.id=e.draft_id
                     WHERE d.term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
                     AND e.state IN ('sending','uncertain')""", (draft["term_id"], draft["term_id"])).fetchone():
        return "Resolve the uncertain export before approving related work."
    active_encounter = db.execute(
        """SELECT 1 FROM occurrence WHERE term_id IN (SELECT id FROM term WHERE id=? OR merged_into=?)
           AND state != 'superseded' AND COALESCE(json_extract(decision_json,'$.action'),'')!='skip'""", (draft["term_id"], draft["term_id"]),
    ).fetchone()
    if not active_encounter and not observed:
        return "The encounter was corrected or reinterpreted. Review the original work."
    if not draft["purpose"]:
        rows = db.execute(
            """SELECT decision_json FROM occurrence WHERE term_id IN
               (SELECT id FROM term WHERE id=? OR merged_into=?) AND state='review'""",
            (draft["term_id"], draft["term_id"]),
        ).fetchall()
        if any(json.loads(row["decision_json"])["category"] == "possible" for row in rows):
            return "Resolve the possible duplicate before approving."
        from .registry import related_ids
        acknowledged = set()
        for row in db.execute("""SELECT decision_json FROM occurrence WHERE term_id IN
                              (SELECT id FROM term WHERE id=? OR merged_into=?) AND state='decided'""",
                              (draft["term_id"], draft["term_id"])):
            acknowledged.update(json.loads(row["decision_json"]).get("acknowledged_matches", []))
        unasked = set(related_ids(db, draft["term_id"])) - acknowledged
        if unasked and db.execute("""SELECT 1 FROM draft WHERE state='exported' AND term_id IN
                                     (SELECT id FROM term WHERE id=? OR merged_into=?)""", (draft["term_id"], draft["term_id"])).fetchone():
            # The learner already wanted this card beside the words known here. Only foreign notes of this profile are news.
            unasked = {other for other in unasked if sync.matching_observations(db, other) and not sync.receipts(db, other)}
        if unasked:
            return "Review newly related vocabulary before approving."
    return None


def approve_one(db, draft_id, revision):
    draft = get(db, draft_id)
    if draft["revision"] != revision or draft["state"] not in ("draft", "approved"):
        raise ValueError("Draft changed. Review the current revision.")
    error = approval_error(db, draft)
    if error:
        raise ValueError(error)
    db.execute("""UPDATE draft SET state = 'approved', approved_revision = revision,
                  updated_at = ? WHERE id = ?""", (storage.now(), draft_id))


def approve(database, selections):
    outcomes = []
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        for draft_id, revision in dict.fromkeys(selections):
            try:
                approve_one(db, draft_id, revision)
                outcomes.append((draft_id, "Approved"))
            except ValueError as exc:
                outcomes.append((draft_id, str(exc)))
    return outcomes


def reject(database, draft_id, revision):
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = get(db, draft_id)
        storage.guard_term_edits(db, draft["term_id"])
        storage.cancel_ready(db, draft_id)
        row = db.execute("""UPDATE draft SET state = 'rejected', approved_revision = NULL,
                            revision = revision + 1, updated_at = ?
                            WHERE id = ? AND revision = ? AND state IN ('draft','approved')""",
                         (storage.now(), draft_id, revision))
        if row.rowcount != 1:
            raise ValueError("Draft changed. Review the current revision.")


def reopen(database, draft_id, revision):
    from .registry import AGAIN_REASON, canonical_term
    with storage.connection(database) as db:
        db.execute("BEGIN IMMEDIATE")
        draft = get(db, draft_id)
        if draft["revision"] != revision or draft["state"] != "rejected":
            raise ValueError("Draft changed. Review the current revision.")
        term = canonical_term(db, draft["term_id"])
        storage.guard_term_edits(db, term["id"])
        if term["id"] != draft["term_id"] or term["ignored_at"]:
            raise ValueError("Review the canonical term and restore it before reopening work.")
        if db.execute("""SELECT 1 FROM draft WHERE term_id IN
            (SELECT id FROM term WHERE id=? OR merged_into=?) AND purpose=?
            AND state IN ('draft','approved')""",
                      (term["id"], term["id"], draft["purpose"])).fetchone() or any(
                          draft["reason"] != AGAIN_REASON and row["purpose"] == draft["purpose"]
                          for row in sync.receipts(db, term["id"])):
            raise ValueError("This purpose already has active or exported work.")
        db.execute("""UPDATE draft SET state='draft',revision=revision+1,updated_at=?
                      WHERE id=?""", (storage.now(), draft_id))

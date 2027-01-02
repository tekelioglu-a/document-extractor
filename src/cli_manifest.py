"""Purpose
=======
Read and validate an existing source manifest or generate one if absent.
Both 'dex manifest' and 'dex run' use manifest(). Never overwrite an
existing manifest, modify documents, perform OCR or invent bibliographic data.

Manifest format (NSFConnector Stage 1m, schema 11)
================================================
UTF-8 JSON: one database object containing documents[], issues[], summary.
UTF-8 JSONL: the same database header, one document record per document,
one record per child, issue records, then a final summary record. The
replica_id and unid associate children with their document, not line order.
Both forms carry identical information; null means unavailable.

Database header:
    type="database", schema=11, connector_version (string or null),
    replica_id (16 uppercase hex digits), access ("local", "remote" or
    "filesystem"), mode="export", database_path (source path), title,
    view, form_filter (strings or null), keep_dxl (bool),
    icon_max_width_px, icon_max_height_px (integers or null),
    publication_utc_offset (signed HH:MM string or null),
    render_pdf_figures (bool).

Document record:
    type="document", replica_id, unid (32 uppercase hex digits), note_id
    (8 hex digits or null), sequence (integer or null), sequence_time
    (Notes timestamp or null), parent_unid (UNID or null/empty), sealed
    (bool or null), metadata and metadata_types (objects).
    Metadata keys: Form, Subject, Categories, Authors, Institutions,
    Publishers, DatePublished, Keywords, Abstract, Review Status, Rating.
    Metadata values retain native strings, numbers, lists or null; dates
    retain the connector's YYYY-MM-DD or timestamp strings unchanged.
    metadata_types maps field names to Notes type numbers or null.
    JSON nests the following five arrays inside each document.

Child records (all have type, replica_id, unid, note_id, sequence,
sequence_time, status, file and actual_bytes):
    body[] / type="body": body_index, item_type, notes_value_bytes.
    images[] / type="image": image_index, body_index, source_item_index,
        source_offset, extension, media_type, width_px, height_px.
    body_html[] / type="body_html": html_index, source_body_items,
        scope, encoding; optional figure_preview object with status,
        source_attachment_index, page, file, actual_bytes, width_px,
        height_px (rendered preview), or reason when not rendered.
    body_dxl[] / type="body_dxl": dxl_index, source_body_items, scope,
        encoding, attachments_embedded.
    attachments[] / type="attachment": attachment_index, filename,
        extension (original suffix without dot or null), stored_filename,
        filename_adjusted (bool), declared_bytes (integer or null).
    Indices are positive integers; sizes are byte counts. Exported
    records have status="exported", a source-relative POSIX file path
    and actual_bytes. Non-exported records may have null file/size,
    reason and notes_status; preserve all such records as given.

Issue record:
    type="issue", replica_id, unid, note_id, reason, notes_status.

Summary record:
    type="summary", complete and limited (bools); integer counters for
    the view, documents, attachments, body, images, HTML, XML, PDFs,
    figure previews and issues. SUMMARY_COUNTERS below lists every
    schema-11 counter by its exact name.

Ordinary filesystem input:
    Same schema and field names, with access="filesystem". One document
    per regular file, represented by one attachment. The replica_id and
    unid are deterministic local identifiers, NOT actual Notes IDs.
    database_path is the source directory; connector_version, native Note
    IDs/revisions, bibliographic metadata and unknown Notes settings are
    null. NSF-only counters are zero. No distinction by file extension
    except the PDF totals; source files are not copied or renamed.
    Relative paths allow moving a source collection together with its
    manifest. Generated IDs stay unchanged on reuse; a newly generated
    manifest in another root may have different IDs.

Validation covers schema, document relationships, unique safe relative
paths, record sizes and inventory counters, not the bytes of the listed
files. Only complete, unlimited exports are accepted. Older incompatible
schemas fail explicitly. Existing JSON/JSONL are never rewritten.
"""

from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import sys

# One authoritative mapping from JSONL record type to JSON array and index.
ROLES = {
    "body": ("body", "body_index"),
    "image": ("images", "image_index"),
    "body_html": ("body_html", "html_index"),
    "body_dxl": ("body_dxl", "dxl_index"),
    "attachment": ("attachments", "attachment_index"),
}
GROUPS = tuple(group for group, _ in ROLES.values())
METADATA = ("Form", "Subject", "Categories", "Authors", "Institutions",
            "Publishers", "DatePublished", "Keywords", "Abstract", "Review Status", "Rating")
SUMMARY_COUNTERS = """
view_document_entries unique_view_documents form_skipped documents_visited
attachments_found attachments_exported body_items_found body_items_exported
body_items_filtered nonfile_objects images_found images_exported images_filtered
attachment_icons_filtered body_html_found body_html_exported body_html_filtered
image_refs_skipped body_dxl_found body_dxl_exported pdfs_found pdfs_exported
figures_rendered figures_skipped_multipage figure_failures attachment_names_adjusted issues
""".split()


## @brief Reject invalid input, including when Python is run with -O.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param condition Boolean condition required to validate the manifest record.
# @param message Diagnostic text to show when the validation condition fails.
# @return None; effects are applied to the explicitly provided state or destination.
def require(condition, message):
    """Reject invalid input, including when Python is run with -O."""
    if not condition:
        raise ValueError(message)


## @brief A document is identified by both replica and universal ID.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param record Registered document, glyph or dependency record for this operation.
# @return Tuple of the computed values in the order established by the implementation.
def identity(record):
    """A document is identified by both replica and universal ID."""
    return record["replica_id"], record["unid"]


## @brief Reassemble the JSON tree without relying on adjacent record order.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param path File path or physical path record for the current operation.
# @return Manifest records decoded from the supplied JSON Lines file.
def from_jsonl(path):
    """Reassemble the JSON tree without relying on adjacent record order."""
    with path.open(encoding="utf-8-sig") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    require(len(rows) >= 2 and all(isinstance(row, dict) for row in rows),
            "Invalid JSONL records")
    tree = dict(rows[0], documents=[], issues=[], summary=rows[-1])
    docs = {}
    for row in rows[1:-1]:
        if row["type"] == "document":
            key = identity(row)
            require(key not in docs, f"Duplicate document: {key}")
            docs[key] = dict(row, **{group: [] for group in GROUPS})
            tree["documents"].append(docs[key])
    for row in rows[1:-1]:
        kind = row["type"]
        if kind == "issue":
            tree["issues"].append(row)
        elif kind != "document":
            require(kind in ROLES and identity(row) in docs, f"Orphan or unknown record: {kind}")
            docs[identity(row)][ROLES[kind][0]].append(row)
    return tree


## @brief Flatten the same tree, retaining all record fields and child metadata.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param tree Root of the semantic or scene tree to traverse.
# @return Yields the matching records in traversal order; does not return a materialized collection.
def to_jsonl(tree):
    """Flatten the same tree, retaining all record fields and child metadata."""
    yield {k: v for k, v in tree.items() if k not in ("documents", "issues", "summary")}
    for doc in tree["documents"]:
        yield {k: v for k, v in doc.items() if k not in GROUPS}
        for group in GROUPS:
            yield from doc[group]
    yield from tree["issues"]
    yield tree["summary"]


## @brief Calculate shared, checkable summary counters from actual records.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param tree Root of the semantic or scene tree to traverse.
# @return Counts of manifest records by the requested grouping.
def counts(tree):
    """Calculate shared, checkable summary counters from actual records."""
    rows = [child for doc in tree["documents"] for group in GROUPS for child in doc[group]]
    found = Counter(row["type"] for row in rows)
    exported = Counter(row["type"] for row in rows if row["status"] == "exported")
    result = {"documents_visited": len(tree["documents"]), "issues": len(tree["issues"]),
              "figures_rendered": sum(row.get("figure_preview", {}).get("status") == "rendered" for row in rows)}
    for role, prefix in (("attachment", "attachments"), ("body", "body_items"),
                         ("image", "images"), ("body_html", "body_html"), ("body_dxl", "body_dxl")):
        result[prefix + "_found"] = found[role]
        result[prefix + "_exported"] = exported[role]
    pdfs = [r for r in rows if r["type"] == "attachment" and r["filename"].lower().endswith(".pdf")]
    result.update(pdfs_found=len(pdfs), pdfs_exported=sum(r["status"] == "exported" for r in pdfs))
    return result


## @brief Validate the common schema and refuse duplicate or unsafe ownership.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param tree Root of the semantic or scene tree to traverse.
# @return Validated manifest structure or a rejected input exception.
def validate(tree):
    """Validate the common schema and refuse duplicate or unsafe ownership."""
    require(isinstance(tree, dict) and tree.get("type") == "database",
            "Expected NSFConnector-compatible database object")
    require(tree["mode"] == "export" and tree["summary"]["type"] == "summary"
            and tree["summary"]["complete"] is True and tree["summary"]["limited"] is False,
            "Manifest must describe a complete, unlimited export")
    replica = tree["replica_id"]
    require(isinstance(replica, str) and re.fullmatch(r"[0-9A-F]{16}", replica), "Invalid replica ID")
    require(all(isinstance(tree[group], list) for group in ("documents", "issues")), "Invalid document/issue list")
    docs, paths = set(), set()

    ## @brief Exported files must have a unique, confined, relative path and size.
    # @details Preserve source paths and metadata so extraction can resolve the exact document.
    # @param row One row of physical glyphs or the zero-based row index where applicable.
    # @return None; effects are applied to the explicitly provided state or destination.
    def check_file(row):
        """Exported files must have a unique, confined, relative path and size."""
        name, size = row["file"], row["actual_bytes"]
        require(isinstance(name, str) and name and "\\" not in name and "\0" not in name
                and not PureWindowsPath(name).drive and not PurePosixPath(name).is_absolute()
                and all(part not in ("", ".", "..") for part in name.split("/"))
                and name.casefold() not in ("manifest.json", "manifest.jsonl"),
                f"Unsafe file path: {name!r}")
        require(name.casefold() not in paths and type(size) is int and size >= 0,
                f"Duplicate path or invalid file size: {name}")
        paths.add(name.casefold())

    for doc in tree["documents"]:
        key = identity(doc)
        require(doc["type"] == "document" and key[0] == replica
                and isinstance(key[1], str) and re.fullmatch(r"[0-9A-F]{32}", key[1])
                and key not in docs, f"Invalid or duplicate document: {key}")
        docs.add(key)
        require(isinstance(doc["metadata"], dict) and isinstance(doc["metadata_types"], dict),
                f"Invalid metadata: {key}")
        for role, (group, index_key) in ROLES.items():
            indices = set()
            require(isinstance(doc[group], list), f"Invalid {group}: {key}")
            for child in doc[group]:
                index = child[index_key]
                require(child["type"] == role and identity(child) == key
                        and type(index) is int and index > 0 and index not in indices,
                        f"Invalid or duplicate {role} index: {key}/{index}")
                indices.add(index)
                if child["status"] == "exported":
                    check_file(child)
                preview = child.get("figure_preview", {})
                if preview.get("status") == "rendered":
                    require(role == "body_html" and any(
                        a["attachment_index"] == preview["source_attachment_index"]
                        and a["status"] == "exported" for a in doc["attachments"]), "Orphan figure preview")
                    check_file(preview)
    for counter in SUMMARY_COUNTERS:
        require(type(tree["summary"][counter]) is int and tree["summary"][counter] >= 0,
                f"Invalid summary counter: {counter}")
    for counter, expected in counts(tree).items():
        require(tree["summary"][counter] == expected, f"Incorrect summary counter: {counter}")
    return tree


## @brief Inventory ordinary files as schema-11 documents without Notes assertions.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param root Root or anchor record within the current scope.
# @return Generated manifest data for the input directory.
def generate(root):
    """Inventory ordinary files as schema-11 documents without Notes assertions."""
    replica = sha256(str(root).encode("utf-8")).hexdigest()[:16].upper()
    tree = dict(type="database", schema=11, connector_version=None, replica_id=replica,
                access="filesystem", mode="export", database_path=str(root), title=None,
                view=None, form_filter=None, keep_dxl=False, icon_max_width_px=None,
                icon_max_height_px=None, publication_utc_offset=None, render_pdf_figures=False,
                documents=[], issues=[])

    ## @brief Never silently omit an unreadable directory.
    # @details Preserve source paths and metadata so extraction can resolve the exact document.
    # @param error Exception or diagnostic result supplied by the failed operation.
    # @return None; effects are applied to the explicitly provided state or destination.
    def fail(error):
        """Never silently omit an unreadable directory."""
        raise error

    for base, dirs, files in os.walk(root, onerror=fail):
        # Do not follow symbolic directories or files; warn about exclusions.
        for name in sorted(dirs):
            if (Path(base) / name).is_symlink():
                print(f"[manifest] Skipped symbolic directory: {Path(base) / name}", file=sys.stderr)
                dirs.remove(name)
        dirs.sort()
        for name in sorted(files):
            path = Path(base) / name
            if path.parent == root and name in ("manifest.json", "manifest.jsonl"):
                continue
            if path.is_symlink() or not path.is_file():
                print(f"[manifest] Skipped non-regular or symbolic file: {path}", file=sys.stderr)
                continue
            relative = path.relative_to(root).as_posix()
            unid = sha256(f"{replica}\0{relative}".encode("utf-8")).hexdigest()[:32].upper()
            common = dict(replica_id=replica, unid=unid, note_id=None, sequence=None, sequence_time=None)
            doc = dict(common, type="document", parent_unid=None, sealed=None,
                       metadata=dict.fromkeys(METADATA), metadata_types=dict.fromkeys(METADATA),
                       **{group: [] for group in GROUPS})
            doc["attachments"].append(dict(common, type="attachment", attachment_index=1,
                filename=name, extension=path.suffix[1:] or None, stored_filename=name,
                filename_adjusted=False, declared_bytes=None, status="exported",
                file=relative, actual_bytes=path.stat().st_size))
            tree["documents"].append(doc)
    tree["summary"] = dict.fromkeys(SUMMARY_COUNTERS, 0)
    tree["summary"].update(counts(tree), type="summary", complete=True, limited=False)
    return validate(tree)


## @brief Single entry point: reuse, or generate and save both representations.
# @details Preserve source paths and metadata so extraction can resolve the exact document.
# @param source Input document, source path or source metadata identifier.
# @return Validated or newly generated manifest tree.
def manifest(source):
    """Single entry point: reuse, or generate and save both representations."""
    root = Path(source).resolve()
    require(root.is_dir(), "Source must be a directory")
    paths = [root / name for name in ("manifest.json", "manifest.jsonl")]
    existing = []
    for path in paths:
        if path.exists() or path.is_symlink():
            require(path.is_file() and not path.is_symlink(), f"Not a regular manifest: {path}")
            tree = json.loads(path.read_text(encoding="utf-8-sig")) if path.suffix == ".json" else from_jsonl(path)
            try:
                existing.append(validate(tree))
            except (ValueError, KeyError, TypeError) as error:
                raise ValueError(f"{path}: {error}") from error
    if existing:
        require(len(existing) == 1 or existing[0] == existing[1], "manifest.json and manifest.jsonl disagree")
        tree, action = existing[0], "Reused"
    else:
        tree, action = generate(root), "Generated"
        # Exclusive creation ensures a manifest cannot be accidentally overwritten.
        with paths[0].open("x", encoding="utf-8") as stream:
            json.dump(tree, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        with paths[1].open("x", encoding="utf-8") as stream:
            for row in to_jsonl(tree):
                stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"[manifest] {action} {len(tree['documents'])} document(s): {root}")
    return tree

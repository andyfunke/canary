"""Canary: independently declared placement, actual read, effect and capture matrix."""
from __future__ import annotations

import argparse
import ast
import base64
from contextlib import contextmanager
import hashlib
import json
import os
import threading
from pathlib import Path
import sqlite3
import sys


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def identity(kind, semantic):
    """Exact Supergit ecta:v1 mint; the slug encodes a stable semantic tuple."""
    slug = digest(canonical(semantic))
    full = digest(f"ecta:v1|canary|{kind}|{slug}".encode("utf-8"))
    return {"key": "canary:" + full[:20], "full_identity": full,
            "namespace": "canary", "kind": kind, "slug": slug, "semantic": semantic}


class Canary:
    """Durable capture registry. It observes; it never grants the underlying work."""

    def __init__(self, directory, authority, run_id):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "canary.sqlite"
        self.authority = authority
        self.run_id = run_id
        self.observer_gaps = []
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS context(id INTEGER PRIMARY KEY, payload BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS placements(key TEXT, revision TEXT, payload BLOB NOT NULL,
                    PRIMARY KEY(key, revision));
                CREATE TABLE IF NOT EXISTS current_placements(key TEXT PRIMARY KEY,
                    revision TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts(consumer TEXT, attempt INTEGER,
                    payload BLOB NOT NULL, PRIMARY KEY(consumer, attempt));
                CREATE TABLE IF NOT EXISTS expected(consumer TEXT, attempt INTEGER, key TEXT,
                    revision TEXT, payload BLOB NOT NULL, PRIMARY KEY(consumer, attempt, key));
                CREATE TABLE IF NOT EXISTS reads(key TEXT PRIMARY KEY, consumer TEXT,
                    producer TEXT, attempt INTEGER, site TEXT, payload BLOB NOT NULL,
                    raw BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS conflicts(key TEXT, revision TEXT, payload BLOB NOT NULL,
                    raw BLOB NOT NULL, PRIMARY KEY(key, revision));
                CREATE TABLE IF NOT EXISTS qualifications(key TEXT, revision TEXT, payload BLOB NOT NULL,
                    PRIMARY KEY(key, revision));
                CREATE TABLE IF NOT EXISTS outbox(key TEXT PRIMARY KEY, payload BLOB NOT NULL,
                    delivered INTEGER NOT NULL DEFAULT 0);
            """)
            context = canonical({"authority": authority, "run_id": run_id})
            old = db.execute("SELECT payload FROM context WHERE id=1").fetchone()
            if old and old[0] != context:
                raise ValueError("Canary run/authority does not match its registry")
            db.execute("INSERT OR IGNORE INTO context VALUES(1,?)", (context,))

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _outbox(self, db, kind, payload):
        record = {"kind": kind, "authority": self.authority, "run_id": self.run_id,
                  "data": payload}
        raw = canonical(record)
        db.execute("INSERT OR IGNORE INTO outbox(key,payload) VALUES(?,?)", (digest(raw), raw))

    def declare(self, consumer, producer, *, site="input", revision=None, multiplicity=1,
                guard="applicable", predecessors=(), metadata=None):
        with self.transaction() as db:
            return self._declare(db, consumer, producer, site=site, revision=revision,
                                 multiplicity=multiplicity, guard=guard,
                                 predecessors=predecessors, metadata=metadata)

    def _declare(self, db, consumer, producer, *, site="input", revision=None, multiplicity=1,
                 guard="applicable", predecessors=(), metadata=None):
        if not all(isinstance(v, str) and v for v in (consumer, producer, site)):
            raise ValueError("Placement requires stable consumer, producer and site")
        if multiplicity is not None and (type(multiplicity) is not int or multiplicity < 0):
            raise ValueError("Expected multiplicity must be independently specified")
        if guard not in ("applicable", "excluded", "blocked", "unknown", "outside"):
            raise ValueError("Unknown guard disposition")
        key = identity("placement", [consumer, producer, site])
        record = {**key, "authority": self.authority, "consumer": consumer,
                  "producer": producer, "site": site, "source_revision": revision,
                  "multiplicity": multiplicity, "guard": guard,
                  "predecessors": list(predecessors), "metadata": metadata or {}}
        raw = canonical(record)
        selected = digest(raw)
        old = db.execute("SELECT payload FROM placements WHERE key=? LIMIT 1",
                         (key["key"],)).fetchone()
        if old and json.loads(old[0])["full_identity"] != key["full_identity"]:
            raise ValueError("Supergit placement key collision")
        db.execute("INSERT OR IGNORE INTO placements VALUES(?,?,?)", (key["key"], selected, raw))
        db.execute("INSERT INTO current_placements VALUES(?,?) ON CONFLICT(key) DO UPDATE SET revision=excluded.revision",
                   (key["key"], selected))
        self._outbox(db, "expected-placement", {**record, "revision": selected})
        return key["key"]

    def interpolate(self, placements):
        """Atomically register the independently derived expected placement population."""
        with self.transaction() as db:
            return [self._declare(db, **record) for record in placements]

    @staticmethod
    def _active(db):
        return [(key, revision, json.loads(raw)) for key, revision, raw in db.execute(
            "SELECT p.key,p.revision,p.payload FROM placements p "
            "JOIN current_placements c ON c.key=p.key AND c.revision=p.revision")]

    def register_attempt(self, consumer, attempt, dependencies, *, fence=None, revision=None):
        if type(attempt) is not int or attempt < 1:
            raise ValueError("Attempt must be a positive dynamic identity")
        record = {"consumer": consumer, "attempt": attempt, "fence": fence,
                  "source_revision": revision, "dependencies": dict(dependencies)}
        raw = canonical(record)
        with self.transaction() as db:
            old = db.execute("SELECT payload FROM attempts WHERE consumer=? AND attempt=?",
                             (consumer, attempt)).fetchone()
            if old:
                if old[0] != raw:
                    raise ValueError("Attempt identity conflicts with its frozen input or fence")
                return
            db.execute("INSERT INTO attempts VALUES(?,?,?)", (consumer, attempt, raw))
            for key, selected, placement in self._active(db):
                if placement["consumer"] != consumer:
                    continue
                occurrence = identity("occurrence", [self.run_id, key, selected, attempt])
                expected = {**placement, "placement_key": key, "placement_revision": selected,
                            "occurrence_key": occurrence["key"], "occurrence_identity": occurrence,
                            "attempt": attempt, "fence": fence, "attempt_revision": revision,
                            "expected_digest": dependencies.get(placement["producer"])}
                db.execute("INSERT INTO expected VALUES(?,?,?,?,?)",
                           (consumer, attempt, key, selected, canonical(expected)))
                self._outbox(db, "expected-occurrence", expected)
            self._outbox(db, "attempt", record)

    def observe_read(self, consumer, producer, attempt, raw, *, kind="actual", ordinal=1,
                     reader=None, fence=None, site="input", witness=None):
        if not isinstance(raw, bytes):
            raise TypeError("Observe exact bytes at the consuming boundary")
        if kind not in ("actual", "transport", "independent", "unknown"):
            raise ValueError("Unknown observation kind")
        if type(ordinal) is not int or ordinal < 1:
            raise ValueError("Actual read ordinal must be a positive integer")
        reader = consumer if reader is None else reader
        placement = identity("placement", [consumer, producer, site])
        event = identity("receipt", [self.run_id, placement["key"], attempt, ordinal, kind])
        receipt = event["key"]
        with self.transaction() as db:
            row = db.execute("SELECT payload FROM expected WHERE consumer=? AND attempt=? AND key=?",
                             (consumer, attempt, placement["key"])).fetchone()
            selected = json.loads(row[0]) if row else None
            latest = db.execute("SELECT MAX(attempt) FROM attempts WHERE consumer=?", (consumer,)).fetchone()[0]
            actual_digest = digest(raw)
            reasons = []
            if selected is None:
                reasons.append("unexpected-placement")
            else:
                if selected["guard"] in ("excluded", "outside", "blocked"):
                    reasons.append("guard")
                if selected["expected_digest"] != actual_digest:
                    reasons.append("input-digest")
                if selected["fence"] != fence:
                    reasons.append("fence")
                current = db.execute("SELECT revision FROM current_placements WHERE key=?", (placement["key"],)).fetchone()
                if current is None or current[0] != selected["placement_revision"]:
                    reasons.append("stale-placement")
            if reader != consumer:
                reasons.append("reader")
            if latest != attempt:
                reasons.append("stale-attempt")
            if kind == "independent" and not witness:
                reasons.append("missing-witness")
            if kind == "unknown":
                reasons.append("unobservable")
            record = {**event, "receipt": receipt, "receipt_sha256": actual_digest,
                      "placement_key": placement["key"],
                      "placement_revision": selected["placement_revision"] if selected else None,
                      "occurrence_key": selected["occurrence_key"] if selected else None,
                      "producer": producer, "consumer": consumer, "reader": reader,
                      "attempt": attempt, "ordinal": ordinal, "fence": fence, "site": site,
                      "kind_of_observation": kind, "witness": witness,
                      "event": {"actual": "canary", "transport": "transport",
                                "independent": "independent-consumption", "unknown": "unobserved"}[kind],
                      "digest": actual_digest, "reasons": reasons}
            encoded = canonical(record)
            old = db.execute("SELECT payload,raw FROM reads WHERE key=?", (receipt,)).fetchone()
            if old:
                previous = json.loads(old[0])
                # Current-attempt status may change after an immutable delivery; it does
                # not make a byte-identical replay a new actual read.
                previous.pop("reasons", None)
                comparison = dict(record)
                comparison.pop("reasons", None)
                if canonical(previous) != canonical(comparison) or old[1] != raw:
                    revision = digest(encoded)
                    db.execute("INSERT OR IGNORE INTO conflicts VALUES(?,?,?,?)",
                               (receipt, revision, encoded, raw))
                    self._outbox(db, "conflicting-receipt", record)
                return receipt
            db.execute("INSERT INTO reads VALUES(?,?,?,?,?,?,?)",
                       (receipt, consumer, producer, attempt, site, encoded, raw))
            self._outbox(db, "raw-read", record)
        return receipt

    def qualify(self, receipt, *, independent_witness, effect_pass, forbidden_absence):
        """Qualify the existing read separately; this never creates a second read."""
        with self.transaction() as db:
            row = db.execute("SELECT payload FROM reads WHERE key=?", (receipt,)).fetchone()
            if row is None:
                raise KeyError(receipt)
            read = json.loads(row[0])
            latest = db.execute("SELECT MAX(attempt) FROM attempts WHERE consumer=?",
                                (read["consumer"],)).fetchone()[0]
            conflict = db.execute("SELECT 1 FROM conflicts WHERE key=? LIMIT 1", (receipt,)).fetchone()
            current = db.execute("SELECT revision FROM current_placements WHERE key=?", (read["placement_key"],)).fetchone()
            expected_row = db.execute("SELECT payload FROM expected WHERE consumer=? AND attempt=? AND key=?",
                                      (read["consumer"], read["attempt"], read["placement_key"])).fetchone()
            expected = json.loads(expected_row[0]) if expected_row else {}
            eligible = (read["kind_of_observation"] in ("actual", "independent")
                        and not read["reasons"] and read["attempt"] == latest and not conflict
                        and current is not None and current[0] == read["placement_revision"]
                        and expected.get("guard") == "applicable" and expected.get("multiplicity") is not None)
            record = {"receipt": receipt, "placement_key": read["placement_key"],
                      "placement_revision": read["placement_revision"],
                      "occurrence_key": read["occurrence_key"],
                      "independent_witness": independent_witness, "effect_pass": effect_pass,
                      "forbidden_absence": forbidden_absence,
                      "qualified": bool(eligible and independent_witness
                                        and effect_pass is True and forbidden_absence is True)}
            raw = canonical(record)
            revision = digest(raw)
            db.execute("INSERT OR IGNORE INTO qualifications VALUES(?,?,?)",
                       (receipt, revision, raw))
            self._outbox(db, "effect-qualification", {**record, "revision": revision})
            return record["qualified"]

    def capture_value(self, consumer, producer, attempt, value, *, ordinal=1,
                      fence=None, site="input", serializer=None):
        """Observe after real evaluation; storage gaps cannot change the business value."""
        try:
            try:
                raw = serializer(value) if serializer else (value if isinstance(value, bytes) else canonical(value))
            except (TypeError, ValueError):
                self.observe_read(consumer, producer, attempt, b"", kind="unknown", ordinal=ordinal,
                                  fence=fence, site=site, witness="value serialization unavailable")
            else:
                self.observe_read(consumer, producer, attempt, raw, ordinal=ordinal, fence=fence, site=site)
        except (sqlite3.Error, OSError):
            self.observer_gaps.append({"consumer": consumer, "producer": producer, "attempt": attempt,
                                       "site": site, "ordinal": ordinal, "reason": "capture storage unavailable"})
        return value

    def matrix(self, states=None, attempts=None):
        """Reconcile current expected and actual populations in both directions."""
        states, attempts = states or {}, attempts or {}
        with self.transaction() as db:
            active = self._active(db)
            selected_attempts = dict(db.execute("SELECT consumer,MAX(attempt) FROM attempts GROUP BY consumer"))
            selected_attempts.update(attempts)
            reads = [{**json.loads(raw), "capture_sequence": sequence}
                     for sequence, raw in db.execute("SELECT rowid,payload FROM reads ORDER BY rowid")]
            conflicts = {key for (key,) in db.execute("SELECT DISTINCT key FROM conflicts")}
            judgments = {}
            for key, raw in db.execute("SELECT key,payload FROM qualifications"):
                judgments.setdefault(key, []).append(json.loads(raw))
            pinned = {}
            for consumer, attempt, key, raw in db.execute("SELECT consumer,attempt,key,payload FROM expected"):
                pinned[(consumer, attempt, key)] = json.loads(raw)
            rows = []
            covered = set()
            for key, revision, current in sorted(active, key=lambda row: (row[2]["consumer"],row[2]["producer"],row[2]["site"])):
                consumer, producer, site = (current[k] for k in ("consumer", "producer", "site"))
                attempt = selected_attempts.get(consumer)
                expected = pinned.get((consumer, attempt, key))
                if (expected and expected["placement_revision"] != revision
                        and current["guard"] in ("excluded", "outside")):
                    attempt = None
                    expected = None
                placement = expected or {**current, "placement_key": key,
                                         "placement_revision": revision, "occurrence_key": None,
                                         "expected_digest": None, "attempt": attempt}
                current_reads = [read for read in reads if read["placement_key"] == key
                                 and read["attempt"] == attempt]
                covered.update(read["receipt"] for read in current_reads)
                stale = [read["receipt"] for read in reads if read["placement_key"] == key
                         and read["attempt"] != attempt]
                rows.append(self._row(placement, current_reads, judgments, conflicts, states,
                                      stale, current_revision=revision))
            for read in reads:
                if read["receipt"] in covered or any(read["receipt"] in row["historical_receipts"] for row in rows):
                    continue
                unexpected = {"consumer": read["consumer"], "producer": read["producer"], "site": read["site"],
                              "placement_key": read["placement_key"], "placement_revision": None,
                              "occurrence_key": None, "attempt": read["attempt"], "expected_digest": None,
                              "guard": "unexpected", "multiplicity": 0, "predecessors": []}
                rows.append(self._row(unexpected, [read], judgments, conflicts, states, [], None))
            return rows

    def _row(self, expected, reads, judgments, conflicts, states, stale, current_revision):
        consumer, producer, site = (expected[k] for k in ("consumer", "producer", "site"))
        actual = [r for r in reads if r["kind_of_observation"] in ("actual", "independent")]
        transports = [r for r in reads if r["kind_of_observation"] == "transport"]
        unknown = [r for r in reads if r["kind_of_observation"] == "unknown"]
        valid = [r for r in actual if not r["reasons"] and r["receipt"] not in conflicts
                 and r["placement_revision"] == current_revision]
        matched = {r["ordinal"] for r in valid}
        def adverse(judgment):
            return judgment.get("effect_pass") is False or judgment.get("forbidden_absence") is False
        accepted = {r["ordinal"] for r in valid
                    if any(j["qualified"] for j in judgments.get(r["receipt"], []))
                    and not any(adverse(j) for j in judgments.get(r["receipt"], []))}
        count = expected["multiplicity"]
        guard = expected["guard"]
        wrong = len(actual) - len(valid)
        extra = max(0, len(matched) - count) if count is not None else 0
        missing = max(0, count - len(matched)) if count is not None else None
        failed = sum(1 for r in valid if any(adverse(j) for j in judgments.get(r["receipt"], [])))
        state = states.get(consumer, "due")
        qualified = (guard == "applicable" and count is not None and len(matched) == count
                     and len(accepted) == count and not wrong and not extra and not unknown
                     and expected["placement_revision"] == current_revision)
        if qualified:
            disposition = "matched"
        elif guard == "unexpected" or (guard in ("excluded", "outside") and reads):
            disposition = "unexpected"
        elif guard in ("excluded", "outside"):
            disposition = guard
        elif expected["placement_revision"] != current_revision:
            disposition = "stale"
        elif wrong or extra or failed or state == "failed" and actual:
            disposition = "failed"
        elif guard == "blocked" or state in ("blocked", "denied", "held") or (
                not actual and any(states.get(node) in ("failed", "blocked", "denied", "held")
                                   for node in [producer, *expected.get("predecessors", [])])):
            disposition = "blocked"
        elif unknown or guard == "unknown" or count is None or state in ("unknown", "observer-gap"):
            disposition = "unknown"
        elif actual:
            disposition = "unqualified" if not missing else "missing"
        else:
            disposition = "missing"
        return {"consumer": consumer, "producer": producer, "site": site,
                "attempt": expected["attempt"], "expected_digest": expected["expected_digest"],
                "observed": bool(actual), "transport_only": bool(transports) and not actual,
                "qualified": bool(qualified), "observations": reads, "state": state,
                "disposition": disposition, "expected_count": count, "actual_count": len(actual),
                "matched_count": len(matched), "qualified_count": len(accepted),
                "missing_count": missing, "extra_count": extra, "invalid_count": wrong,
                "failed_count": failed, "transport_count": len(transports), "guard": guard,
                "placement_key": expected["placement_key"], "placement_revision": expected["placement_revision"],
                "occurrence_key": expected.get("occurrence_key"), "source_revision": expected.get("source_revision"),
                "metadata": expected.get("metadata", {}), "predecessors": expected.get("predecessors", []),
                "historical_receipts": stale, "effect_judgments": [j for r in reads for j in judgments.get(r["receipt"], [])]}

    def pending_outbox(self):
        with self.transaction() as db:
            return [{"key": key, "payload": json.loads(raw)} for key, raw in
                    db.execute("SELECT key,payload FROM outbox WHERE delivered=0 ORDER BY rowid")]

    def flush(self, destination):
        """Deliver the atomic outbox to an independent local Supergit receipt directory.

        Each exact byte record has a digest filename. On restart a delivered but
        unacknowledged record is verified without replaying its generating effect.
        """
        destination = Path(destination)
        destination.mkdir(parents=True, exist_ok=True)
        raw_directory = destination / "raw"
        raw_directory.mkdir(exist_ok=True)
        delivered = []
        with self.transaction() as db:
            for key, raw in db.execute("SELECT key,payload FROM outbox WHERE delivered=0 ORDER BY rowid").fetchall():
                if digest(raw) != key:
                    raise ValueError("Outbox identity does not match exact bytes")
                record = json.loads(raw)
                if record["kind"] in ("raw-read", "conflicting-receipt"):
                    data = record["data"]
                    if record["kind"] == "raw-read":
                        value = db.execute("SELECT raw FROM reads WHERE key=?", (data["receipt"],)).fetchone()
                    else:
                        value = db.execute("SELECT raw FROM conflicts WHERE key=? AND revision=?",
                                           (data["receipt"], digest(canonical(data)))).fetchone()
                    if value is None or digest(value[0]) != data["receipt_sha256"]:
                        raise ValueError("Raw observation cannot be recovered from its exact digest")
                    raw_path = raw_directory / (data["receipt_sha256"] + ".bin")
                    try:
                        with raw_path.open("xb") as stream:
                            stream.write(value[0])
                            stream.flush()
                            os.fsync(stream.fileno())
                    except FileExistsError:
                        pass
                    if raw_path.read_bytes() != value[0]:
                        raise ValueError("Conflicting raw Supergit receipt")
                path = destination / (key + ".json")
                try:
                    with path.open("xb") as stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(stream.fileno())
                except FileExistsError:
                    pass
                if path.read_bytes() != raw:
                    raise ValueError("Supergit destination has conflicting or incomplete exact receipt")
                db.execute("UPDATE outbox SET delivered=1 WHERE key=?", (key,))
                delivered.append(key)
        return delivered

    def acknowledge(self, key):
        """Mark only the exact independently delivered registry record."""
        with self.transaction() as db:
            row = db.execute("SELECT payload FROM outbox WHERE key=?", (key,)).fetchone()
            if row is None or digest(row[0]) != key:
                raise KeyError(key)
            db.execute("UPDATE outbox SET delivered=1 WHERE key=?", (key,))

    def trace(self, key):
        """Resolve every direct reciprocal link to the frozen placement and occurrence."""
        with self.transaction() as db:
            result = {"key": key, "placements": [], "occurrences": [], "reads": [], "judgments": []}
            placements = [(stable, revision, json.loads(raw)) for stable, revision, raw in db.execute(
                "SELECT key,revision,payload FROM placements")]
            occurrences = [json.loads(raw) for raw, in db.execute("SELECT payload FROM expected")]
            reads = [(json.loads(raw), value) for raw, value in db.execute("SELECT payload,raw FROM reads")]
            links = {(stable, revision) for stable, revision, record in placements
                     if key == stable or key in (record.get("source_revision"),
                         record["metadata"].get("source_obligation"),
                         record["metadata"].get("source_key"))}
            occurrence_keys = {record["occurrence_key"] for record in occurrences
                               if key == record["occurrence_key"] or
                               (record["placement_key"], record["placement_revision"]) in links}
            chosen_reads = [(record, value) for record, value in reads
                            if key == record["receipt"] or record["occurrence_key"] in occurrence_keys
                            or (record["placement_key"], record["placement_revision"]) in links]
            for record, value in chosen_reads:
                links.add((record["placement_key"], record["placement_revision"]))
                if record["occurrence_key"]:
                    occurrence_keys.add(record["occurrence_key"])
                result["reads"].append({**record, "raw_base64": base64.b64encode(value).decode("ascii")})
                for judgment, in db.execute("SELECT payload FROM qualifications WHERE key=?", (record["receipt"],)):
                    result["judgments"].append(json.loads(judgment))
            result["occurrences"] = [record for record in occurrences if record["occurrence_key"] in occurrence_keys]
            links.update((record["placement_key"], record["placement_revision"]) for record in result["occurrences"])
            result["placements"] = [{**record, "revision": revision} for stable, revision, record in placements
                                    if (stable, revision) in links]
            return result


def instrument_ast(source, sites, observer_name="__canary_read__"):
    """Overlay independently selected expression sites. Return code plus explicit gaps.

    A site is {id,line,col,end_line,end_col}; the caller supplies the observer
    function bound to the current attempt and semantic source placement.
    """
    tree = ast.parse(source)
    requested = {(s["line"], s["col"], s["end_line"], s["end_col"]): s["id"] for s in sites}
    if len(requested) != len(sites) or len(set(requested.values())) != len(sites):
        raise ValueError("Each AST site must identify exactly one placement")
    reserved = set()
    unsafe = (ast.Starred, ast.FormattedValue, ast.Yield, ast.YieldFrom, ast.NamedExpr)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == observer_name or (
                isinstance(node, ast.arg) and node.arg == observer_name):
            raise ValueError("Observer name already appears in the original source")
        # Annotations can be deferred source text, and match and f-string AST
        # grammar has restricted child types; never rewrite those structural sites.
        if isinstance(node, (ast.arg, ast.AnnAssign)):
            if node.annotation is not None:
                reserved.update(id(child) for child in ast.walk(node.annotation))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            reserved.update(id(child) for child in ast.walk(node.returns))
        if isinstance(node, ast.pattern):
            reserved.update(id(child) for child in ast.walk(node))
        if isinstance(node, ast.JoinedStr):
            reserved.update(id(child) for child in node.values)
    def location(node):
        return (getattr(node, "lineno", None), getattr(node, "col_offset", None),
                getattr(node, "end_lineno", None), getattr(node, "end_col_offset", None))
    candidates = {}
    for node in ast.walk(tree):
        site = location(node)
        if (site in requested and id(node) not in reserved and isinstance(node, ast.expr)
                and not isinstance(node, unsafe)
                and not isinstance(getattr(node, "ctx", ast.Load()), (ast.Store, ast.Del))):
            candidates.setdefault(site, []).append(node)
    selected = {id(nodes[0]): requested[site] for site, nodes in candidates.items() if len(nodes) == 1}
    observed = set()
    class Overlay(ast.NodeTransformer):
        def visit(self, node):
            identifier = selected.get(id(node))
            transformed = super().visit(node)
            if identifier is not None:
                observed.add(identifier)
                return ast.copy_location(ast.Call(func=ast.Name(id=observer_name, ctx=ast.Load()),
                    args=[ast.Constant(identifier), transformed], keywords=[]), node)
            return transformed
    tree = ast.fix_missing_locations(Overlay().visit(tree))
    try:
        compiled = compile(tree, "<canary-observed>", "exec")
    except (ValueError, SyntaxError, TypeError):
        return compile(source, "<canary-unobserved>", "exec"), sorted(requested.values())
    return compiled, sorted(set(requested.values()) - observed)


def prepare_ast(canary, source, claims, attempt=1, fence=None):
    """Bind independent AST claims to one real execution and actual per-site ordinals."""
    claims = list(claims)
    code, gaps = instrument_ast(source, claims)
    source_raw = source if isinstance(source, bytes) else source.encode("utf-8")
    dependencies = {}
    by_site = {}
    for claim in claims:
        site, consumer, producer = (claim[k] for k in ("id", "consumer", "producer"))
        expected = claim.get("expected_digest")
        registered = dependencies.setdefault(consumer, {})
        if producer in registered and registered[producer] != expected:
            raise ValueError("Distinct source values need distinct producer identities")
        registered[producer] = expected
        canary.declare(consumer, producer, site=site, revision=digest(source_raw),
                       multiplicity=claim.get("multiplicity"), guard="unknown" if site in gaps else "applicable",
                       predecessors=claim.get("predecessors", ()),
                       metadata={"source_obligation": claim.get("source_obligation"),
                                 "ast_span": {k: claim[k] for k in ("line", "col", "end_line", "end_col")}})
        by_site[site] = claim
    for consumer, values in dependencies.items():
        canary.register_attempt(consumer, attempt, values, fence=fence, revision=digest(source_raw))
    counts = {}
    lock = threading.Lock()
    def observe(site, value):
        claim = by_site[site]
        with lock:
            ordinal = counts.get(site, 0) + 1
            counts[site] = ordinal
        return canary.capture_value(claim["consumer"], claim["producer"], attempt, value,
                                    ordinal=ordinal, fence=fence, site=site)
    return code, observe, gaps


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("registry", type=Path)
    cli.add_argument("--authority", required=True)
    cli.add_argument("--run-id", required=True)
    cli.add_argument("operation", choices=("declare", "interpolate", "register-attempt", "observe-read",
                                          "qualify", "matrix", "trace", "outbox", "flush", "acknowledge"))
    args = cli.parse_args(argv)
    canary = Canary(args.registry, args.authority, args.run_id)
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    payload = json.loads(raw) if raw.strip() else {}
    if args.operation == "observe-read":
        payload["raw"] = base64.b64decode(payload.pop("raw_base64"), validate=True)
    result = getattr(canary, {"outbox": "pending_outbox"}.get(args.operation, args.operation.replace("-", "_")))(**payload)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

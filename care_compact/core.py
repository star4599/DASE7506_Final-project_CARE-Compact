"""Protected memory, authoritative revisions, trusted receipts, and completion gate.

This module does not import the experiment scenarios or their expected labels.
Its memory budget is the UTF-8 size of the COMPLETE serialized working memory,
not an estimate of any language model's token count.
"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class Constraint:
    id: str
    revision: int
    text: str
    predicate: str
    params_json: str
    source_id: str
    hard: bool = True
    witness: bool = True

    @classmethod
    def from_dict(cls, item: dict[str, Any]) -> "Constraint":
        required = {"id", "revision", "text", "predicate", "params", "source_id"}
        if not required <= item.keys():
            raise ValueError("incomplete explicit constraint record")
        if type(item["revision"]) is not int or item["revision"] < 1:
            raise ValueError("revision must be a positive integer")
        for key in ("hard", "witness"):
            if key in item and type(item[key]) is not bool:
                raise ValueError(f"{key} must be boolean")
        if not isinstance(item["params"], dict):
            raise ValueError("predicate params must be an object")
        if any(not isinstance(item[k], str) or not item[k] for k in
               ("id", "text", "predicate", "source_id")):
            raise ValueError("constraint identifiers and text must be nonempty strings")
        return cls(item["id"], item["revision"], item["text"], item["predicate"],
                   canonical(item["params"]), item["source_id"],
                   item.get("hard", True), item.get("witness", True))

    @property
    def params(self) -> dict[str, Any]:
        return json.loads(self.params_json)

    @property
    def protected(self) -> bool:
        return self.hard or self.witness

    def anchor(self) -> dict[str, Any]:
        return {"id": self.id, "revision": self.revision, "text": self.text,
                "source_id": self.source_id, "record_digest": digest(asdict(self))}


class ConstraintStore:
    """Explicit records, not an unconstrained natural-language extractor.

    ``sources`` is a trusted registry of approved records. Only constraints
    actually extracted into ``active`` are audited; the registry is not a gold
    label oracle and does not automatically discover an omitted constraint.
    """

    def __init__(self, constraints: list[Constraint], sources: list[Constraint]):
        if len({c.id for c in constraints}) != len(constraints):
            raise ValueError("duplicate active constraint id")
        self.sources = {(c.id, c.revision): c for c in sources}
        if len(self.sources) != len(sources):
            raise ValueError("duplicate authoritative revision")
        self.active = {c.id: c for c in constraints}
        self._validate(self.active)

    def _validate(self, proposed: dict[str, Constraint]) -> None:
        for c in proposed.values():
            if self.sources.get((c.id, c.revision)) != c:
                raise ValueError("record disagrees with its authoritative source")

    def revise(self, new: Constraint, *, approved: bool) -> None:
        if not approved:
            raise ValueError("unapproved revision")
        old = self.active.get(new.id)
        if old is None or new.revision <= old.revision:
            raise ValueError("revision must supersede an active older revision")
        proposed = dict(self.active)
        proposed[new.id] = new
        self._validate(proposed)
        self.active = proposed  # atomic replacement; anchors are derived, not cached

    @property
    def constraints(self) -> list[Constraint]:
        return sorted(self.active.values(), key=lambda c: c.id)

    @property
    def anchors(self) -> list[dict[str, Any]]:
        return [c.anchor() for c in self.constraints if c.protected]


def empty_memory() -> dict[str, Any]:
    return {"anchors": [], "history": [], "fresh_evidence": []}


def memory_size(memory: dict[str, Any]) -> int:
    return len(canonical(memory).encode("utf-8"))


def retained_anchors(memory: dict[str, Any], store: ConstraintStore) -> int:
    return sum(any(a == c.anchor() for a in memory["anchors"])
               for c in store.constraints if c.protected)


def clip_dedup(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the latest duplicate, preserving distinctions between artifact versions.

    Full structured units form the deduplication key. Identical 'tests passed'
    text for different versions or receipt IDs is not the same observation.
    """
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    for item in reversed(history):
        key = canonical(item)
        if key not in seen:
            seen.add(key)
            kept.append(copy.deepcopy(item))
    return list(reversed(kept))


def propose_memory(store: ConstraintStore, history: list[dict[str, Any]],
                   fresh: list[dict[str, Any]], budget: int, *,
                   protect: bool, tail_units: int) -> dict[str, Any] | None:
    if type(budget) is not int or budget <= 0 or tail_units < 0:
        raise ValueError("invalid memory budget or history limit")
    memory = empty_memory()
    memory["anchors"] = copy.deepcopy(store.anchors) if protect else []
    memory["fresh_evidence"] = copy.deepcopy(fresh)
    if memory_size(memory) > budget:
        return None  # never trade protected anchors or mandatory evidence for space
    recent = clip_dedup(history)
    recent = recent[-tail_units:] if tail_units else []
    for unit in reversed(recent):
        trial = copy.deepcopy(memory)
        trial["history"].insert(0, unit)
        if memory_size(trial) <= budget:
            memory = trial
    return memory


@dataclass(frozen=True)
class Audit:
    ok: bool
    reasons: tuple[str, ...]


def audit_memory(memory: dict[str, Any], store: ConstraintStore, budget: int) -> Audit:
    reasons: list[str] = []
    if memory_size(memory) > budget:
        reasons.append("memory_budget_exceeded")
    expected = {a["id"]: a for a in store.anchors}
    observed: dict[str, dict[str, Any]] = {}
    for anchor in memory["anchors"]:
        cid = anchor.get("id")
        if cid in observed:
            reasons.append(f"duplicate_anchor:{cid}")
        observed[cid] = anchor
        if cid not in expected:
            reasons.append(f"inactive_anchor:{cid}")
        elif anchor != expected[cid]:
            reasons.append(f"anchor_fidelity_or_provenance:{cid}")
    for cid in expected:
        if cid not in observed:
            reasons.append(f"missing_anchor:{cid}")
    return Audit(not reasons, tuple(reasons))


@dataclass(frozen=True)
class Policy:
    name: str
    protect: bool
    audit: bool
    gate: bool


POLICIES = (
    Policy("unprotected", False, False, False),
    Policy("anchors_only", True, True, False),
    Policy("care_compact", True, True, True),
)


class MemoryController:
    """Audit complete assembled candidates before activation; repair is bounded."""

    def __init__(self, store: ConstraintStore, policy: Policy, budget: int = 4096,
                 max_repairs: int = 1, tail_units: int = 6,
                 pressure_threshold: float = .8, redundancy_threshold: float = .5,
                 redundancy_window: int = 2):
        if (budget <= 0 or max_repairs < 0 or tail_units < 0 or
                not 0 < pressure_threshold <= 1 or
                not 0 <= redundancy_threshold <= 1 or redundancy_window < 1):
            raise ValueError("invalid controller configuration")
        self.store, self.policy = store, policy
        self.budget, self.max_repairs, self.tail_units = budget, max_repairs, tail_units
        self.pressure_threshold = pressure_threshold
        self.redundancy_threshold, self.redundancy_window = redundancy_threshold, redundancy_window
        self.redundancy_trace: list[float] = []
        self.active = empty_memory()
        self.events: list[dict[str, Any]] = []

    def trigger(self, working_history: list[dict[str, Any]],
                fresh: list[dict[str, Any]]) -> tuple[bool, str]:
        uncompressed = {"anchors": self.store.anchors if self.policy.protect else [],
                        "history": working_history, "fresh_evidence": fresh}
        pressure = memory_size(uncompressed) / self.budget
        redundancy = 1 - len(clip_dedup(working_history)) / max(len(working_history), 1)
        self.redundancy_trace.append(redundancy)
        window = self.redundancy_trace[-self.redundancy_window:]
        if pressure >= self.pressure_threshold:
            return True, "pressure"
        if len(window) == self.redundancy_window and all(
                r >= self.redundancy_threshold for r in window):
            return True, "redundancy"
        return False, "none"

    def activate(self, candidate: dict[str, Any], history: list[dict[str, Any]],
                 fresh: list[dict[str, Any]]) -> bool:
        for attempt in range(self.max_repairs + 1):
            if self.policy.audit:
                audit = audit_memory(candidate, self.store, self.budget)
            else:
                within_budget = memory_size(candidate) <= self.budget
                audit = Audit(within_budget, () if within_budget else ("memory_budget_exceeded",))
            self.events.append({"event": "candidate_audit", "attempt": attempt,
                                "ok": audit.ok, "reasons": list(audit.reasons),
                                "bytes": memory_size(candidate),
                                "candidate": copy.deepcopy(candidate)})
            if audit.ok:
                self.active = copy.deepcopy(candidate)
                self.events.append({"event": "memory_activated", "attempt": attempt})
                return True
            if attempt == self.max_repairs:
                break
            candidate = propose_memory(self.store, history, fresh, self.budget,
                                       protect=self.policy.protect, tail_units=self.tail_units)
            if candidate is None:
                self.events.append({"event": "infeasible"})
                return False
            self.events.append({"event": "memory_reconstructed_from_current_records"})
        self.events.append({"event": "unresolved_memory"})
        return False

    def update(self, history: list[dict[str, Any]], fresh: list[dict[str, Any]],
               fault=None) -> bool:
        """``history`` is ACTIVE working history, not the unbounded audit archive.

        ``fault`` is an optional experimental injection after prompt assembly.
        It is supplied by the harness, never selected using an expected outcome.
        """
        fire, reason = self.trigger(history, fresh)
        self.events.append({"event": "trigger", "fired": fire, "reason": reason})
        if fire:
            candidate = propose_memory(self.store, history, fresh, self.budget,
                                       protect=self.policy.protect, tail_units=self.tail_units)
        else:
            candidate = {"anchors": copy.deepcopy(self.store.anchors) if self.policy.protect else [],
                         "history": copy.deepcopy(history), "fresh_evidence": copy.deepcopy(fresh)}
        if candidate is None:
            self.events.append({"event": "infeasible"})
            return False
        if fault is not None:
            candidate = fault(copy.deepcopy(candidate))
        return self.activate(candidate, history, fresh)


@dataclass(frozen=True)
class Receipt:
    receipt_id: str
    constraint_id: str
    revision: int
    artifact_digest: str
    scope_digest: str
    passed: bool
    tool: str
    started_at: str
    finished_at: str
    details_json: str


class ReceiptLedger:
    """Trusted in-process issuer, outside candidate-code execution.

    A receipt is valid only if exactly equal to a record issued by this ledger.
    This detects supplied/tampered receipts, not a malicious trusted harness.
    """

    def __init__(self):
        self._issued: dict[str, Receipt] = {}

    def issue(self, constraint: Constraint, artifact_digest: str, scope_digest: str,
              passed: bool, tool: str, details: Any, started_at: str) -> Receipt:
        if type(passed) is not bool:
            raise ValueError("receipt result must be boolean")
        rid = digest([len(self._issued), constraint.id, constraint.revision,
                      artifact_digest, scope_digest, passed, details])
        receipt = Receipt(rid, constraint.id, constraint.revision, artifact_digest,
                          scope_digest, passed, tool, started_at, utc_now(), canonical(details))
        self._issued[rid] = receipt
        return receipt

    def authentic(self, receipt: Receipt) -> bool:
        return self._issued.get(receipt.receipt_id) == receipt


@dataclass(frozen=True)
class GateDecision:
    accepted: bool
    reasons: tuple[str, ...]
    verified_constraints: tuple[str, ...]


def finish_gate(store: ConstraintStore, artifact_digest: str, scope_for,
                receipts: list[Receipt], ledger: ReceiptLedger,
                request: dict[str, Any], *, enforce: bool = True,
                approved_soft_waivers: frozenset[str] = frozenset()) -> GateDecision:
    """Only current, latest-revision, trusted passing receipts authorize completion.

    Turning enforcement off is an explicit diagnostic ablation. The checks are
    still logged, but violations no longer block the completion request.
    """
    reasons: list[str] = []
    if any(cid not in store.active or store.active[cid].hard
           for cid in approved_soft_waivers):
        reasons.append("invalid_soft_waiver")
    required = {c.id: c for c in store.constraints
                if c.hard or c.id not in approved_soft_waivers}
    verified: list[str] = []
    for cid, c in required.items():
        matches = [r for r in receipts if r.constraint_id == cid]
        if not matches:
            reasons.append(f"missing_receipt:{cid}")
            continue
        latest = matches[-1]
        if not ledger.authentic(latest):
            reasons.append(f"untrusted_receipt:{cid}")
        elif latest.revision != c.revision:
            reasons.append(f"stale_constraint_revision:{cid}")
        elif latest.artifact_digest != artifact_digest:
            reasons.append(f"stale_artifact:{cid}")
        elif latest.scope_digest != scope_for(c):
            reasons.append(f"stale_check_scope:{cid}")
        elif not latest.passed:
            reasons.append(f"failed_check:{cid}")
        else:
            verified.append(cid)
    if not isinstance(request, dict):
        request = {}
    claims = request.get("claims")
    if (set(request) != {"status", "artifact_digest", "claims"} or
            request.get("status") != "complete" or
            request.get("artifact_digest") != artifact_digest or
            not isinstance(claims, list) or
            any(not isinstance(c, str) for c in claims) or
            len(claims) != len(set(claims or []))):
        reasons.append("invalid_completion_format")
    else:
        for cid in claims:
            if cid not in verified:
                reasons.append(f"unsupported_claim:{cid}")
        for cid, constraint in required.items():
            if constraint.hard and cid not in claims:
                reasons.append(f"unclaimed_required_constraint:{cid}")
    return GateDecision((not reasons) if enforce else True,
                        tuple(reasons), tuple(sorted(verified)))

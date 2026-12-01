"""End-to-end workflow: messy request -> decisions -> action / review / escalation.

Actions are executed against the local SQLite "integrations" (ticket, work order,
reset link, refund, pager). Every action is logged and, if reversible, undoable.
"""
import json
import time
import uuid

from . import decisions as D
from .store import audit, get_user


def _exec_action(con, req_id, kind, payload, actor):
    """Execute an action. Raises on simulated integration failure."""
    if payload.get("simulate_failure"):
        raise RuntimeError(f"integration for {kind} is down")
    reversible = int(D.POLICY.get(kind, (None, None, None, True))[3])
    payload = dict(payload, ref=f"{kind[:3].upper()}-{uuid.uuid4().hex[:6]}")
    cur = con.execute(
        "INSERT INTO actions(ts,request_id,kind,payload,status,reversible) VALUES (?,?,?,?,?,?)",
        (time.time(), req_id, kind, json.dumps(payload), "done", reversible))
    con.commit()
    audit(con, req_id, actor, "action_executed", {"action_id": cur.lastrowid, "kind": kind, **payload})
    return cur.lastrowid, payload["ref"]


def process(con, requester_id, text, use_llm=True, simulate_failure=False):
    cur = con.execute("INSERT INTO requests(ts,requester,text,status,decisions) VALUES (?,?,?,?,?)",
                      (time.time(), requester_id, text, "received", "{}"))
    req_id = cur.lastrowid
    con.commit()
    audit(con, req_id, "system", "received", {"requester": requester_id})

    user = get_user(con, requester_id)
    ex = D.extract(text, use_llm=use_llm)
    urg = D.score_urgency(text, ex)
    rt = D.route(ex, urg)
    perm = D.check_permission(user, ex, rt)

    # D5: final outcome (rules combining D3 + D4)
    if rt.mode == "escalate_now":
        outcome = "escalated"
    elif not perm.allowed and user is None:
        outcome = "human_review"
    elif not perm.allowed:
        outcome = "denied_needs_human"
    elif rt.mode == "clarify":
        outcome = "clarification_requested"
    elif rt.mode == "human_review" or perm.requires_approval:
        outcome = "human_review"
    else:
        outcome = "auto_executed"

    dec = {"extraction": D.to_dict(ex), "urgency": D.to_dict(urg),
           "routing": D.to_dict(rt), "permission": D.to_dict(perm), "outcome": outcome}
    action_ref = None
    payload = {"queue": rt.queue, "summary": ex.summary, "urgency": urg.level,
               "requester": requester_id, "amount": ex.amount, "simulate_failure": simulate_failure}

    try:
        if outcome == "auto_executed":
            _, action_ref = _exec_action(con, req_id, rt.proposed_action, payload, "agent")
        elif outcome == "escalated":
            # paging staff is safe & reversible; the decision itself stays with humans
            _, action_ref = _exec_action(con, req_id, "page_on_call_staff", payload, "agent")
    except RuntimeError as e:
        outcome = "failed_queued_for_human"
        dec["outcome"] = outcome
        dec["error"] = str(e)
        audit(con, req_id, "agent", "action_failed", {"error": str(e)})

    status = {"auto_executed": "done", "escalated": "escalated"}.get(outcome, "pending_human")
    if outcome == "clarification_requested":
        status = "awaiting_student"
    con.execute("UPDATE requests SET status=?, decisions=? WHERE id=?", (status, json.dumps(dec), req_id))
    con.commit()
    audit(con, req_id, "agent", "decided", {"outcome": outcome, "confidence": rt.confidence})
    return {"request_id": req_id, "outcome": outcome, "action_ref": action_ref, "decisions": dec}


# ---------- human-in-the-loop operations ----------
def _require_staff(con, staff_id):
    u = get_user(con, staff_id)
    if not u or u["role"] != "staff":
        raise PermissionError(f"{staff_id} is not staff")


def approve(con, staff_id, req_id):
    _require_staff(con, staff_id)
    r = con.execute("SELECT * FROM requests WHERE id=?", (req_id,)).fetchone()
    if not r or r["status"] != "pending_human":
        raise ValueError("request is not pending human review")
    dec = json.loads(r["decisions"])
    rt = dec["routing"]
    payload = {"queue": rt["queue"], "summary": dec["extraction"]["summary"],
               "requester": r["requester"], "amount": dec["extraction"]["amount"], "approved_by": staff_id}
    _, ref = _exec_action(con, req_id, rt["proposed_action"], payload, staff_id)
    con.execute("UPDATE requests SET status='done' WHERE id=?", (req_id,))
    con.commit()
    audit(con, req_id, staff_id, "approved", {"action_ref": ref})
    return ref


def reject(con, staff_id, req_id, reason):
    _require_staff(con, staff_id)
    con.execute("UPDATE requests SET status='rejected' WHERE id=?", (req_id,))
    con.commit()
    audit(con, req_id, staff_id, "rejected", {"reason": reason})


def undo(con, staff_id, action_id, reason="undo"):
    _require_staff(con, staff_id)
    a = con.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
    if not a:
        raise ValueError("no such action")
    if a["status"] != "done":
        raise ValueError(f"action already {a['status']}")
    if not a["reversible"]:
        raise ValueError(f"{a['kind']} is irreversible: needs manual finance reversal")
    con.execute("UPDATE actions SET status='reverted' WHERE id=?", (action_id,))
    con.execute("UPDATE requests SET status='pending_human' WHERE id=?", (a["request_id"],))
    con.commit()
    audit(con, a["request_id"], staff_id, "action_reverted", {"action_id": action_id, "reason": reason})


def correct(con, staff_id, req_id, new_category, reason):
    """Human corrects a wrong decision: revert actions, re-route with the right category."""
    _require_staff(con, staff_id)
    if new_category not in D.CATEGORIES:
        raise ValueError(f"category must be one of {D.CATEGORIES}")
    for a in con.execute("SELECT id FROM actions WHERE request_id=? AND status='done' AND reversible=1", (req_id,)).fetchall():
        undo(con, staff_id, a["id"], reason=f"correction: {reason}")
    r = con.execute("SELECT * FROM requests WHERE id=?", (req_id,)).fetchone()
    dec = json.loads(r["decisions"])
    old = dec["extraction"]["category"]
    queue, action = D.ROUTES[new_category]
    dec["extraction"]["category"] = new_category
    dec["routing"].update(queue=queue, proposed_action=action, mode="human_review",
                          reasons=dec["routing"]["reasons"] + [f"corrected by {staff_id}: {old} -> {new_category}"])
    dec["outcome"] = "human_review"
    con.execute("UPDATE requests SET status='pending_human', decisions=? WHERE id=?", (json.dumps(dec), req_id))
    con.commit()
    audit(con, req_id, staff_id, "decision_corrected", {"from": old, "to": new_category, "reason": reason})

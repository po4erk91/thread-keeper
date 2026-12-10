"""Review of generated memory; acceptance never upgrades provenance."""
from __future__ import annotations

from contextlib import nullcontext
import inspect
import json
import time

from .._mcp import mcp, read_tool, write_tool
from ..db import get_db, read_db, run_write
from ..identity import _emit, _ensure_session
from ..memory_access import PROPOSABLE_TOOLS, current_access, reviewing_proposal, proposal_scope_allowed
from ..project_scope import reviewable_where, writing_for_project

# The origin a verifier child's launch grant carries. Only the proposal-review
# loop's own launcher can issue it, so it identifies that child.
PROPOSAL_REVIEW_ORIGIN = 'proposal_review'
VERDICT_EVENT = 'memory_proposal_verdict'
VERDICTS = ('accept', 'reject')


@read_tool()
def memory_proposals(k: int = 20) -> str:
    """List pending generated-memory candidates.

    The proposal-review loop decides them on its own; this shows what is
    still waiting for it."""
    if current_access().child:
        return 'ERR memory_review_requires_foreground'
    where, params = reviewable_where('memory_proposals')
    with read_db() as conn:
        rows = conn.execute(
            f'SELECT id, tool_name, arguments FROM memory_proposals '
            f"WHERE status='pending' AND ({where}) ORDER BY id LIMIT ?",
            (*params, max(1, min(int(k), 100))),
        ).fetchall()
    return '\n'.join(f"#{r['id']} {r['tool_name']} {r['arguments']}" for r in rows) or 'no_proposals'


def _claim_proposal(proposal_id: int, accept: bool, reason: str,
                    where: str, params: tuple) -> dict | None:
    """Take one pending proposal out of the queue; None when it is not there."""
    def claim(conn):
        row = conn.execute(
            f"SELECT * FROM memory_proposals WHERE id=? AND status='pending' AND ({where})",
            (proposal_id, *params),
        ).fetchone()
        if row is not None:
            conn.execute(
                'UPDATE memory_proposals SET status=?, decided_at=?, result=? WHERE id=?',
                ('applying' if accept else 'rejected', int(time.time()),
                 '' if accept else reason, proposal_id),
            )
        return dict(row) if row else None

    return run_write('memory_proposal_claim', claim)


async def _run_proposed_tool(proposal: dict, pin_project: bool) -> str:
    """Run the proposal's original tool at the proposer's authority."""
    name = proposal['tool_name']
    if name not in PROPOSABLE_TOOLS:
        return 'ERR proposal_tool_not_supported'
    project = writing_for_project(proposal['project_id']) if pin_project else nullcontext()
    try:
        arguments = json.loads(proposal['arguments'])
        with read_db() as conn:
            if not proposal_scope_allowed(conn, proposal, arguments):
                raise ValueError('proposal_namespace_denied')
        tool = mcp._tool_manager._tools[name]
        with project, reviewing_proposal(proposal['child_cid']):
            result = tool.fn(**arguments)
            if inspect.isawaitable(result):
                result = await result
    except Exception as exc:
        return f'ERR proposal_application_failed={type(exc).__name__}'
    return str(result)


async def decide_proposal(proposal_id: int, accept: bool, *, reason: str = '',
                          where: str = '1', params: tuple = (),
                          pin_project: bool = False) -> str:
    """Accept or reject one pending proposal and report its final status.

    Acceptance runs the original validated tool, so every write gate fires
    again and new artifacts stay at observed authority. `pin_project` writes
    the result in the proposal's own project scope instead of the caller's.
    """
    proposal = _claim_proposal(proposal_id, accept, reason, where, params)
    if proposal is None:
        return 'ERR pending_proposal_not_found'
    if not accept:
        return f'ok proposal={proposal_id} status=rejected'
    result = await _run_proposed_tool(proposal, pin_project)
    status = 'failed' if result.startswith('ERR') else 'accepted'
    run_write('memory_proposal_finish', lambda conn: conn.execute(
        'UPDATE memory_proposals SET status=?,result=? WHERE id=?',
        (status, result, proposal_id),
    ))
    return f'ok proposal={proposal_id} status={status}\n{result}'


@write_tool(destructive=True)
async def memory_proposal_decide(id: int, accept: bool = False) -> str:
    """Accept or reject one proposal ahead of the proposal-review loop.

    Only a foreground session may decide. Acceptance runs the original
    validated tool and keeps new artifacts at observed authority. Failed or
    interrupted applications are not retried automatically because
    filesystem-backed writes may already have landed.
    """
    if current_access().child:
        return 'ERR memory_review_requires_foreground'
    where, params = reviewable_where('memory_proposals')
    return await decide_proposal(id, accept, where=where, params=params)


@write_tool(idempotent=True)
def memory_proposal_verdict(id: int, verdict: str, reason: str) -> str:
    """Record the proposal verifier's verdict on one queued proposal.

    Only the verifier child launched by the proposal-review loop may call
    this. `verdict` is 'accept' or 'reject'; `reason` names in one sentence
    what the verdict rests on. The call changes no memory: the loop applies
    the verdicts after the verifier ends.
    """
    policy = current_access()
    if not policy.child or policy.origin != PROPOSAL_REVIEW_ORIGIN:
        return 'ERR verdict_not_authorized'
    choice = (verdict or '').strip().lower()
    if choice not in VERDICTS:
        return f"ERR bad_verdict valid={'/'.join(VERDICTS)}"
    why = ' '.join((reason or '').split())
    if not why:
        return 'ERR reason_required'
    conn = get_db()
    _ensure_session(conn)
    _emit(conn, VERDICT_EVENT, target=f'{policy.child_cid}:{int(id)}',
          summary=f'{choice}: {why}')
    conn.commit()
    return f'ok proposal={int(id)} verdict={choice}'


@write_tool()
def proposal_review_run(force: bool = False, dry_run: bool = False) -> str:
    """Fire one proposal-review pass.

    `force=True` runs even when PROPOSAL_REVIEW_INTERVAL_S=0 or the interval
    has not elapsed. `dry_run=True` lists the proposals the next verifier
    would receive and launches nothing.
    """
    if current_access().child:
        return 'ERR memory_review_requires_foreground'
    from .. import proposal_reviewer

    conn = get_db()
    _ensure_session(conn)
    if dry_run:
        return proposal_reviewer.describe_next_batch(conn)
    return proposal_reviewer.run_proposal_review_pass(force=force)

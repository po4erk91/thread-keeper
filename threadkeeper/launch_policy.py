"""Task-bound launch policies used by timeout recovery."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time


_TASK_FIELDS = (
    'id', 'spawned_cid', 'parent_cid', 'cwd', 'prompt', 'role', 'write_origin',
    'permission_mode', 'extra_allowed_tools', 'capture_output', 'visible', 'slim',
    'model', 'effort', 'append_system', 'chosen_cli', 'retry_of', 'retry_root',
    'retry_attempt', 'project_id', 'memory_scope',
    'traceparent', 'trace_tracestate', 'trace_baggage',
)
_PROFILE_KEYS = {'THREADKEEPER_TOOL_PROFILE', 'THREADKEEPER_TOOL_PARENT_ALLOWLIST'}


def curator_binding(launch):
    if launch is None:
        return None
    return {
        'pass_id': launch.pass_id,
        'snapshot': str(launch.snapshot_dir) if launch.snapshot_dir else '',
        'batch_index': launch.batch_index,
        'batch_total': launch.batch_total,
        'role': launch.role,
        'write_origin': launch.write_origin,
        'phase': launch.phase,
        'verify_batch': launch.verify_batch,
        'authority_name': launch.authority_name(),
    }


def adapter_restrictions(cli, slim_config, argv):
    """Fingerprint effective server configuration without storing its contents."""
    if cli == 'claude' and slim_config is not None:
        try:
            data = json.loads(slim_config.read_text(encoding='utf-8'))
            entry = data['mcpServers']['thread-keeper']
            env = dict(entry.get('env') or {})
            for key in (
                'THREADKEEPER_FORCE_CID', 'THREADKEEPER_MEMORY_TOKEN',
                'THREADKEEPER_TRACEPARENT', 'THREADKEEPER_TRACESTATE',
                'THREADKEEPER_BAGGAGE', 'THREADKEEPER_GH_WRAPPER_DIR',
            ):
                env.pop(key, None)
            entry['env'] = env
            data = entry
        except (OSError, ValueError, KeyError, TypeError):
            return None
    elif cli == 'codex' and '--ignore-user-config' in argv:
        data = {
            'mcp': [argv[i + 1] for i, value in enumerate(argv[:-1])
                    if value == '-c' and argv[i + 1].startswith('mcp_servers.')],
        }
    else:
        return None
    encoded = json.dumps(data, sort_keys=True, separators=(',', ':')).encode()
    return hashlib.sha256(encoded).hexdigest()


def record_launch_policy(conn, task_id, child_cid, *, access, namespace, origin,
                         allowed_tools, native_tools, profile, assignment_prompt=None,
                         curator_launch=None, adapter_digest=None, required_tools=()):
    task = conn.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
    handoff = conn.execute(
        "SELECT pass_id FROM evolve_research_handoffs WHERE owner_cid=? AND status='pending'",
        (child_cid,),
    ).fetchall()
    payload = {
        'task': {name: task[name] for name in _TASK_FIELDS},
        'access': access, 'namespace': namespace, 'origin': origin,
        'allowed_tools': list(allowed_tools),
        'native_tools': list(native_tools) if native_tools is not None else None,
        'profile': profile,
        'handoff': handoff[0]['pass_id'] if len(handoff) == 1 else '',
        'assignment_prompt': task['prompt'] if assignment_prompt is None else assignment_prompt,
        'curator': curator_binding(curator_launch),
        'adapter_digest': adapter_digest, 'required_tools': list(required_tools),
    }
    conn.execute(
        'INSERT INTO child_launch_policies(task_id,child_cid,payload) VALUES (?,?,?)',
        (task_id, child_cid, json.dumps(payload, sort_keys=True)),
    )


def record_launch_cwd(conn, task_id, cwd):
    row = conn.execute(
        'SELECT payload FROM child_launch_policies WHERE task_id=?', (task_id,),
    ).fetchone()
    if row is None:
        raise sqlite3.IntegrityError('launch policy missing')
    payload = json.loads(row['payload'])
    payload['task']['cwd'] = cwd
    conn.execute(
        'UPDATE child_launch_policies SET payload=? WHERE task_id=?',
        (json.dumps(payload, sort_keys=True), task_id),
    )


def _string_list(value):
    return isinstance(value, list) and all(isinstance(item, str) and item for item in value)


def _valid_policy(policy, row):
    try:
        if not isinstance(policy, dict):
            return False
        if policy['task'] != {name: row[name] for name in _TASK_FIELDS}:
            return False
        grant = (row['grant_access'], row['grant_namespace'], row['grant_origin'])
        if (policy['access'], policy['namespace'], policy['origin']) != grant:
            return False
        if policy['access'] not in {'read_only', 'propose', 'write'}:
            return False
        if not isinstance(policy['namespace'], str) or not isinstance(policy['origin'], str):
            return False
        if not _string_list(policy['allowed_tools']):
            return False
        if policy['native_tools'] is not None and not _string_list(policy['native_tools']):
            return False
        profile = policy['profile']
        if not isinstance(profile, dict) or set(profile) != _PROFILE_KEYS:
            return False
        if not all(isinstance(value, str) for value in profile.values()):
            return False
        if not isinstance(policy['handoff'], str):
            return False
        if not isinstance(policy['assignment_prompt'], str) or not policy['assignment_prompt']:
            return False
        if policy['curator'] is not None and not isinstance(policy['curator'], dict):
            return False
        if not _string_list(policy.get('required_tools', [])):
            return False
        digest = policy['adapter_digest']
        return isinstance(digest, str) and bool(re.fullmatch(r'[0-9a-f]{64}', digest))
    except (TypeError, KeyError, ValueError):
        return False


def _valid_handoff(conn, row, policy):
    if (row['role'], row['write_origin']) != ('evolve_researcher', 'evolve'):
        return not policy['handoff']
    handoff = conn.execute(
        'SELECT owner_cid, status, expires_at FROM evolve_research_handoffs WHERE pass_id=?',
        (policy['handoff'],),
    ).fetchone()
    return bool(
        handoff and handoff['owner_cid'] == row['spawned_cid']
        and handoff['status'] == 'pending' and handoff['expires_at'] >= int(time.time())
    )


def retry_policy(conn, task_id):
    """Return a policy only when the task, grant and pending handoff agree."""
    row = conn.execute(
        'SELECT t.*, p.child_cid AS policy_cid, p.payload, '
        'g.child_cid AS grant_cid, g.task_id AS grant_task, g.access AS grant_access, '
        'g.namespace AS grant_namespace, g.origin AS grant_origin, g.token_hash '
        'FROM tasks t LEFT JOIN child_launch_policies p ON p.task_id=t.id '
        'LEFT JOIN child_memory_grants g ON g.child_cid=t.spawned_cid WHERE t.id=?',
        (task_id,),
    ).fetchone()
    if not row or row['ended_at'] is None or row['return_code'] != 124:
        return None
    if row['timeout_respawned_as'] or not row['spawned_cid']:
        return None
    if row['policy_cid'] != row['spawned_cid'] or row['grant_cid'] != row['spawned_cid']:
        return None
    if row['grant_task'] != task_id or not re.fullmatch(r'[0-9a-f]{64}', row['token_hash'] or ''):
        return None
    try:
        policy = json.loads(row['payload'])
    except (TypeError, ValueError):
        return None
    if not _valid_policy(policy, row) or not _valid_handoff(conn, row, policy):
        return None
    return policy

"""Embedding model loader, vectorization, and cosine/FTS/RRF search primitives
over notes and dialog_messages.

Two cosine paths:
- Fast: sqlite-vec `vec0` virtual tables (notes_vec, dialog_vec) when the
  extension is loaded. Sub-linear search via the vec0 KNN backend.
- Fallback: Python-side dot product over the single available store. On hosts
  without sqlite-vec that is the legacy BLOB column; with sqlite-vec it reads
  vectors back from vec0 for exact filtered fallbacks.

Raw embeddings used for duplicate detection have one durable local copy:
vec0 when available, otherwise the legacy BLOB column. Contextual retrieval
vectors live in versioned generation storage. New and backfilled raw rows
are written to vec0 first, then the redundant base-table BLOB is cleared.
"""
import logging
from importlib import metadata as importlib_metadata
import sqlite3
import threading
import time
import warnings
from typing import Optional

from .config import (
    SEMANTIC_AVAILABLE,
    EMBED_MODEL_NAME,
    EMBED_BACKEND,
    EMBED_CACHE_DIR,
    EMBED_LOCAL_FILES_ONLY,
    EMBED_REVISION,
    EMBED_DIM,
    FASTEMBED_MODEL_ID,
)
from . import db as _db
from . import host_embed

logger = logging.getLogger(__name__)


def _vec_on() -> bool:
    """Indirect lookup so monkeypatching db.vec_available in tests works."""
    return _db.vec_available()


# Emit the dimension-mismatch warning at most once per process — a mismatched
# model would otherwise log on every single note/dialog insert.
_dim_mismatch_warned = False


def _vec_dim_ok(emb_blob: bytes) -> bool:
    """True when `emb_blob`'s float32 width matches the dimension the vec0
    tables were created with (EMBED_DIM).

    A user-configurable `THREADKEEPER_EMBED_MODEL` can emit vectors of a width
    other than the hardcoded FLOAT[EMBED_DIM] the `*_vec` tables were CREATEd
    with. Every such `INSERT ... INTO notes_vec` raises OperationalError; left
    unchecked it is silently swallowed, so vec0 stays empty while `_vec_on()`
    still claims the fast path is live and `tk-migrate-embeddings` (same-dim
    only) never notices. We surface ONE actionable warning instead and let the
    caller skip the insert so the legacy BLOB cosine path carries the load."""
    expected = EMBED_DIM * 4  # float32 = 4 bytes/elem
    if len(emb_blob) == expected:
        return True
    global _dim_mismatch_warned
    if not _dim_mismatch_warned:
        _dim_mismatch_warned = True
        got = len(emb_blob) // 4
        logger.warning(
            "vec0 mirror disabled: embed model %r emits %d-dim vectors but the "
            "notes_vec/dialog_vec tables are FLOAT[%d]. Set THREADKEEPER_EMBED_DIM=%d "
            "(then drop & recreate the *_vec tables) to enable the fast KNN path; "
            "falling back to the legacy Python cosine path until then.",
            EMBED_MODEL_NAME, got, EMBED_DIM, got,
        )
    return False

_model = None
_model_lock = threading.RLock()
_last_used_at = 0.0
_generation_models: dict[str, object] = {}

_FASTEMBED_HUB_ALLOW_PATTERNS = (
    "config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "preprocessor_config.json",
    "model_optimized.onnx",
)


def _fastembed_snapshot_path(
    model_id: str | None = None,
    revision: str | None = None,
) -> str:
    """Return the pinned FastEmbed artifact snapshot for the active model.

    FastEmbed 0.8's public ``TextEmbedding`` constructor accepts arbitrary
    keyword arguments but does not forward ``revision`` to its Hub download
    helper. Resolve the registry's actual Hugging Face source ourselves, then
    hand FastEmbed that immutable local snapshot via ``specific_model_path``.
    This keeps its model registry/pooling behavior while making the artifact
    choice explicit and testable.
    """
    from fastembed import TextEmbedding  # type: ignore
    from huggingface_hub import snapshot_download  # type: ignore

    source = next(
        (
            model.get("sources", {}).get("hf")
            for model in TextEmbedding.list_supported_models()
            if model.get("model", "").lower()
            == (model_id or FASTEMBED_MODEL_ID).lower()
        ),
        None,
    )
    if not source:
        raise ValueError(
            f"FastEmbed model {(model_id or FASTEMBED_MODEL_ID)!r} has no Hugging Face source; "
            "choose a supported model with an HF source to use a pinned revision."
        )
    return str(snapshot_download(
        repo_id=source,
        revision=revision or EMBED_REVISION,
        cache_dir=str(EMBED_CACHE_DIR),
        allow_patterns=list(_FASTEMBED_HUB_ALLOW_PATTERNS),
        local_files_only=EMBED_LOCAL_FILES_ONLY,
    ))


def prefetch_embedding_model() -> str:
    """Download (or verify from cache) the active pinned embedding snapshot.

    CI calls this before entering offline test mode; deployers can use it to
    prime an air-gapped cache without loading ONNX Runtime or encoding text.
    """
    if EMBED_BACKEND == "sentence-transformers":
        from huggingface_hub import snapshot_download  # type: ignore
        return str(snapshot_download(
            repo_id=EMBED_MODEL_NAME,
            revision=EMBED_REVISION,
            cache_dir=str(EMBED_CACHE_DIR),
            local_files_only=EMBED_LOCAL_FILES_ONLY,
        ))
    return _fastembed_snapshot_path()

def _local_files_only_kwargs() -> dict:
    """Extend the offline switch to the sentence-transformers loader.

    The ONNX path resolves its snapshot with ``local_files_only`` already;
    without this the PyTorch path would still reach for the Hub. Passed only
    when set, so the default call is unchanged.
    """
    return {"local_files_only": True} if EMBED_LOCAL_FILES_ONLY else {}


def _get_model():
    """Lazily load and cache the embedding model for the active backend.

    'onnx' (default) → fastembed.TextEmbedding (ONNX Runtime, no PyTorch).
    'sentence-transformers' → the legacy PyTorch path (opt-in fallback).
    """
    global _model
    if not SEMANTIC_AVAILABLE:
        return None
    with _model_lock:
        if _model is None:
            logger.info(
                "loading pinned embedding model backend=%s model=%s revision=%s",
                EMBED_BACKEND, EMBED_MODEL_NAME, EMBED_REVISION,
            )
            if EMBED_BACKEND == "sentence-transformers":
                from sentence_transformers import SentenceTransformer  # type: ignore
                _model = SentenceTransformer(
                    EMBED_MODEL_NAME,
                    cache_folder=str(EMBED_CACHE_DIR),
                    revision=EMBED_REVISION,
                    **_local_files_only_kwargs(),
                )
            else:  # 'onnx' (default)
                from fastembed import TextEmbedding  # type: ignore
                # fastembed 0.8 intentionally moved this model to mean pooling.
                # Our dependency pin + generation fingerprint make that change
                # explicit and safely migratable, so its generic legacy warning
                # is noise for every MCP process.
                with warnings.catch_warnings():
                    warnings.filterwarnings(
                        "ignore",
                        message=r"The model .* now uses mean pooling .*",
                        category=UserWarning,
                    )
                    _model = TextEmbedding(
                        model_name=FASTEMBED_MODEL_ID,
                        specific_model_path=_fastembed_snapshot_path(),
                    )
        return _model


def model_loaded() -> bool:
    """True when this process currently holds the embedding model in RAM."""
    with _model_lock:
        return _model is not None


def last_used_at() -> float:
    """Wall-clock time of this process's last encode through the model.

    Lets the memory guard tell a HOT model apart from a cold one: with an
    active ingester, an unloaded model is lazily reloaded within seconds, so
    trimming it is net-negative (fresh copy resident while the freed arenas
    are still mapped). 0.0 when the model was never used."""
    return _last_used_at


def unload_model() -> bool:
    """Drop the cached embedding model so GC can reclaim Python references.

    Python allocators and PyTorch may keep arenas mapped, so RSS reduction is
    best-effort. The next semantic call lazily reloads the model.
    """
    global _model
    with _model_lock:
        if _model is None and not _generation_models:
            return False
        model = _model
        _model = None
        older = list(_generation_models.values())
        _generation_models.clear()
    try:
        to = getattr(model, "to", None)
        if callable(to):
            to("cpu")
    except Exception:
        pass
    del model, older
    return True

def _encode(texts: list[str]):
    """Backend-agnostic batch encode → L2-normalized float32 array of shape
    (len(texts), EMBED_DIM), or None when semantic search is unavailable.

    Both backends are normalized to unit length here so the dot product used
    by the vec0 and legacy paths equals cosine similarity, regardless of
    whether the backend already normalizes.
    """
    global _last_used_at
    from . import config as _cfg  # read live (hot-reloadable flag)
    # Route via the host socket only when a host can actually exist. Under an
    # explicit THREADKEEPER_DISABLE_BG_DAEMONS pause (menu-bar power button,
    # test suites) ensure_host_running() never spawns one, so socket routing
    # could only degrade every query to the fts fallback — keep the local
    # model path so pausing the loops doesn't silently kill semantic search.
    if (
        _cfg.DAEMON_HOST_ENABLED
        and _cfg.PROCESS_ROLE == "server"
        and not _cfg.DISABLE_BG_DAEMONS
    ):
        vecs = host_embed.embed_via_host(list(texts), _cfg.HOST_SOCK_PATH)
        if vecs is None:
            if _cfg.THIN_EMBED_FALLBACK == "local":
                pass  # fall through to the local model below
            else:
                return None  # fts fallback: caller degrades to FTS
        else:
            import numpy as np  # type: ignore
            arr = np.asarray(vecs, dtype="float32")
            norms = np.linalg.norm(arr, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            _last_used_at = time.time()
            return (arr / norms).astype("float32")
    with _model_lock:
        m = _get_model()
        if m is None:
            return None
        _last_used_at = time.time()
        import numpy as np  # type: ignore
        if EMBED_BACKEND == "sentence-transformers":
            arr = np.asarray(m.encode(list(texts)), dtype="float32")
        else:  # fastembed generator → stack
            arr = np.asarray(list(m.embed(list(texts))), dtype="float32")
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (arr / norms).astype("float32")


def encode_many(texts: list[str]):
    """Public batch encoder for the migration command. Returns the same
    normalized float32 array as `_encode`, or None when unavailable."""
    return _encode(texts)


def _generation_parts(generation: str) -> tuple[str, str, str, int]:
    """Parse our stable fingerprint without treating it as executable config."""
    parts = generation.split(":")
    if len(parts) < 2:
        raise ValueError(f"invalid embedding generation: {generation!r}")
    values: dict[str, str] = {}
    for part in parts[2:]:
        key, sep, value = part.partition("=")
        if sep:
            values[key] = value
    return (
        parts[0], parts[1], values.get("revision", ""),
        int(values.get("dim", EMBED_DIM)),
    )


def _encode_for_generation(texts: list[str], generation: str):
    """Encode a query in the durable active space, not merely today's config.

    During an upgrade the active pointer can intentionally name an older model
    revision. The process loads that pinned artifact locally until activation;
    a thin server's current-generation host socket is therefore never used for
    this path. Missing legacy runtime support degrades to lexical search.
    """
    if generation in {embedding_fingerprint(), embedding_fingerprint(contextual=False)}:
        return _encode(texts)
    if not SEMANTIC_AVAILABLE:
        return None
    backend, model_name, revision, expected_dim = _generation_parts(generation)
    with _model_lock:
        model = _generation_models.get(generation)
        if model is None:
            if backend == "sentence-transformers":
                from sentence_transformers import SentenceTransformer  # type: ignore
                model = SentenceTransformer(
                    model_name, cache_folder=str(EMBED_CACHE_DIR), revision=revision,
                    **_local_files_only_kwargs(),
                )
            elif backend == "onnx":
                from fastembed import TextEmbedding  # type: ignore
                model = TextEmbedding(
                    model_name=model_name,
                    specific_model_path=_fastembed_snapshot_path(model_name, revision),
                )
            else:
                raise ValueError(f"unsupported embedding backend {backend!r}")
            _generation_models[generation] = model
        import numpy as np  # type: ignore
        if backend == "sentence-transformers":
            arr = np.asarray(model.encode(list(texts)), dtype="float32")
        else:
            arr = np.asarray(list(model.embed(list(texts))), dtype="float32")
    if arr.ndim != 2 or arr.shape[1] != expected_dim:
        logger.warning("active embedding generation %s emitted an unexpected shape %s",
                       generation, getattr(arr, "shape", None))
        return None
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (arr / norms).astype("float32")


def _runtime_major_minor(package: str) -> str:
    try:
        raw = importlib_metadata.version(package)
    except importlib_metadata.PackageNotFoundError:
        return "unknown"
    parts = raw.split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else raw


def embedding_fingerprint(*, contextual: bool = True) -> str:
    """Identity of the vector space used for both documents and queries.

    ``embed_backend='onnx'`` alone is insufficient: model, dimension, pooling
    and runtime changes can produce incompatible vectors while keeping the same
    backend label. Major.minor is intentional; pyproject pins the compatible
    runtime family and avoids a full re-embed for patch-only releases.
    """
    if EMBED_BACKEND == "sentence-transformers":
        runtime = _runtime_major_minor("sentence-transformers")
        model = EMBED_MODEL_NAME
        pooling = "model-default"
    else:
        runtime = _runtime_major_minor("fastembed")
        model = FASTEMBED_MODEL_ID
        pooling = "mean"
    fingerprint = (
        f"{EMBED_BACKEND}:{model}:revision={EMBED_REVISION}:dim={EMBED_DIM}:"
        f"pool={pooling}:runtime={runtime}"
    )
    return fingerprint + (":text=context-v1" if contextual else "")


def embed_tag(blob: Optional[bytes]) -> Optional[str]:
    """Vector-generation tag stored alongside a freshly written embedding."""
    # Immediate writers still embed the raw body. The bounded ingest backfill
    # stages contextual vectors after the source and its metadata are durable.
    return embedding_fingerprint(contextual=False) if blob is not None else None


def embedding_index_health(conn: sqlite3.Connection) -> dict[str, int | str]:
    """Return current-generation coverage without mutating/backfilling rows."""
    from .memory_compat import active_generation, coverage, generation_state

    configured = embedding_fingerprint()
    active = active_generation(conn, configured, ensure=False)
    state = generation_state(conn, configured, ensure=False)
    staged = coverage(conn, active)

    def _count(sql: str, params: tuple = ()) -> int:
        try:
            return int(conn.execute(sql, params).fetchone()[0])
        except sqlite3.OperationalError:
            return 0

    note_join, note_embedding = _note_embedding_parts(conn, "n")
    dialog_join, dialog_embedding = _dialog_embedding_parts(conn, "d")
    notes_legacy = _count(
        f"SELECT COUNT(*) FROM notes n {note_join} "
        f"WHERE {note_embedding} IS NOT NULL AND n.embed_backend=?", (active,)
    )
    dialog_legacy = _count(
        f"SELECT COUNT(*) FROM dialog_messages d {dialog_join} "
        f"WHERE {dialog_embedding} IS NOT NULL AND d.embed_backend=?", (active,)
    )
    return {
        "generation": active,
        "configured_generation": configured,
        "staging_generation": str(state["staging_generation"] or ""),
        "migration_state": str(state["state"]),
        "notes_total": _count("SELECT COUNT(*) FROM notes"),
        "notes_current": max(notes_legacy, int(staged["notes_valid"])),
        "notes_staged": int(staged["notes_valid"]),
        # Post-migration notes_vec is keyed by rowid via notes_vec_map.gid;
        # pre-migration it is keyed directly by the integer note id.
        "notes_vec": _count(
            "SELECT COUNT(*) FROM notes n "
            "JOIN notes_vec_map m ON m.gid=n.id "
            "JOIN notes_vec v ON v.rowid=m.rowid "
            "WHERE n.embed_backend=?", (active,),
        ) if _notes_mapped(conn) else _count(
            "SELECT COUNT(*) FROM notes n JOIN notes_vec v ON v.id=n.id "
            "WHERE n.embed_backend=?", (active,),
        ),
        "dialog_total": _count("SELECT COUNT(*) FROM dialog_messages"),
        "dialog_current": max(dialog_legacy, int(staged["dialogs_valid"])),
        "dialog_staged": int(staged["dialogs_valid"]),
        "dialog_vec": _count(
            "SELECT COUNT(*) FROM dialog_messages d "
            "JOIN dialog_vec_map m ON m.uuid=d.uuid "
            "JOIN dialog_vec v ON v.rowid=m.rowid "
            "WHERE d.embed_backend=?", (active,),
        ),
    }


def _embed(text: str) -> Optional[bytes]:
    arr = _encode([text])
    if arr is None:
        return None
    return arr[0].astype("float32").tobytes()


def _cosine_search(conn: sqlite3.Connection, query: str, k: int) -> list[dict]:
    """Top-k cosine over notes. Uses vec0 ANN when available."""
    import numpy as np  # type: ignore
    from .memory_compat import active_generation, active_vectors_present

    active = active_generation(conn, embedding_fingerprint(), ensure=False)
    qa = _encode_for_generation([query], active)
    if qa is None:
        return []
    qv = qa[0]
    # A generation built by the compatibility gate lives in its own staging
    # store. It must be searched there rather than through the single vec0
    # mirror, which can only hold one base-table vector per memory.
    if _vec_on() and not active_vectors_present(conn, active):
        try:
            hits = _vec0_notes_search(
                conn, qv.tobytes(), k, embed_backend=active
            )
            # A filtered vec0 query can return fewer than k rows when stale
            # embedding generations or legacy orphans consume KNN slots.
            # Re-score the current generation in Python for an exact fallback.
            if len(hits) >= k:
                return hits
        except sqlite3.OperationalError:
            pass  # fall through to legacy
    # Legacy Python-side path
    from .retrieval_text import candidate_where
    where, scope_params = candidate_where(conn, "note", "n")
    join, effective_embedding = _note_embedding_parts(conn, "n")
    rows = conn.execute(
        "SELECT n.id, n.content, n.kind, n.thread_id, n.created_at, n.project_id, n.memory_scope, "
        "       g.embedding AS embedding, g.source_hash, r.embedding_text AS retrieval_content "
        "FROM notes n JOIN embedding_generation_vectors g ON "
        "g.generation=? AND g.memory_kind='note' AND g.memory_id=CAST(n.id AS TEXT) "
        "LEFT JOIN retrieval_documents r ON r.memory_kind='note' AND r.memory_id=CAST(n.id AS TEXT) "
        f"WHERE {where} "
        "UNION ALL "
        "SELECT n.id, n.content, n.kind, n.thread_id, n.created_at, n.project_id, n.memory_scope, "
        f"       {effective_embedding} AS embedding, NULL AS source_hash, NULL AS retrieval_content FROM notes n {join} "
        f"WHERE {where} AND {effective_embedding} IS NOT NULL AND n.embed_backend=? "
        "AND NOT EXISTS (SELECT 1 FROM embedding_generation_vectors g "
        "WHERE g.generation=? AND g.memory_kind='note' "
        "AND g.memory_id=CAST(n.id AS TEXT))",
        (active, *scope_params, *scope_params, active, active),
    ).fetchall()
    if not rows:
        return []
    scored = []
    for r in rows:
        if not _current_vector_source(r, active, "note"):
            continue
        v = np.frombuffer(r["embedding"], dtype="float32")
        scored.append((float(np.dot(qv, v)), r))
    scored.sort(key=lambda x: -x[0])
    return [{"score": s, **dict(r)} for s, r in scored[:k]]


def _vec0_notes_search(conn: sqlite3.Connection, qv_blob: bytes,
                       k: int, embed_backend: str = "") -> list[dict]:
    """vec0 KNN over notes_vec, joined back to notes for payload.
    Distance is squared-Euclidean on normalized vectors; we convert to
    cosine score for compatibility with the legacy result shape:
        cos(q, v) = 1 - dist²/2  for unit-norm vectors.

    Over-fetches from vec0: an orphaned vec row (a note deleted before the
    delete-sync existed — notes.id is AUTOINCREMENT so the id is never reused)
    consumes a KNN slot but is dropped by the inner join, shrinking the result
    below `k`. We pull extra candidates so the join still yields `k` live hits,
    then trim. `_vec_delete_note` keeps new deletes clean; this drains any
    legacy orphan backlog gracefully.
    """
    want = max(1, int(k))
    fetch_k = max(want * 8, 40) if embed_backend else want * 2 + 8
    if _notes_mapped(conn):
        # Post-migration: notes.id is TEXT, joined via the notes_vec_map bridge.
        sql = (
            "SELECT n.id, n.content, n.kind, n.thread_id, n.created_at, "
            "       n.project_id, n.memory_scope, "
            "       v.distance "
            "FROM notes_vec v "
            "JOIN notes_vec_map m ON m.rowid = v.rowid "
            "JOIN notes n ON n.id = m.gid "
            "WHERE v.embedding MATCH ? AND k = ?"
        )
    else:
        sql = (
            "SELECT n.id, n.content, n.kind, n.thread_id, n.created_at, "
            "       n.project_id, n.memory_scope, "
            "       v.distance "
            "FROM notes_vec v "
            "JOIN notes n ON n.id = v.id "
            "WHERE v.embedding MATCH ? AND k = ?"
        )
    from .retrieval_text import candidate_where
    where, scope_params = candidate_where(conn, "note", "n")
    params: list = [qv_blob, fetch_k]
    sql += f" AND ({where})"
    params.extend(scope_params)
    if embed_backend:
        sql += " AND n.embed_backend = ?"
        params.append(embed_backend)
    sql += " ORDER BY v.distance"
    rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        score = max(-1.0, min(1.0, 1.0 - (r["distance"] ** 2) / 2.0))
        d = {k_: r[k_] for k_ in ("id", "content", "kind",
                                  "thread_id", "created_at", "project_id",
                                  "memory_scope")}
        d["score"] = float(score)
        out.append(d)
    return out[:want]


def _dialog_cosine_search(conn, query: str, k: int,
                          role: str = "") -> list[dict]:
    """Top-k cosine over dialog_messages. Uses vec0 ANN when available."""
    import numpy as np  # type: ignore
    from .memory_compat import active_generation, active_vectors_present

    active = active_generation(conn, embedding_fingerprint(), ensure=False)
    qa = _encode_for_generation([query], active)
    if qa is None:
        return []
    qv = qa[0]
    if _vec_on() and not active_vectors_present(conn, active):
        try:
            hits = _vec0_dialog_search(
                conn, qv.tobytes(), k, role=role, embed_backend=active
            )
            if len(hits) >= k:
                return hits
        except sqlite3.OperationalError:
            pass
    from .retrieval_text import candidate_where
    where, scope_params = candidate_where(conn, "dialog", "d")
    join, effective_embedding = _dialog_embedding_parts(conn, "d")
    sql = (
        "SELECT d.uuid, d.role, d.project, d.session_id, d.content, "
        "       d.project_id, d.memory_scope, d.created_at, g.embedding AS embedding, g.source_hash, r.embedding_text AS retrieval_content "
        "FROM dialog_messages d JOIN embedding_generation_vectors g ON "
        "g.generation=? AND g.memory_kind='dialog' "
        "AND g.memory_id=CAST(d.uuid AS TEXT)"
        " LEFT JOIN retrieval_documents r ON r.memory_kind='dialog' AND r.memory_id=d.uuid"
    )
    sql += f" WHERE {where}"
    params: list = [active, *scope_params]
    if role:
        sql += " AND d.role=?"
        params.append(role)
    sql += " UNION ALL "
    sql += (
        "SELECT d.uuid, d.role, d.project, d.session_id, d.content, "
        f"       d.project_id, d.memory_scope, d.created_at, {effective_embedding} AS embedding, NULL AS source_hash, NULL AS retrieval_content "
        f"FROM dialog_messages d {join} "
        f"WHERE {where} AND {effective_embedding} IS NOT NULL AND d.embed_backend=? "
        "AND NOT EXISTS (SELECT 1 FROM embedding_generation_vectors g "
        "WHERE g.generation=? AND g.memory_kind='dialog' "
        "AND g.memory_id=CAST(d.uuid AS TEXT))"
    )
    params.extend([*scope_params, active, active])
    if role:
        sql += " AND d.role=?"
        params.append(role)
    rows = conn.execute(sql, params).fetchall()
    if not rows:
        return []
    scored = []
    for r in rows:
        if not _current_vector_source(r, active, "dialog"):
            continue
        v = np.frombuffer(r["embedding"], dtype="float32")
        scored.append((float(np.dot(qv, v)), r))
    scored.sort(key=lambda x: -x[0])
    return [{"score": s, **dict(r)} for s, r in scored[:k]]


def _current_vector_source(row, generation: str, kind: str) -> bool:
    from .memory_compat import source_hash
    from .retrieval_text import contextual
    if not contextual(generation):
        return True
    if row["source_hash"] is None:
        return True
    return row["retrieval_content"] is not None and row["source_hash"] == source_hash(kind, row["retrieval_content"])


def _notes_mapped(conn: sqlite3.Connection) -> bool:
    """True on a migrated DB where notes.id is TEXT and notes_vec is keyed via
    the notes_vec_map sidecar (mirrors dialog_vec_map)."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='notes_vec_map'"
    ).fetchone() is not None


def _note_embedding_parts(
    conn: sqlite3.Connection,
    alias: str = "n",
) -> tuple[str, str]:
    """Return (JOIN SQL, effective-vector expression) for a notes alias.

    The expression prefers the legacy BLOB when present so partially migrated
    databases remain readable, otherwise it reads the canonical vec0 value.
    """
    if not _vec_readable(conn, "notes_vec"):
        return "", f"{alias}.embedding"
    if _notes_mapped(conn):
        join = (
            f"LEFT JOIN notes_vec_map nvm ON nvm.gid={alias}.id "
            "LEFT JOIN notes_vec nv ON nv.rowid=nvm.rowid"
        )
    else:
        join = f"LEFT JOIN notes_vec nv ON nv.id={alias}.id"
    return join, f"COALESCE({alias}.embedding, nv.embedding)"


def _dialog_embedding_parts(
    conn: sqlite3.Connection,
    alias: str = "d",
) -> tuple[str, str]:
    """Return (JOIN SQL, effective-vector expression) for a dialog alias."""
    if not _vec_readable(conn, "dialog_vec"):
        return "", f"{alias}.embedding"
    join = (
        f"LEFT JOIN dialog_vec_map dvm ON dvm.uuid={alias}.uuid "
        "LEFT JOIN dialog_vec dv ON dv.rowid=dvm.rowid"
    )
    return join, f"COALESCE({alias}.embedding, dv.embedding)"


def _vec_readable(conn: sqlite3.Connection, table: str) -> bool:
    """Whether this specific connection can query a vec0 virtual table.

    Normal thread-keeper connections load sqlite-vec individually. Sync tests
    and external callers can hold raw sqlite3 connections even when another
    connection made the process-global vec probe succeed, so capability must
    be verified per connection before emitting a vec JOIN.
    """
    if not _vec_on():
        return False
    try:
        conn.execute(f"SELECT embedding FROM {table} LIMIT 0")
        return True
    except sqlite3.OperationalError:
        return False


def _clear_redundant_blob(
    conn: sqlite3.Connection,
    table: str,
    key_column: str,
    key,
) -> None:
    """Clear a base-table BLOB after its vec0 write succeeded.

    Embeddings are derived local state, so suppress sync capture for this
    storage-only update. ``applying_guard`` is re-entrant because sync rebuilds
    can already be inside it when they call the vec upsert helpers.
    """
    from .sync.capture import applying_guard

    with applying_guard(conn):
        conn.execute(
            f"UPDATE {table} SET embedding=NULL "
            f"WHERE {key_column}=? AND embedding IS NOT NULL",
            (key,),
        )


def _vec_upsert_note(conn: sqlite3.Connection, note_id,
                     emb_blob: Optional[bytes]) -> bool:
    """Store a note embedding in vec0 and remove the redundant base BLOB.

    Returns True only when vec0 accepted the vector. Pre-migration it is keyed
    by integer notes.id; post-migration by notes_vec_map + global TEXT id.
    """
    if not _vec_on() or emb_blob is None or not _vec_dim_ok(emb_blob):
        return False
    try:
        if _notes_mapped(conn):
            gid = str(note_id)
            row = conn.execute(
                "SELECT rowid FROM notes_vec_map WHERE gid=?", (gid,)
            ).fetchone()
            if row is None:
                cur = conn.execute(
                    "INSERT INTO notes_vec_map(gid) VALUES (?)", (gid,)
                )
                vec_rowid = cur.lastrowid
            else:
                vec_rowid = row[0] if not hasattr(row, "keys") else row["rowid"]
            conn.execute(
                "INSERT OR REPLACE INTO notes_vec(rowid, embedding) VALUES (?, ?)",
                (vec_rowid, emb_blob),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO notes_vec(id, embedding) VALUES (?, ?)",
                (note_id, emb_blob),
            )
        _clear_redundant_blob(conn, "notes", "id", note_id)
        return True
    except sqlite3.OperationalError:
        return False  # vec0 missing on this connection — BLOB remains fallback


def _vec_delete_note(conn: sqlite3.Connection, note_id: int) -> None:
    """Drop a note's row from notes_vec so vec0 stays in sync with notes on
    delete. No-op when vec0 isn't loaded. Mirror of `_vec_upsert_note` for the
    delete path: without it, deleting a note (e.g. consolidate merge) leaves a
    permanent orphan vec row — notes.id is AUTOINCREMENT so the id is never
    reused — that consumes a KNN slot and is then dropped by the join in
    `_vec0_notes_search`, shrinking results below `k` and accumulating dead
    index entries over time."""
    if not _vec_on():
        return
    try:
        if _notes_mapped(conn):
            gid = str(note_id)
            row = conn.execute(
                "SELECT rowid FROM notes_vec_map WHERE gid=?", (gid,)
            ).fetchone()
            if row is not None:
                vec_rowid = row[0] if not hasattr(row, "keys") else row["rowid"]
                conn.execute("DELETE FROM notes_vec WHERE rowid=?", (vec_rowid,))
                conn.execute("DELETE FROM notes_vec_map WHERE gid=?", (gid,))
        else:
            conn.execute("DELETE FROM notes_vec WHERE id=?", (note_id,))
    except sqlite3.OperationalError:
        pass  # vec0 table missing on this connection — silent fall-through


def _vec_delete_dialog(conn: sqlite3.Connection, uuid: str) -> None:
    """Drop a message's row from dialog_vec (and its map entry). Mirror of
    `_vec_delete_note`; a no-op when vec0 isn't loaded on this connection."""
    if not _vec_on():
        return
    try:
        row = conn.execute(
            "SELECT rowid FROM dialog_vec_map WHERE uuid=?", (uuid,)
        ).fetchone()
        if row is not None:
            vec_rowid = row[0] if not hasattr(row, "keys") else row["rowid"]
            conn.execute("DELETE FROM dialog_vec WHERE rowid=?", (vec_rowid,))
            conn.execute("DELETE FROM dialog_vec_map WHERE uuid=?", (uuid,))
    except sqlite3.OperationalError:
        pass  # vec0 table missing on this connection — silent fall-through


def _vec_upsert_dialog(conn: sqlite3.Connection, uuid: str,
                       emb_blob: Optional[bytes]) -> bool:
    """Store a dialog embedding in vec0 and remove the redundant base BLOB."""
    if not _vec_on() or emb_blob is None or not _vec_dim_ok(emb_blob):
        return False
    try:
        row = conn.execute(
            "SELECT rowid FROM dialog_vec_map WHERE uuid=?", (uuid,)
        ).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO dialog_vec_map(uuid) VALUES (?)", (uuid,)
            )
            vec_rowid = cur.lastrowid
        else:
            vec_rowid = row[0] if not hasattr(row, "keys") else row["rowid"]
        conn.execute(
            "INSERT OR REPLACE INTO dialog_vec(rowid, embedding) VALUES (?, ?)",
            (vec_rowid, emb_blob),
        )
        _clear_redundant_blob(conn, "dialog_messages", "uuid", uuid)
        return True
    except sqlite3.OperationalError:
        return False


def _vec0_dialog_search(conn: sqlite3.Connection, qv_blob: bytes,
                        k: int, role: str = "",
                        embed_backend: str = "") -> list[dict]:
    """vec0 KNN over dialog_vec, joined via dialog_vec_map.uuid back to
    dialog_messages for payload."""
    sql = (
        "SELECT d.uuid, d.role, d.project, d.session_id, d.content, "
        "       d.project_id, d.memory_scope, "
        "       d.created_at, v.distance "
        "FROM dialog_vec v "
        "JOIN dialog_vec_map m ON m.rowid = v.rowid "
        "JOIN dialog_messages d ON d.uuid = m.uuid "
        "WHERE v.embedding MATCH ? AND k = ?"
    )
    from .retrieval_text import candidate_where
    where, scope_params = candidate_where(conn, "dialog", "d")
    params: list = [qv_blob, max(1, int(k))]
    sql += f" AND ({where})"
    params.extend(scope_params)
    if role:
        sql += " AND d.role = ?"
        params.append(role)
    if embed_backend:
        sql += " AND d.embed_backend = ?"
        params.append(embed_backend)
    sql += " ORDER BY v.distance"
    rows = conn.execute(sql, params).fetchall()
    out = []
    for r in rows:
        score = max(-1.0, min(1.0, 1.0 - (r["distance"] ** 2) / 2.0))
        d = {k_: r[k_] for k_ in ("uuid", "role", "project",
                                  "session_id", "content", "created_at",
                                  "project_id", "memory_scope")}
        d["score"] = float(score)
        out.append(d)
    return out

def _fts_search(conn: sqlite3.Connection, query: str,
                k: int, role: str = "") -> list[dict]:
    """FTS5 search over dialog_fts joined to dialog_messages. FTS5 ranks
    by BM25 (lower = better); we keep insertion order from the result for
    RRF (already ranked best-first by FTS5). dialog_fts is external-content
    (schema v2): rows map back via dialog_fts.rowid == dialog_messages.rowid."""
    from .helpers import _fts_query
    fq = _fts_query(query)
    if not fq:
        return []
    from .retrieval_text import candidate_where, use_context_index
    where, scope_params = candidate_where(conn, "dialog", "d")
    contextual = use_context_index(conn)
    index = "retrieval_fts" if contextual else "dialog_fts"
    index_join = (
        "JOIN retrieval_documents rd ON rd.rowid=f.rowid "
        "JOIN dialog_messages d ON rd.memory_kind='dialog' AND d.uuid=rd.memory_id "
        if contextual else "JOIN dialog_messages d ON d.rowid=f.rowid "
    )
    def _run(match_query: str):
        sql = (
            "SELECT d.uuid, d.role, d.project, d.session_id, d.content, "
            "       d.project_id, d.memory_scope, "
            f"       d.created_at, bm25({index}) AS lexical_score "
            f"FROM {index} f {index_join} "
            f"WHERE {index} MATCH ? AND ({where})"
        )
        params: list = [match_query, *scope_params]
        if role:
            sql += " AND d.role = ?"
            params.append(role)
        sql += " ORDER BY lexical_score, d.rowid DESC LIMIT ?"
        params.append(max(1, int(k)))
        return conn.execute(sql, params).fetchall()

    try:
        rows = _run(fq)
        if not rows and " " in fq:
            rows = _run(fq.replace(" ", " OR "))
    except sqlite3.OperationalError:
        # FTS reserved-char syntax error or table missing
        return []
    return [
        {
            "uuid": r["uuid"],
            "role": r["role"],
            "project": r["project"],
            "session_id": r["session_id"],
            "content": r["content"],
            "created_at": r["created_at"],
            "project_id": r["project_id"],
            "memory_scope": r["memory_scope"],
            "lexical_score": float(r["lexical_score"]),
        }
        for r in rows
    ]

def _rrf_combine(lists: list[list[dict]], top_n: int,
                 k_rrf: int = 60) -> list[dict]:
    """Reciprocal Rank Fusion. score = Σ 1/(rank + k_rrf) across input lists.
    De-duplicates by uuid. Returns up to top_n payloads sorted by score."""
    scores: dict[str, float] = {}
    payloads: dict[str, dict] = {}
    for lst in lists:
        for rank, item in enumerate(lst):
            uid = item.get("uuid")
            if not uid:
                continue
            scores[uid] = scores.get(uid, 0.0) + 1.0 / (rank + k_rrf)
            if uid not in payloads:
                payloads[uid] = item
    ranked = sorted(scores.items(), key=lambda x: -x[1])[:top_n]
    return [payloads[uid] for uid, _ in ranked]

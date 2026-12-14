"""Tenant-scoped encrypted call artifacts and expiring playback links."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from contextlib import closing

from database import get_db


def _cipher():
    from credential_profiles import cipher
    return cipher()


def _seal(value: bytes) -> bytes:
    return _cipher().encrypt(value)


def _open(value):
    return _cipher().decrypt(bytes(value))


def save_call_artifacts(call_id, workspace_id, *, recording=None, transcript=None, summary=None,
                        provider_recording_id=None, preserve_legacy_recording_url=False):
    """Encrypt customer-facing media/text before it reaches persistent storage."""
    provider_id_cipher = _seal(str(provider_recording_id).encode()) if provider_recording_id else None
    with closing(get_db()) as conn, conn:
        owner = conn.execute("SELECT user_id,provider_deletion_status,history_hidden FROM call_logs WHERE id=?", (call_id,)).fetchone()
        if not owner or owner["user_id"] != workspace_id or owner["provider_deletion_status"] in {"pending", "retrying", "deleted"}:
            return False
        # A call deleted while still processing may later receive a recording
        # callback. Keep only the encrypted provider ID needed for deletion;
        # never recreate its local recording, transcript, or summary.
        hidden = bool(owner["history_hidden"])
        recording_cipher = _seal(recording) if recording is not None and not hidden else None
        transcript_cipher = _seal(transcript.encode()) if transcript and not hidden else None
        summary_cipher = _seal(json.dumps(summary, ensure_ascii=False).encode()) if summary and not hidden else None
        if hidden and provider_id_cipher:
            conn.execute("""INSERT INTO call_artifact_deletion_queue(call_id,workspace_id,provider_recording_id_ciphertext)
                VALUES(?,?,?) ON CONFLICT(call_id) DO NOTHING""", (call_id, workspace_id, provider_id_cipher))
            conn.execute("UPDATE call_logs SET provider_deletion_status='pending',recording_status='deleting' WHERE id=? AND user_id=?",
                         (call_id, workspace_id))
            return True
        if hidden:
            return True
        conn.execute("""INSERT INTO call_artifacts(call_id,workspace_id,recording_ciphertext,
            transcript_ciphertext,summary_ciphertext,provider_recording_id_ciphertext,updated_at) VALUES(?,?,?,?,?,?,CURRENT_TIMESTAMP)
            ON CONFLICT(call_id) DO UPDATE SET
            recording_ciphertext=COALESCE(excluded.recording_ciphertext,call_artifacts.recording_ciphertext),
            transcript_ciphertext=COALESCE(excluded.transcript_ciphertext,call_artifacts.transcript_ciphertext),
            summary_ciphertext=COALESCE(excluded.summary_ciphertext,call_artifacts.summary_ciphertext),
            provider_recording_id_ciphertext=COALESCE(excluded.provider_recording_id_ciphertext,call_artifacts.provider_recording_id_ciphertext),
            updated_at=CURRENT_TIMESTAMP WHERE call_artifacts.workspace_id=excluded.workspace_id""",
            (call_id, workspace_id, recording_cipher, transcript_cipher, summary_cipher, provider_id_cipher))
        conn.execute("UPDATE call_logs SET transcript='',recording_url=CASE WHEN ? THEN recording_url ELSE '' END,summary='' WHERE id=? AND user_id=?",
                     (int(preserve_legacy_recording_url), call_id, workspace_id))
        if recording is not None:
            conn.execute("UPDATE call_logs SET recording_status='ready' WHERE id=? AND user_id=?", (call_id, workspace_id))
        if provider_recording_id:
            conn.execute("UPDATE call_logs SET provider_deletion_status='not_requested' WHERE id=? AND user_id=? AND provider_deletion_status='not_possible'", (call_id, workspace_id))
        conn.execute("UPDATE leads SET transcript='',recording_url=CASE WHEN ? THEN recording_url ELSE '' END WHERE call_sid=?", (int(preserve_legacy_recording_url), call_id))
        return True


def delete_call_artifact(call_id, workspace_id):
    with closing(get_db()) as conn, conn:
        owned = conn.execute("SELECT id FROM call_logs WHERE id=? AND user_id=?", (call_id, workspace_id)).fetchone()
        if not owned:
            return False
        conn.execute("DELETE FROM call_artifacts WHERE call_id=? AND workspace_id=?", (call_id, workspace_id))
        conn.execute("UPDATE call_logs SET transcript='',recording_url='',summary='',qualification='',notes='',outcome_evidence='',callback_at='',callback_requested_time='',recording_status='deleted' WHERE id=? AND user_id=?", (call_id, workspace_id))
        conn.execute("UPDATE leads SET transcript='',recording_url='',notes='',outcome_evidence='',callback_at='',callback_requested_time='' WHERE call_sid=?", (call_id,))
        return True


def delete_artifacts_for_phone(phone, workspace_id):
    import re
    digits = re.sub(r"\D", "", str(phone or ""))[-10:]
    if len(digits) != 10:
        raise ValueError("Enter a valid 10 digit phone number.")
    with closing(get_db()) as conn, conn:
        rows = conn.execute("SELECT id,phone FROM call_logs WHERE user_id=?", (workspace_id,)).fetchall()
        ids = [row["id"] for row in rows if re.sub(r"\D", "", str(row["phone"] or ""))[-10:] == digits]
        if not ids:
            return 0
        conn.executemany("DELETE FROM call_artifacts WHERE call_id=? AND workspace_id=?", [(item, workspace_id) for item in ids])
        conn.executemany("UPDATE call_logs SET transcript='',recording_url='',summary='',qualification='',notes='',outcome_evidence='',callback_at='',callback_requested_time='',recording_status='deleted' WHERE id=? AND user_id=?", [(item, workspace_id) for item in ids])
        conn.executemany("UPDATE leads SET transcript='',recording_url='',notes='',outcome_evidence='',callback_at='',callback_requested_time='' WHERE call_sid=?", [(item,) for item in ids])
        return len(ids)


def call_ids_for_phone(phone, workspace_id):
    import re
    digits = re.sub(r"\D", "", str(phone or ""))[-10:]
    if len(digits) != 10:
        raise ValueError("Enter a valid 10 digit phone number.")
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT id,phone FROM call_logs WHERE user_id=?", (workspace_id,)).fetchall()
    return [row["id"] for row in rows if re.sub(r"\D", "", str(row["phone"] or ""))[-10:] == digits]


def artifact_for_call(call_id, workspace_id):
    with closing(get_db()) as conn:
        row = conn.execute("SELECT * FROM call_artifacts WHERE call_id=? AND workspace_id=?",
                           (call_id, workspace_id)).fetchone()
    if not row:
        return None
    result = {"recording": None, "transcript": "", "summary": None, "provider_recording_id": ""}
    try:
        if row["recording_ciphertext"]:
            result["recording"] = _open(row["recording_ciphertext"])
        if row["transcript_ciphertext"]:
            result["transcript"] = _open(row["transcript_ciphertext"]).decode()
        if row["summary_ciphertext"]:
            result["summary"] = json.loads(_open(row["summary_ciphertext"]).decode())
        if row["provider_recording_id_ciphertext"]:
            result["provider_recording_id"] = _open(row["provider_recording_id_ciphertext"]).decode()
    except Exception:
        return None
    return result


def summary_for_call(call_id, workspace_id):
    with closing(get_db()) as conn:
        row = conn.execute("SELECT summary_ciphertext FROM call_artifacts WHERE call_id=? AND workspace_id=?",
                           (call_id, workspace_id)).fetchone()
    if not row or not row[0]:
        return None
    try:
        return json.loads(_open(row[0]).decode())
    except Exception:
        return None


def artifact_presence(call_id, workspace_id):
    with closing(get_db()) as conn:
        row = conn.execute("""SELECT (a.recording_ciphertext IS NOT NULL OR COALESCE(c.recording_url,'')!=''),
            transcript_ciphertext IS NOT NULL,summary_ciphertext IS NOT NULL
            FROM call_logs c LEFT JOIN call_artifacts a ON a.call_id=c.id AND a.workspace_id=c.user_id
            WHERE c.id=? AND c.user_id=?""", (call_id, workspace_id)).fetchone()
    return tuple(bool(value) for value in row) if row else (False, False, False)


def provider_recording_ids(call_ids, workspace_id):
    found = []
    with closing(get_db()) as conn:
        for call_id in dict.fromkeys(str(item) for item in call_ids):
            row = conn.execute("SELECT provider_recording_id_ciphertext FROM call_artifacts WHERE call_id=? AND workspace_id=?", (call_id, workspace_id)).fetchone()
            if row and row[0]:
                try:
                    found.append((call_id, _open(row[0]).decode()))
                except Exception:
                    raise ValueError("Encrypted recording metadata is unavailable.") from None
    return found


def queue_provider_deletions(call_ids, workspace_id):
    """Queue provider deletes while retaining the local artifact until confirmed."""
    ids = list(dict.fromkeys(str(item) for item in call_ids))
    queued, not_possible, already_deleted = [], [], []
    with closing(get_db()) as conn, conn:
        for call_id in ids:
            owner = conn.execute("SELECT provider_deletion_status FROM call_logs WHERE id=? AND user_id=?", (call_id, workspace_id)).fetchone()
            if not owner:
                continue
            if owner[0] == "deleted":
                already_deleted.append(call_id)
                continue
            if owner[0] == "not_possible":
                not_possible.append(call_id)
                continue
            if owner[0] in {"pending", "retrying"}:
                queued.append(call_id)
                continue
            row = conn.execute("SELECT provider_recording_id_ciphertext FROM call_artifacts WHERE call_id=? AND workspace_id=?",
                               (call_id, workspace_id)).fetchone()
            if not row or not row[0]:
                conn.execute("UPDATE call_logs SET provider_deletion_status='not_possible' WHERE id=? AND user_id=?", (call_id, workspace_id))
                # Deliberately log only a metric name, never a call or customer identifier.
                import logging
                logging.getLogger(__name__).info("provider_recording_deletion_not_possible count=1")
                conn.execute("DELETE FROM call_artifacts WHERE call_id=? AND workspace_id=?", (call_id, workspace_id))
                not_possible.append(call_id)
                continue
            conn.execute("""INSERT INTO call_artifact_deletion_queue(call_id,workspace_id,provider_recording_id_ciphertext)
                VALUES(?,?,?) ON CONFLICT(call_id) DO NOTHING""", (call_id, workspace_id, row[0]))
            conn.execute("DELETE FROM call_artifacts WHERE call_id=? AND workspace_id=?", (call_id, workspace_id))
            conn.execute("UPDATE call_logs SET transcript='',summary='',recording_url='' WHERE id=? AND user_id=?", (call_id, workspace_id))
            conn.execute("UPDATE leads SET transcript='',recording_url='' WHERE call_sid=?", (call_id,))
            conn.execute("UPDATE call_logs SET provider_deletion_status='pending' WHERE id=? AND user_id=?", (call_id, workspace_id))
            queued.append(call_id)
    return {"queued": queued, "not_possible": not_possible, "deleted": already_deleted}


def pending_provider_recording_deletions(limit=100):
    with closing(get_db()) as conn:
        rows = conn.execute("SELECT call_id,workspace_id,provider_recording_id_ciphertext FROM call_artifact_deletion_queue WHERE next_attempt_at<=CURRENT_TIMESTAMP ORDER BY next_attempt_at,created_at LIMIT ?", (max(1,min(int(limit),500)),)).fetchall()
    result=[]
    for row in rows:
        try:
            result.append((row["call_id"],row["workspace_id"],_open(row["provider_recording_id_ciphertext"]).decode()))
        except Exception:
            continue
    return result


def finish_provider_recording_deletion(call_id, workspace_id, success):
    with closing(get_db()) as conn, conn:
        if success:
            conn.execute("DELETE FROM call_artifact_deletion_queue WHERE call_id=? AND workspace_id=?", (call_id,workspace_id))
            conn.execute("DELETE FROM call_artifacts WHERE call_id=? AND workspace_id=?", (call_id,workspace_id))
            conn.execute("UPDATE call_logs SET provider_deletion_status='deleted',recording_status='deleted',transcript='',summary='' WHERE id=? AND user_id=?", (call_id,workspace_id))
            conn.execute("UPDATE leads SET transcript='',recording_url='' WHERE call_sid=?", (call_id,))
        else:
            conn.execute("""UPDATE call_artifact_deletion_queue SET attempts=attempts+1,last_attempt_at=CURRENT_TIMESTAMP,
                next_attempt_at=datetime('now', '+' || MIN(21600, 60 * (1 << MIN(attempts,9))) || ' seconds')
                WHERE call_id=? AND workspace_id=?""", (call_id,workspace_id))
            conn.execute("UPDATE call_logs SET provider_deletion_status='retrying' WHERE id=? AND user_id=?", (call_id,workspace_id))


def migrate_legacy_call_artifacts():
    """Move legacy transcripts/summaries and provider IDs in bounded transactions.

    Legacy Vobiz URLs remain private internal pointers until playback/deletion;
    call-history APIs expose only signed workspace-bound routes.
    """
    _cipher()  # fail closed at startup if the encryption key is unavailable
    migrated = 0
    last_id = ""
    while True:
        with closing(get_db()) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(call_logs)")}
            legacy_summary_fields = [name for name in ("summary_outcome", "promise_to_pay_date", "dispute_flag", "handover_needed") if name in columns]
            selected = ["id", "user_id", "transcript", "summary", "recording_id", *legacy_summary_fields]
            needs_migration = ["COALESCE(transcript,'')!=''", "COALESCE(summary,'')!=''", "COALESCE(recording_id,'')!=''"]
            if "summary_outcome" in legacy_summary_fields:
                needs_migration.append("COALESCE(summary_outcome,'')!=''")
            if "promise_to_pay_date" in legacy_summary_fields:
                needs_migration.append("COALESCE(promise_to_pay_date,'')!=''")
            if "dispute_flag" in legacy_summary_fields:
                needs_migration.append("COALESCE(dispute_flag,0)!=0")
            if "handover_needed" in legacy_summary_fields:
                needs_migration.append("COALESCE(handover_needed,0)!=0")
            rows = [dict(row) for row in conn.execute(
                f"SELECT {','.join(selected)} FROM call_logs WHERE id>? AND ({' OR '.join(needs_migration)}) ORDER BY id LIMIT 100",
                (last_id,)).fetchall()]
        if not rows:
            break
        last_id = rows[-1]["id"]
        for row in rows:
            summary = row.get("summary")
            if summary:
                try:
                    summary = json.loads(summary)
                except (TypeError, ValueError):
                    summary = None
                if isinstance(summary, dict):
                    allowed = {"outcome", "promise_to_pay_date", "dispute_flag", "handover_needed"}
                    summary = {key: summary[key] for key in allowed if key in summary}
                    if not summary:
                        summary = None
                else:
                    summary = None
            legacy_summary_present = any(row.get(name) not in (None, "", 0, False)
                                         for name in ("summary_outcome", "promise_to_pay_date", "dispute_flag", "handover_needed"))
            if legacy_summary_present:
                legacy_values = {"outcome": row.get("summary_outcome"),
                    "promise_to_pay_date": row.get("promise_to_pay_date"),
                    "dispute_flag": bool(row.get("dispute_flag")),
                    "handover_needed": bool(row.get("handover_needed"))}
                summary = {**(summary or {}), **legacy_values}
            else:
                summary = summary or None
            saved = save_call_artifacts(row["id"], row["user_id"], transcript=row.get("transcript"), summary=summary,
                provider_recording_id=row.get("recording_id") or None, preserve_legacy_recording_url=True)
            if not saved:
                continue
            with closing(get_db()) as conn, conn:
                clear = ["outcome_evidence=''", "recording_id=''"]
                for name in legacy_summary_fields:
                    clear.append(f"{name}={'0' if name in ('dispute_flag','handover_needed') else chr(39)+chr(39)}")
                conn.execute(f"UPDATE call_logs SET {','.join(clear)} WHERE id=? AND user_id=?",
                             (row["id"], row["user_id"]))
                conn.execute("UPDATE leads SET transcript='',outcome_evidence='' WHERE call_sid=?", (row["id"],))
                conn.execute("UPDATE callbacks SET notes='' WHERE call_sid=?", (row["id"],))
            migrated += 1
    return migrated


def _signing_keys():
    """Return (key id, key) pairs; first signs, all keys verify during rotation."""
    import os
    configured = [part.strip() for part in os.environ.get("CALL_ARTIFACT_SIGNING_KEY", "").split(",") if part.strip()]
    configured += [part.strip() for part in os.environ.get("CALL_ARTIFACT_SIGNING_KEY_PREVIOUS", "").split(",") if part.strip()]
    keys = [(hashlib.sha256(value.encode()).hexdigest()[:12], hashlib.sha256(value.encode()).digest()) for value in configured]
    # Backward-compatible verification for links signed before the dedicated secret existed.
    cipher = _cipher()
    fernets = getattr(cipher, "_fernets", [cipher])
    keys.extend(("legacy", hashlib.sha256(item._signing_key + b"/call-artifact-url/v1").digest()) for item in fernets)
    return keys


def _signed_path(call_id, workspace_id, resource, ttl=120):
    expires = int(time.time()) + max(30, min(int(ttl), 300))
    key_id, key = _signing_keys()[0]
    payload = f"{key_id}:{resource}:{workspace_id}:{call_id}:{expires}".encode()
    signature = base64.urlsafe_b64encode(hmac.new(key, payload, hashlib.sha256).digest()).decode().rstrip("=")
    from urllib.parse import quote
    return f"/api/call-logs/{quote(str(call_id), safe='')}/{resource}?workspace={quote(str(workspace_id), safe='')}&expires={expires}&kid={key_id}&signature={signature}"


def signed_recording_path(call_id, workspace_id, ttl=120):
    return _signed_path(call_id, workspace_id, "recording", ttl)


def signed_artifact_path(call_id, workspace_id, ttl=120):
    return _signed_path(call_id, workspace_id, "artifacts", ttl)


def _verify_signature(call_id, workspace_id, expires, signature, resource, key_id=None):
    try:
        exp = int(expires)
        if exp < int(time.time()) or exp > int(time.time()) + 300:
            return False
        for candidate_id, key in _signing_keys():
            if key_id and candidate_id != key_id:
                continue
            # Old short-lived links omitted a key ID. Continue validating them
            # with the legacy payload only while the provider key remains loaded.
            payload = (f"{candidate_id}:{resource}:{workspace_id}:{call_id}:{exp}" if key_id
                       else f"{resource}:{workspace_id}:{call_id}:{exp}").encode()
            expected = base64.urlsafe_b64encode(hmac.new(key, payload, hashlib.sha256).digest()).decode().rstrip("=")
            if hmac.compare_digest(expected, str(signature or "")):
                return True
        return False
    except Exception:
        return False


def verify_recording_signature(call_id, workspace_id, expires, signature, key_id=None):
    return _verify_signature(call_id, workspace_id, expires, signature, "recording", key_id)


def verify_artifact_signature(call_id, workspace_id, expires, signature, key_id=None):
    return _verify_signature(call_id, workspace_id, expires, signature, "artifacts", key_id)


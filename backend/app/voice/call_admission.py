"""Transactional tenant slots and prepaid holds for the single-server pilot.

SQLite is the shared authority here, not Redis eviction or process-local counts.
Persisted unresolved calls never expire into reusable slots merely on a timeout.
This does not enable routing media across independent voice workers.
"""
import math
import json
import time
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
import tenant_platform


def paise(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError('Invalid amount')
    return int((amount * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


def reserve(get_db, campaign_id, lead_id, token, direction, global_limit, campaign_limit,
            tenant_limit, max_seconds, rate_per_min):
    rate = paise(rate_per_min)
    if rate <= 0 or max_seconds <= 0:
        raise ValueError('A positive call rate and duration cap are required')
    with closing(get_db()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        owner = conn.execute('''SELECT u.id,u.role,u.is_active,u.is_verified,u.credits_balance,u.call_limit
            FROM campaigns c JOIN users u ON u.id=c.user_id WHERE c.id=?''', (campaign_id,)).fetchone()
        lead = conn.execute('SELECT id FROM leads WHERE id=? AND campaign_id=?', (lead_id, campaign_id)).fetchone()
        if not owner or not lead or not owner['is_active'] or not owner['is_verified']:
            return 'workspace_unavailable'
        policy=tenant_platform.plan(conn,owner['id'],rate_per_min)
        error=tenant_platform.policy_error(policy)
        if error and owner['role']!='admin':return error
        rate=policy['rate_paise']
        configured=conn.execute('SELECT 1 FROM workspace_plans WHERE user_id=?',(owner['id'],)).fetchone()
        cap=max(1,min(int(max_seconds),int(policy['max_call_seconds']))) if configured else int(max_seconds)
        if policy.get('expires_at') and owner['role']!='admin':
            cap=min(cap,max(0,int(policy['expires_at']-time.time())))
        allowed=json.loads(policy['allowed_phones'])
        if allowed and direction=='outbound':
            phone=conn.execute('SELECT phone FROM leads WHERE id=?',(lead_id,)).fetchone()[0]
            digits=lambda value: ''.join(c for c in str(value) if c.isdigit())[-10:]
            if digits(phone) not in {digits(value) for value in allowed}:return 'destination_not_approved'
        active = conn.execute('SELECT campaign_id,lead_id,user_id FROM call_admissions WHERE ended_at IS NULL').fetchall()
        if any(r['campaign_id'] == campaign_id and str(r['lead_id']) == str(lead_id) for r in active):
            return 'duplicate'
        if len(active) >= global_limit:
            return 'global_capacity'
        if sum(r['campaign_id'] == campaign_id for r in active) >= campaign_limit:
            return 'campaign_capacity'
        limit = min(tenant_limit, max(1, int(owner['call_limit'])))
        if sum(r['user_id'] == owner['id'] for r in active) >= limit:
            return 'tenant_capacity'
        minutes_mode=policy['balance_seconds'] is not None and owner['role']!='admin'
        held_seconds=0
        if minutes_mode:
            held=conn.execute('SELECT COALESCE(SUM(held_seconds),0) FROM call_admissions WHERE user_id=?',(owner['id'],)).fetchone()[0]
            available=policy['balance_seconds']-held
            pulse=policy['pulse_seconds']
            cap=min(cap,(available//pulse)*pulse)
            if cap<1:return 'allowance_exhausted'
            held_seconds=math.ceil(cap/pulse)*pulse
        if cap<1:return 'trial_expired'
        hold = 0 if owner['role'] == 'admin' or minutes_mode else math.ceil(cap / 60) * rate
        outstanding = conn.execute('SELECT COALESCE(SUM(held_paise),0) FROM call_admissions WHERE user_id=?', (owner['id'],)).fetchone()[0]
        # Debt remains visible, and always blocks more prepaid calling.
        balance = int((Decimal(str(owner['credits_balance'] or 0)) * 100).quantize(Decimal('1')))
        if owner['role'] != 'admin' and balance - outstanding < hold:
            return 'insufficient_credits'
        conn.execute('''INSERT INTO call_admissions(token,campaign_id,lead_id,user_id,direction,
            held_paise,rate_paise,started_at,held_seconds,duration_cap_seconds,billing_mode,pulse_seconds,policy_expires_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (token, campaign_id, str(lead_id), owner['id'], direction, hold, rate, time.time(),held_seconds,cap,
             'minutes' if minutes_mode else 'wallet',policy['pulse_seconds'],policy.get('expires_at')))
        return None


def update(get_db, token, *, call_sid=None, answered=False):
    with closing(get_db()) as conn, conn:
        conn.execute('''UPDATE call_admissions SET call_sid=COALESCE(?,call_sid),
            state=CASE WHEN ? THEN 'answered' ELSE state END
            WHERE token=? AND ended_at IS NULL AND (call_sid IS NULL OR call_sid=?)''',
            (call_sid, int(answered), token, call_sid))


def release(get_db, token, answered, reason):
    with closing(get_db()) as conn, conn:
        conn.execute('''UPDATE call_admissions SET ended_at=?,state=?,
            held_paise=CASE WHEN ? THEN held_paise ELSE 0 END,
            held_seconds=CASE WHEN ? THEN held_seconds ELSE 0 END WHERE token=? AND ended_at IS NULL''',
            (time.time(), reason, int(answered),int(answered), token))


def outstanding(get_db):
    with closing(get_db()) as conn:
        return [dict(r) for r in conn.execute('SELECT * FROM call_admissions WHERE ended_at IS NULL')]


def finish_terminal(get_db, campaign_id, lead_id, call_sid, *, token=None, answered=False):
    """Recover a terminal carrier callback after RAM state was lost.

    The hook must already be authenticated. A known SID, or the original opaque
    admission token when the SID was not saved, must match the exact call.
    """
    if not call_sid or not campaign_id or lead_id is None:
        return None
    with closing(get_db()) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('''SELECT * FROM call_admissions WHERE campaign_id=? AND lead_id=?
            AND (call_sid=? OR (call_sid IS NULL AND token=?)) ORDER BY started_at DESC LIMIT 1''',
            (str(campaign_id), str(lead_id), call_sid, token)).fetchone()
        if not row or (token and token != row['token']):
            return None
        if row['ended_at'] is not None:
            return dict(row)
        keep_hold = answered or row['state'] == 'answered'
        conn.execute('''UPDATE call_admissions SET call_sid=COALESCE(call_sid,?),
            ended_at=COALESCE(ended_at,?),state='hangup',
            held_paise=CASE WHEN ? THEN held_paise ELSE 0 END,
            held_seconds=CASE WHEN ? THEN held_seconds ELSE 0 END WHERE token=?''',
            (call_sid, time.time(), int(keep_hold),int(keep_hold), row['token']))
        return dict(row)


def recover_inactive(get_db, token):
    """Only call after authoritative carrier inactivity; keep financial hold.

    Missing usage is reviewed separately. No timeout alone proves inactivity.
    """
    with closing(get_db()) as conn, conn:
        conn.execute('''UPDATE call_admissions SET ended_at=?,state='recovery_billing_review'
            WHERE token=? AND ended_at IS NULL AND call_sid IS NOT NULL''', (time.time(), token))


def wallet_status(get_db, user_id):
    with closing(get_db()) as conn:
        user = conn.execute('SELECT credits_balance FROM users WHERE id=?', (user_id,)).fetchone()
        hold = conn.execute('SELECT COALESCE(SUM(held_paise),0) FROM call_admissions WHERE user_id=?', (user_id,)).fetchone()[0]
        balance = float(user[0] or 0) if user else 0
        return {'balance': balance, 'reserved': hold / 100, 'available': round(balance - hold / 100, 2)}

"""API perimeter and browser session safeguards, independent of AI providers."""
import secrets
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from fastapi import HTTPException
from fastapi.responses import JSONResponse

SESSION_COOKIE = 'bsg_ai_session'


def carrier_hook_url(url, settings):
    secret = getattr(settings, 'VOBIZ_WEBHOOK_SECRET', '')
    if len(secret) < 32:
        raise ValueError('Configure a private VOBIZ_WEBHOOK_SECRET before calling.')
    parts = urlsplit(url)
    query = [(key, value) for key, value in parse_qsl(parts.query) if key != 'hook_key']
    query.append(('hook_key', secret))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def verify_carrier_hook(request, settings):
    secret = getattr(settings, 'VOBIZ_WEBHOOK_SECRET', '')
    supplied = request.query_params.get('hook_key', '')
    if len(secret) < 32:
        raise HTTPException(503, 'Telephony webhook authentication is not configured.')
    if not secrets.compare_digest(secret, supplied):
        raise HTTPException(403, 'Invalid telephony callback.')


def set_session_cookie(response, token, settings):
    response.set_cookie(SESSION_COOKIE, token, max_age=7 * 86400, httponly=True,
                        secure=settings.PUBLIC_BASE_URL.startswith('https://'),
                        samesite='lax', path='/')


def install_api_security(app, settings, get_user_from_token, allow_auth_attempt):
    public = {'/api/health', '/api/auth/config', '/api/auth/signup', '/api/auth/login',
              '/api/auth/verify-otp', '/api/auth/resend-otp', '/api/auth/logout'}
    public.update({'/api/auth/verify-admin-login', '/api/auth/request-password-reset', '/api/auth/reset-password'})
    public.update({'/api/auth/google/nonce', '/api/auth/google'})
    public.add('/api/intake/agency')
    # The handler validates a separate shared bearer token before returning
    # the minimal Prod DID availability list to the QA replica.
    public.add('/api/internal/number-pool/available')
    admin_paths = {'/api/logs', '/api/settings', '/api/health/ai-stack/reset',
                   '/api/numbers/buy', '/api/billing/add-credits'}
    # These handlers operate only on the authenticated workspace's own
    # WhatsApp session/outbox. Keep every other /api/whatsapp route admin-only
    # by default so a future admin endpoint is not accidentally exposed.
    workspace_whatsapp_paths = {
        '/api/whatsapp/test-send',
        '/api/whatsapp/outbox',
        '/api/whatsapp/status',
        '/api/whatsapp/qr',
        '/api/whatsapp/disconnect',
    }
    trusted = {settings.PUBLIC_BASE_URL.rstrip('/')}
    trusted.update(x.strip().rstrip('/') for x in getattr(settings, 'TRUSTED_ORIGINS', '').split(',') if x.strip())

    @app.middleware('http')
    async def protect_api(request, call_next):
        path = request.url.path
        carrier = path in {'/api/vobiz/answer', '/api/vobiz/hangup', '/api/vobiz/recording',
                           '/api/vobiz/stream-status', '/api/voicelink/webhook'}
        crm = path.startswith('/api/crm/webhook/')
        if path.startswith('/api/') and not carrier and not crm and request.method != 'OPTIONS':
            auth = request.headers.get('authorization', '')
            token = auth[7:].strip() if auth.startswith('Bearer ') else request.headers.get('x-auth-token', '')
            cookie = request.cookies.get(SESSION_COOKIE, '')
            user = get_user_from_token(token or cookie)
            if path not in public and not user:
                return JSONResponse({'success': False, 'error': 'Please sign in to continue.'}, status_code=401)
            if (user and user.get('role') == 'admin' and getattr(settings, 'ADMIN_LOGIN_OTP_REQUIRED', False)
                    and not user.get('admin_verified') and not path.startswith('/api/auth/')):
                return JSONResponse({'success': False, 'error': 'Sign in again and verify your administrator email code.',
                                     'admin_verification_required': True}, status_code=403)
            admin_only = (path in admin_paths or (path.startswith('/api/test-') and path != '/api/test-voice')
                          or (path.startswith('/api/whatsapp/') and path not in workspace_whatsapp_paths)
                          or path == '/api/cartesia-voices')
            if admin_only and (not user or user.get('role') != 'admin'):
                return JSONResponse({'success': False, 'error': 'Administrator access required.'}, status_code=403)
            if user and path in {'/api/test-voice', '/api/health/ai-stack'}:
                if not allow_auth_attempt('api-preview', user['id'], limit=30, window_seconds=60):
                    return JSONResponse({'success': False, 'error': 'Too many preview requests. Please wait.'}, status_code=429)
            if user and path == '/api/agent/upload-knowledge-doc':
                if not allow_auth_attempt('document-upload', user['id'], limit=5, window_seconds=60):
                    return JSONResponse({'success': False, 'error': 'Too many uploads. Please wait.'}, status_code=429)
            if user and user.get('password_change_required') and not path.startswith('/api/auth/'):
                if request.method not in {'GET', 'HEAD', 'OPTIONS'} or path.startswith('/api/test-'):
                    return JSONResponse({'success': False, 'error': 'Change your default password in Settings before starting calls or modifying your workspace.'}, status_code=403)
            if request.method not in {'GET', 'HEAD', 'OPTIONS'}:
                origin = request.headers.get('origin')
                if (origin and origin.rstrip('/') not in trusted) or (cookie and not token and not origin):
                    return JSONResponse({'success': False, 'error': 'Request origin is not allowed.'}, status_code=403)
                if user and not allow_auth_attempt('api-write', user['id'], limit=90, window_seconds=60):
                    return JSONResponse({'success': False, 'error': 'Too many requests. Please wait.'}, status_code=429)
            if user and path in {'/api/test-voice','/api/simulator/greeting','/api/simulator/turn','/api/copilot/generate-campaign','/api/voices/clone'}:
                from tenant_platform import preview_admit
                factory=get_user_from_token.__globals__.get('get_db')
                error=preview_admit(factory,user['id'],user.get('role')=='admin') if factory else 'preview_unavailable'
                if error:
                    return JSONResponse({'success':False,'error':'AI preview unavailable: '+error.replace('_',' ')+'. Ask your administrator to enable a limited trial.'},status_code=403)
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Permissions-Policy'] = 'camera=(), geolocation=(), microphone=(self)'
        if path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        else:
            response.headers['Content-Security-Policy'] = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
        return response

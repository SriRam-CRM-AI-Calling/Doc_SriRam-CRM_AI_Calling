"""Shared Gemini request configuration and deliberately non-sensitive errors."""
import asyncio
import json

DEFAULT_MODEL = 'gemini-3.5-flash-lite'


def model_name(settings):
    return str(getattr(settings, 'GEMINI_MODEL', None) or DEFAULT_MODEL).removeprefix('models/')


def live_model_name(settings):
    name=str(getattr(settings,'GEMINI_LIVE_MODEL','') or '').strip() or 'models/gemini-3.8-live'
    engine=getattr(settings,'PROFILE_ENGINE',None) or getattr(settings,'VOICE_ENGINE','gemini_live')
    if engine=='vertex_live':
        project=str(getattr(settings,'GEMINI_VERTEX_PROJECT_ID','') or '').strip()
        location=str(getattr(settings,'GEMINI_VERTEX_LOCATION','us') or 'us').strip()
        if not project:
            raise ValueError('Vertex AI project ID is required for the Vertex Live combination.')
        model=name.removeprefix('models/')
        return f'projects/{project}/locations/{location}/publishers/google/models/{model}'
    if getattr(settings,'GEMINI_VERTEX_PROJECT_ID','') or getattr(settings,'GEMINI_VERTEX_API_KEY',''):
        return name.removeprefix('models/')
    return name


def live_client(settings):
    """Use the saved Vertex key when present, otherwise retain ADC/WIF mode."""
    from google import genai
    project=str(getattr(settings,'GEMINI_VERTEX_PROJECT_ID','')).strip()
    vertex_key=str(getattr(settings,'GEMINI_VERTEX_API_KEY','') or '').strip()
    engine=getattr(settings,'PROFILE_ENGINE',None) or getattr(settings,'VOICE_ENGINE','gemini_live')
    if engine=='vertex_live':
        if not project:
            raise ValueError('Vertex AI project ID is required for the Vertex Live combination.')
        location=str(getattr(settings,'GEMINI_VERTEX_LOCATION','us')).strip() or 'us'
        if live_model_name(settings).endswith('/gemini-3.8-live') and location not in ('us','eu','us-central1'):
            raise ValueError('Gemini 3.8 Live is not available in the configured Vertex location.')
        if vertex_key:
            # Vertex authorization keys are ignored by the Gen AI SDK whenever
            # project is supplied. The key already identifies the bound SA and
            # the model resource carries its project/location explicitly.
            return genai.Client(vertexai=True,location=location,api_key=vertex_key)
        return genai.Client(vertexai=True,project=project,location=location)
    if vertex_key and not project and engine!='vertex_live':
        raise ValueError('Vertex AI project ID is required for Gemini Live.')
    if project:
        location=str(getattr(settings,'GEMINI_VERTEX_LOCATION','us')).strip() or 'us'
        if live_model_name(settings)=='gemini-3.8-live' and location not in ('us','eu','us-central1'):
            raise ValueError('Gemini 3.8 Live is not available in the configured Vertex location.')
        arguments=dict(vertexai=True,project=project,location=location)
        if vertex_key:arguments['api_key']=vertex_key
        return genai.Client(**arguments)
    api_key=str(getattr(settings,'GEMINI_API_KEY','') or '').strip()
    if not api_key:
        raise ValueError('Vertex project or Gemini Developer API key is not configured.')
    return genai.Client(api_key=api_key)


def generation_config(settings, max_tokens=250):
    model = model_name(settings)
    result = {'maxOutputTokens': max_tokens}
    if model.startswith('gemini-3'):
        result['thinkingConfig'] = {'thinkingLevel': 'minimal'}
    if not model.startswith(('gemini-3.6', 'gemini-3.8', 'gemini-4')):
        result['temperature'] = .25
    return result


async def error_diagnostic(response):
    """Never return provider messages, metadata, identifiers, or request bodies."""
    status = response.status
    result = {'http_status': status, 'category': 'provider_unavailable'}
    try:
        if hasattr(getattr(response, 'content', None), 'read'):
            # Ignore MIME type: upstream JSON errors can be marked SSE/text.
            raw = bytearray()
            while len(raw) <= 16384:
                chunk = await response.content.read(16385-len(raw))
                if not chunk:
                    break
                raw.extend(chunk)
            body = json.loads(raw) if len(raw) <= 16384 else {}
        else:
            body = await response.json()
        error = body.get('error', {}) if isinstance(body, dict) else {}
        message = str(error.get('message', '')).lower()
        details = error.get('details', [])
    except (asyncio.CancelledError, KeyboardInterrupt):
        raise
    except Exception:
        message, details = '', []
    if status in (401, 403):
        result['category'] = 'key_reported_leaked' if 'leaked' in message else 'access_denied'
    elif status == 402:
        result['category'] = 'billing_required'
    elif status == 429:
        result['category'] = 'rate_or_quota_limit'
    elif status == 404:
        result['category'] = 'model_unavailable'
    elif status == 400:
        result['category'] = 'request_rejected'
    allowed = {'API_KEY_INVALID', 'API_KEY_SERVICE_BLOCKED', 'API_KEY_IP_ADDRESS_BLOCKED',
               'SERVICE_DISABLED', 'CONSUMER_INVALID', 'BILLING_DISABLED', 'RATE_LIMIT_EXCEEDED',
               'QUOTA_EXCEEDED', 'API_KEY_HTTP_REFERRER_BLOCKED'}
    reasons, dimensions = set(), set()
    try:
        seconds=float(response.headers.get('Retry-After',''))
        if 0<=seconds<=3600:result['retry_after_seconds']=seconds
    except (AttributeError,ValueError,TypeError):
        pass
    for detail in details if isinstance(details, list) else []:
        if not isinstance(detail, dict):
            continue
        if detail.get('reason') in allowed:
            reasons.add(detail['reason'])
        delay = detail.get('retryDelay')
        if isinstance(delay, str) and delay.endswith('s'):
            try:
                seconds = float(delay[:-1])
                if 0 <= seconds <= 3600:
                    result['retry_after_seconds'] = seconds
            except ValueError:
                pass
        for violation in detail.get('violations', []) if isinstance(detail.get('violations'), list) else []:
            if not isinstance(violation, dict):
                continue
            quota = str(violation.get('quotaId', '')).lower()
            for fragment, dimension in [('perday', 'daily'), ('perminute', 'minute'), ('token', 'tokens'), ('request', 'requests')]:
                if fragment in quota:
                    dimensions.add(dimension)
    if reasons:
        result['reason_codes'] = sorted(reasons)
    if dimensions:
        result['quota_dimensions'] = sorted(dimensions)
    return result


def retryable(status, diagnostic):
    if status in (408, 500, 502, 503, 504):
        return True
    return (status == 429 and 'daily' not in diagnostic.get('quota_dimensions', [])
            and diagnostic.get('retry_after_seconds', 999) <= 2)

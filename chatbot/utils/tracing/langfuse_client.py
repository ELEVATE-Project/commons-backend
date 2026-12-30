import os
import logging
import contextvars
from contextlib import contextmanager

from langfuse import get_client

logger = logging.getLogger('django')

_client = None

# Set by whichever stage_trace is currently active, so leaf_span/llm_generation calls
# nested inside it inherit its on/off decision instead of deciding for themselves.
# None means "no active parent" (e.g. a trace that's an orphan root, or a different
# process/Celery worker that never entered a stage_trace in the first place).
_trace_decision = contextvars.ContextVar('trace_decision', default=None)


def tracing_enabled():
    return bool(os.getenv('LANGFUSE_PUBLIC_KEY')) and bool(os.getenv('LANGFUSE_SECRET_KEY'))


def get_langfuse_client():
    global _client
    if _client is None:
        _client = get_client()
    return _client


def _trace_name_list():
    raw = os.getenv('LANGFUSE_TRACE_NAMES', '')
    return {n.strip() for n in raw.split(',') if n.strip()}


def _decide_for_name(name):
    """Whether `name` should trace, per LANGFUSE_TRACE_MODE / LANGFUSE_TRACE_NAMES."""
    mode = os.getenv('LANGFUSE_TRACE_MODE', 'all').strip().lower()
    if mode in ('none', 'off'):
        return False
    if mode == 'include':
        return name in _trace_name_list()
    if mode == 'exclude':
        return name not in _trace_name_list()
    return True  # 'all' (default), or an unrecognized value: fail open to tracing everything


def _should_trace(name):
    """Parent-only control: a span/generation with an active parent just inherits that
    parent's decision (its own name is never consulted). Only when there's no active
    parent (an orphan root) does it decide for itself, by its own name."""
    parent_decision = _trace_decision.get()
    return parent_decision if parent_decision is not None else _decide_for_name(name)


@contextmanager
def stage_trace(stage_name, *, session_id=None, user_id=None, metadata=None, input=None):
    """Root span for one pipeline stage, e.g. 'google_drive_import'."""
    if not tracing_enabled():
        yield None
        return

    enabled = _decide_for_name(stage_name)
    token = _trace_decision.set(enabled)
    try:
        if not enabled:
            yield None
            return

        client = get_langfuse_client()
        with client.start_as_current_span(name=stage_name, input=input) as span:
            client.update_current_trace(
                name=stage_name,
                session_id=session_id,
                user_id=user_id,
                metadata=metadata,
            )
            try:
                yield span
            finally:
                # A flush failure here must not look like the stage itself failed -
                # it runs after the caller's work already completed successfully.
                try:
                    client.flush()
                except Exception:
                    logger.exception(f"Langfuse flush failed for stage '{stage_name}'")
    finally:
        _trace_decision.reset(token)


@contextmanager
def leaf_span(name, *, input=None, metadata=None):
    """Child span for one unit of work inside the current stage trace."""
    if not tracing_enabled() or not _should_trace(name):
        yield None
        return

    client = get_langfuse_client()
    with client.start_as_current_span(name=name, input=input, metadata=metadata) as span:
        yield span


@contextmanager
def llm_generation(name, *, model=None, input=None, metadata=None):
    """Generation span for one LLM call inside the current stage trace.

    Caller updates the returned generation with `.update(output=..., usage_details=...,
    cost_details=..., metadata=...)` and may add `.score(name=..., value=..., data_type=...)`.
    """
    if not tracing_enabled() or not _should_trace(name):
        yield None
        return

    client = get_langfuse_client()
    with client.start_as_current_generation(name=name, model=model, input=input, metadata=metadata) as generation:
        yield generation


def update_trace_output(output=None, **kwargs):
    """Record the stage's final outcome on the currently open trace, if any."""
    if not tracing_enabled():
        return
    get_langfuse_client().update_current_trace(output=output, **kwargs)


def accumulate_usage_callback(usage_info):
    """Build a usage_callback for handle_bedrock_model that adds each call's tokens/cost
    onto `usage_info` instead of overwriting it. handle_bedrock_model retries internally
    on a None result, invoking the callback once per attempt; a plain `usage_info.update`
    would discard every attempt but the last, undercounting real spend across retries."""
    def _callback(payload):
        for key in ('input_tokens', 'output_tokens', 'total_tokens', 'input_cost', 'output_cost', 'total_cost'):
            value = payload.get(key)
            if value is not None:
                usage_info[key] = usage_info.get(key, 0) + value
        if payload.get('model_id') is not None:
            usage_info['model_id'] = payload['model_id']
    return _callback


def usage_and_cost_details(usage_info):
    """Build Langfuse usage_details/cost_details dicts from a handle_bedrock_model usage_callback payload."""
    usage_info = usage_info or {}
    usage_details = {
        key: usage_info[field] for key, field in (
            ('input', 'input_tokens'), ('output', 'output_tokens'), ('total', 'total_tokens'),
        ) if usage_info.get(field) is not None
    }
    cost_details = {
        key: usage_info[field] for key, field in (
            ('input', 'input_cost'), ('output', 'output_cost'), ('total', 'total_cost'),
        ) if usage_info.get(field) is not None
    }
    return usage_details or None, cost_details or None

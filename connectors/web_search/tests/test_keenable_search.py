import importlib

search_tools = importlib.import_module("connectors.web_search.server")
from connectors.web_search.server import (
    _keenable_error,
    _keenable_key,
    _keenable_web_search,
    _web_search_provider,
    run_web_search,
)

"""Tests for the opt-in Keenable path of search_web.

Keenable is only used when WEB_SEARCH_PROVIDER=keenable picks it, so the
automatic Serper/SearXNG choice must not move. HTTP is mocked the same way as
test_serper_search.py, so no network or key is needed.
"""
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest


def _run(coro):
    return asyncio.run(coro)

def _results(n: int) -> dict:
    return {'results': [{'url': f'https://example{i}.com/a', 'title': f'Title {i}', 'snippet': f'Snippet {i}', 'published_at': '2026-07-01'} for i in range(n)]}

def _client(body: dict, captured: list | None=None, headers_seen: list | None=None, status_error: Exception | None=None):
    """Fake httpx.AsyncClient answering every POST with ``body``."""

    async def post(url, json=None, headers=None):
        if captured is not None:
            captured.append({'url': url, **(json or {})})
        if headers_seen is not None:
            headers_seen.append(headers or {})
        resp = MagicMock()
        resp.status_code = 200
        resp.json = MagicMock(return_value=body)
        resp.raise_for_status = MagicMock(side_effect=status_error)
        return resp
    client = MagicMock()
    client.post = AsyncMock(side_effect=post)
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    return client

def test_keenable_key_alone_does_not_change_the_provider(monkeypatch):
    """Opt-in only: a Keenable key never switches a deployment by itself."""
    monkeypatch.delenv('WEB_SEARCH_PROVIDER', raising=False)
    monkeypatch.setenv('KEENABLE_API_KEY', 'kk')
    monkeypatch.setenv('SERPER_API_KEY', 'k')
    assert _web_search_provider() == 'serper'
    monkeypatch.setenv('SERPER_API_KEY', '')
    monkeypatch.setattr(search_tools, 'SERPER_API_KEY', '')
    assert _web_search_provider() == 'searxng'

def test_explicit_provider_selects_keenable(monkeypatch):
    monkeypatch.setenv('WEB_SEARCH_PROVIDER', 'keenable')
    monkeypatch.setenv('SERPER_API_KEY', 'k')
    assert _web_search_provider() == 'keenable'

def test_per_call_credential_beats_env(monkeypatch):
    monkeypatch.setenv('KEENABLE_API_KEY', 'env-key')
    assert _keenable_key({'keenable_api_key': 'org-key'}) == 'org-key'
    assert _keenable_key({'keenable_api_key': ''}) == 'env-key'
    assert _keenable_key(None) == 'env-key'

def test_result_shape_matches_searxng_contract():
    captured: list = []
    headers_seen: list = []
    with patch('httpx.AsyncClient', return_value=_client(_results(3), captured, headers_seen)):
        out = _run(_keenable_web_search('kk', 'q', 10, ''))
    assert out['provider'] == 'keenable'
    assert out['query'] == 'q'
    first = out['results'][0]
    for key in ('url', 'title', 'content', 'engine', 'source_domain', 'image_url'):
        assert key in first, key
    assert first['url'] == 'https://example0.com/a'
    assert first['content'] == 'Snippet 0'
    assert first['engine'] == 'keenable'
    assert captured[0]['url'] == 'https://api.keenable.ai/v1/search'
    assert captured[0]['query'] == 'q'
    assert headers_seen[0]['X-API-Key'] == 'kk'

@pytest.mark.parametrize(('num_results', 'expected'), [(0, 1), (5, 5), (50, 50), (100, 50)])
def test_max_results_is_clamped_in_one_request(num_results, expected):
    captured: list = []
    client = _client(_results(1), captured)
    with patch('httpx.AsyncClient', return_value=client):
        _run(_keenable_web_search('kk', 'q', num_results, ''))
    assert client.post.await_count == 1
    assert captured[0]['max_results'] == expected

@pytest.mark.parametrize(('time_range', 'expected'), [('day', '1d'), ('week', '7d'), ('month', '1mo'), ('year', '1y')])
def test_time_range_maps_to_published_after(time_range, expected):
    captured: list = []
    with patch('httpx.AsyncClient', return_value=_client(_results(1), captured)):
        _run(_keenable_web_search('kk', 'q', 10, time_range))
    assert captured[0]['published_after'] == expected

def test_no_time_range_means_all_time():
    captured: list = []
    with patch('httpx.AsyncClient', return_value=_client(_results(1), captured)):
        _run(_keenable_web_search('kk', 'q', 10, ''))
    assert 'published_after' not in captured[0]

@pytest.mark.parametrize(('safe_search', 'expected'), [(0, None), (1, 'moderate'), (2, 'strict')])
def test_safe_search_is_forwarded(safe_search, expected):
    captured: list = []
    with patch('httpx.AsyncClient', return_value=_client(_results(1), captured)):
        _run(_keenable_web_search('kk', 'q', 10, '', safe_search))
    assert captured[0].get('moderation') == expected

def test_empty_results_are_marked():
    with patch('httpx.AsyncClient', return_value=_client({'results': []})):
        out = _run(_keenable_web_search('kk', 'q', 10, ''))
    assert out['results'] == []
    assert out['note'] == 'no_results'

def _status_error(code: int) -> httpx.HTTPStatusError:
    request = httpx.Request('POST', 'https://api.keenable.ai/v1/search')
    return httpx.HTTPStatusError('x', request=request, response=httpx.Response(code, request=request))

@pytest.mark.parametrize(('code', 'fragment'), [(401, 'Invalid KEENABLE_API_KEY'), (402, 'balance exhausted'), (429, 'rate limit')])
def test_status_errors_read_as_configuration_problems(code, fragment):
    with patch('httpx.AsyncClient', return_value=_client({}, status_error=_status_error(code))):
        out = _run(_keenable_web_search('kk', 'q', 10, ''))
    assert fragment in out['error']

def test_connect_error_message():
    assert _keenable_error(httpx.ConnectError('boom')) == 'Cannot reach Keenable API.'

def test_dispatch_uses_keenable_only_when_selected(monkeypatch):
    monkeypatch.setenv('WEB_SEARCH_PROVIDER', 'keenable')
    captured: list = []
    with patch('httpx.AsyncClient', return_value=_client(_results(2), captured)):
        out = _run(run_web_search({'keenable_api_key': 'org-key', 'serper_api_key': 'k'}, 'q', 10, 'en', None, '', 1, None, None))
    assert out['provider'] == 'keenable'
    assert captured[0]['url'] == 'https://api.keenable.ai/v1/search'

def test_dispatch_without_a_keenable_key_is_an_error(monkeypatch):
    monkeypatch.setenv('WEB_SEARCH_PROVIDER', 'keenable')
    monkeypatch.setenv('KEENABLE_API_KEY', '')
    monkeypatch.setattr(search_tools, 'KEENABLE_API_KEY', '')
    out = _run(run_web_search({}, 'q', 10, 'en', None, '', 1, None, None))
    assert 'KEENABLE_API_KEY' in out['error']

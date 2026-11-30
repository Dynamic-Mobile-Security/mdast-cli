import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
import responses

from tests.conftest import REST_URL, application_json, run_main
from tests.test_smoke_flows import ms_argv, register_ms_happy_path


@pytest.mark.parametrize('mode', ['monolith', 'microservices'])
@pytest.mark.parametrize('source', ['file', 'scan', None])
@pytest.mark.parametrize('ack', [True, False])
def test_baseline_applies_to_the_candidate_only(
        monkeypatch, mocked_responses, tmp_apk, apk_md5, tmp_path, mode, source, ack):
    monkeypatch.setenv('MDAST_CLI_MODE', mode)
    baseline = tmp_path / 'approved.apk'
    baseline.write_bytes(b'approved payload')
    digest = hashlib.md5(baseline.read_bytes()).hexdigest()
    argv = ms_argv(tmp_apk) + ['--nowait']
    reference = None
    if source == 'scan':
        reference = 'scan:42'
        argv += ['--baseline', reference]
    if source == 'file':
        reference = 'md5:' + digest
        argv += ['--baseline', 'file:' + str(baseline)]
    rsps = mocked_responses
    if mode == 'microservices':
        register_ms_happy_path(rsps, apk_md5)
        applications_url = REST_URL + '/applications/'
        upload_url = REST_URL + '/applications/upload_info/'
        create_url = REST_URL + '/scans/start/'
        start_url = REST_URL + '/scans/77/start/'
    else:
        rsps.add(responses.GET, REST_URL + '/architectures/', json=[{'id': 1, 'name': 'Android 11', 'type': 1}])
        rsps.add(responses.GET, REST_URL + '/organizations/1/engines/', json=[{'architecture': 1, 'state': 3}])
        rsps.add(responses.GET, REST_URL + '/testcases/5/', json={'architecture': {'id': 1}})
        applications_url = REST_URL + '/organizations/1/applications/'
        upload_url = applications_url
        create_url = REST_URL + '/organizations/1/dasts/'
        start_url = REST_URL + '/dasts/77/start/'
    def lookup(request):
        query = parse_qs(urlparse(request.url).query)
        matches = [application_json(apk_md5, 10)] if query['md5'] == [apk_md5] else []
        return 200, {}, json.dumps(matches)

    if mode == 'microservices':
        rsps.remove(responses.GET, applications_url)
        rsps.remove(responses.POST, create_url)
        rsps.remove(responses.POST, upload_url)
    rsps.add_callback(responses.GET, applications_url, callback=lookup)
    rsps.add(responses.POST, upload_url, status=201, json=application_json(digest, 11))

    def create(request):
        data = json.loads(request.body)
        assert data.get('comparison_baseline') == reference
        assert ('comparison_baseline' in data) == bool(source)
        if mode == 'microservices':
            assert (data['md5'], data['testcase_id']) == (apk_md5, 5)
        else:
            assert (data['application_id'], data['test_case_id']) == (10, 5)
        result = {'id': 77}
        if source and ack:
            result['comparison_baseline'] = reference
        return 201, {}, json.dumps(result)

    rsps.add_callback(responses.POST, create_url, callback=create)
    if mode == 'monolith':
        rsps.add(responses.POST, start_url, json={})
    expected_start = ack or source is None
    assert run_main(monkeypatch, argv) == (0 if expected_start else 5)
    posts = [call.request.url for call in rsps.calls if call.request.method == 'POST']
    assert posts.count(create_url) == 1
    assert posts.count(upload_url) == int(source == 'file')
    assert posts.count(start_url) == int(expected_start)

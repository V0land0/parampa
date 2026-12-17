import io
import json
import unittest
from email.message import Message
from unittest.mock import Mock, patch

import ai_lab as lab


class LabTests(unittest.TestCase):
    def setUp(self):
        self.env = {'YANDEX_CLOUD_FOLDER': 'folder', 'YANDEX_API_KEY': 'fake-key'}
        self.data = dict(model='qwen3.6-35b-a3b', temperature=.1, limit=800,
                         prompt='test', photos=[lab.PREFIX + '/9j/2Q=='] * 2)
        self.h = Mock(env=self.env, headers=Message())
        self.h.headers['Content-Type'] = 'application/json'
        self.h.headers['X-Lab-CSRF'] = 'ok'

    def test_guard(self):
        for user, admin, token in [(None, False, ''), ({'guest': True}, True, 'ok'),
                                   ({'id': 1}, False, 'ok'), ({'id': 1}, True, 'bad')]:
            lab.post(self.h, user, admin, token, 200)
            self.h.send.assert_called_with(b'', 403)
        self.h.rfile.read.assert_not_called()

    def test_invalid(self):
        for change in (dict(model='other'), dict(limit=99999), dict(photos=[]),
                       dict(photos=['https://example.org']), dict(temperature=-1)):
            with self.assertRaises(ValueError):
                lab.validate({**self.data, **change})

    @patch('ai_lab.urllib.request.urlopen')
    def test_run(self, call):
        msg = json.dumps(dict(found=['яблоки'], possible=['бананы']))
        response = dict(choices=[dict(message=dict(content=msg))],
                        usage=dict(prompt_tokens=2000, completion_tokens=300))
        call.return_value = io.BytesIO(json.dumps(response).encode())
        raw = json.dumps(self.data).encode()
        self.h.rfile = io.BytesIO(raw)
        lab.post(self.h, {'id': 1}, True, 'ok', len(raw))
        req = call.call_args.args[0]
        payload = json.loads(req.data)
        self.assertEqual(payload['reasoning_effort'], 'none')
        self.assertEqual(req.get_header('Authorization'), 'Api-Key fake-key')
        self.assertEqual([p['image_url']['url'] for p in
                          payload['messages'][0]['content'][1:]], self.data['photos'])
        row = json.loads(self.h.send_bytes.call_args.args[0])
        self.assertEqual(row['found'], ['яблоки'])
        self.assertEqual(row['cost'], .49)
        self.assertNotIn('fake-key', lab.body(self.env, 'csrf', {}))

    @patch('ai_lab.urllib.request.urlopen')
    def test_empty_result(self, call):
        call.return_value = io.BytesIO(b'{"choices":[]}')
        self.assertIn('error', lab.run(self.env, self.data))

    @patch('ai_lab.urllib.request.urlopen')
    def test_limit(self, call):
        for model in lab.MODELS:
            response = dict(choices=[dict(finish_reason='length')],
                            usage=dict(completion_tokens=800, completion_tokens_details=dict(reasoning_tokens=790)))
            call.return_value = io.BytesIO(json.dumps(response).encode())
            row = lab.run(self.env, dict(self.data, model=model, disable_thinking=model!='qwen3.6-35b-a3b'))
            self.assertNotIn('reasoning_effort', json.loads(call.call_args.args[0].data))
            self.assertEqual(row['reasoning'], 790)
            self.assertIn('error', row)
            self.assertNotIn('found', row)

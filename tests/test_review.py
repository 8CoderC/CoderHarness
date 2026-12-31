import base64
from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from access import Access
from assistant_run import AssistantRun
from dialogs import Turn
from embedded_browser import EmbeddedBrowser
from review import Checks, VIEW_LIMIT
from tests.test_scene_tools import call, stream


def reply(text):
    return stream({'content': text}, 'stop')


def use(name, **args):
    return stream(call(name, json.dumps(args)), 'tool_calls')


def capture(**fields):
    return dict(image='data:image/png;base64,AAAA', width=1280, height=800, **fields)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.bridge = Mock()
        self.bridge.base.return_value = '/preview-assets/test/index.html'
        self.events = []

    def run_script(self, script, effort='high', folder=True, prompt='Создай страницу', access=None):
        run = AssistantRun(1, [dict(role='user', content=prompt)], 8192, Turn({}, 1, False, [], effort, None),
                           self.root if folder else None, True, 110592, self.events.append,
                           prompt=prompt, access=access or Access('full', None), preview=self.bridge)
        self.media = []
        responses = iter(script)
        def send(port, path, payload):
            last = payload['messages'][-1]['content']
            self.media.append([p['type'] for p in last] if isinstance(last, list) else [])
            response = next(responses)
            if isinstance(response, Exception):
                raise response
            return response
        with patch('chat_generation.response', side_effect=send) as connect:
            answer, metrics = run.run(lambda *args: None)
        self.assertEqual(len(script), connect.call_count)
        self.payloads = [c.args[2] for c in connect.call_args_list]
        return answer, metrics

    def test_x3_keeps_maximum_and_improves_previous_answer(self):
        answer, m = self.run_script([reply(x) for x in ['base','one','two','three']], 'improve3')
        self.assertEqual(answer, 'three')
        self.assertEqual([a['review'] for a in m['actions']], [1,2,3])
        self.assertEqual(m['review_pass'], 3)
        self.assertTrue(all(p['reasoning_effort'] == 'xhigh' for p in self.payloads))
        self.assertEqual([m['content'] for m in self.payloads[-1]['messages'] if m['role']=='assistant'],
                         ['base','one','two'])

    def test_failed_animation_after_write_reopens_latest_version(self):
        self.bridge.ask.side_effect = [capture(warnings=['Uncaught ReferenceError: impact']), capture()]
        opening = lambda: use('browser', action='open', path='index.html')
        answer, m = self.run_script([use('write_file',path='index.html',content='bad'), reply('premature'),
                                     opening(), reply('premature'), use('edit_file',path='index.html',old='bad',new='ok'),
                                     reply('premature'), opening(), reply('tested')])
        self.assertEqual((answer,self.bridge.ask.call_count), ('tested',2))
        self.assertEqual(self.bridge.ask.call_args.args[1]['html'], 'ok')
        self.assertNotIn('unverified', m)

    def test_decoder_rejection_keeps_png_and_never_replays_write(self):
        clip = base64.b64encode(b'\x1aE\xdf\xa3\x1fC\xb6u' + b'x'*500).decode()
        self.bridge.ask.return_value = capture(clip='data:video/webm;base64,' + clip)
        _, m = self.run_script([use('write_file', path='index.html',content='ok'),
            use('browser', action='open', path='index.html'), RuntimeError('FFmpeg cannot open the video: End of file'),
            reply('PNG'),use('browser', action='motion'),reply('verified')])
        self.assertEqual([a['name'] for a in m['actions']], ['write_file','browser','stage','stage','browser'])
        self.assertEqual([c.args[1]['action'] for c in self.bridge.ask.call_args_list], ['open','motion'])
        self.assertEqual(self.media[2], ['image_url','video_url','text'])
        self.assertEqual(self.media[3], ['image_url','text'])
        self.assertIn('Повторяю запрос со снимком', m['requests'][2]['recovery'])

    def test_header_only_webm_never_sent(self):
        clip = base64.b64encode(b'\x1aE\xdf\xa3' + bytes(106)).decode()
        self.bridge.ask.return_value = capture(clip='data:video/webm;base64,'+clip)
        browser = EmbeddedBrowser(None, self.events.append, self.bridge)
        result, image = browser.action('open', html='<canvas>')
        self.assertTrue(image)
        self.assertIn('повреждена', result)
        self.assertIsNone(browser.clip)

    def test_animation_needs_later_video_not_just_still(self):
        clip = 'data:video/webm;base64,' + base64.b64encode(b'\x1aE\xdf\xa3\x1fC\xb6u' + b'x'*500).decode()
        self.bridge.ask.side_effect = [capture(clip=clip), capture(), capture(clip=clip)]
        answer, m = self.run_script([use('write_file', path='a.html', content='<canvas>requestAnimationFrame'),
            use('browser', action='open', path='a.html'), use('browser', action='screenshot'), reply('premature'),
            use('browser', action='motion'), reply('tested')])
        self.assertEqual(answer, 'tested')
        self.assertIn('motion', m['actions'][3]['label'])
        self.assertNotIn('unverified', m)

    def test_incomplete_stream_and_unfinished_plan(self):
        answer, m = self.run_script([use('start_plan',steps=['a','b']), nullcontext([]),
            use('complete_step',number=1,result='a'),reply('premature'),use('complete_step',number=2,result='b'),
            reply('ok')])
        self.assertEqual(answer,'ok')
        self.assertTrue(all('result' in s for s in m['plan']))
        self.assertIn('recovery',m['requests'][1])

    def test_cap_and_denial(self):
        write = lambda: use('write_file',path='index.html',content='ok')
        _, m = self.run_script([write()] + [reply('done') for _ in range(4)])
        self.assertIn('index.html', m['unverified'])
        _, m = self.run_script([write(),reply('denied')], 'improve3', access=Access('ask',lambda _:False))
        self.assertEqual(m['review_pass'],0)
        self.assertEqual((self.root/'index.html').read_text(),'ok')

    def test_no_auto_open_when_excluded(self):
        _, m = self.run_script([use('write_file',path='index.html',content='ok'),reply('saved')],
                               prompt='Создай страницу, не запускай её.')
        self.assertNotIn('unverified',m)

    def test_inline_draft_can_be_opened_without_copying(self):
        html = '<html><body>demo</body></html>'
        self.bridge.ask.return_value = capture()
        self.run_script([reply(html),use('browser',action='open'),reply(html)],folder=False)
        self.assertEqual(self.bridge.ask.call_args.args[1]['html'],html)

    def test_koi_restriction_disables_browser_and_auto_review(self):
        prompt = ('Создай только указанный файл в UTF-8. Без сети, внешних ресурсов, терминала и запуска кода. '
                  'Проверь файл чтением и коротко сообщи о готовности.')
        _, m = self.run_script([use('write_file', path='index.html', content='<canvas>requestAnimationFrame'),
                                use('read_file', path='index.html'), reply('saved')], prompt=prompt)
        self.assertNotIn('unverified', m)
        for payload in self.payloads:
            self.assertNotIn('browser', [t['function']['name'] for t in payload['tools']])
        self.bridge.ask.assert_not_called()
        self.assertTrue(Checks('Без сети. Открой в браузере и проверь после запуска.', True, True).enabled)

    def test_disallowed_tool_cannot_bypass_prompt(self):
        _, m = self.run_script([use('browser', action='open', html='no'), reply('не запускал')],
                               prompt='Без браузера. Только чтение.')
        self.bridge.ask.assert_not_called()
        self.assertIn('запрещён', m['actions'][0]['error'])

    def test_mixed_repeat_views_finish_without_another_review(self):
        self.bridge.ask.return_value = capture()
        script = [use('write_file', path='index.html', content='one'),
                  use('browser', action='open', path='index.html'),
                  use('browser', action='screenshot'), use('browser', action='open', path='index.html'),
                  use('read_file', path='index.html'), use('browser', action='motion'),
                  use('browser', action='screenshot'), use('browser', action='screenshot'), reply('итог')]
        answer, m = self.run_script(script, effort='improve3')
        self.assertEqual(self.bridge.ask.call_count, VIEW_LIMIT)
        self.assertEqual(answer, 'итог')
        self.assertNotIn('tools', self.payloads[-1])
        self.assertIn('Лимит повторных', m['unverified'])
        self.assertEqual(m['review_pass'], 0)

    def test_real_fix_gets_fresh_checks(self):
        self.bridge.ask.return_value = capture()
        opening = lambda: use('browser', action='open', path='index.html')
        _, m = self.run_script([use('write_file', path='index.html', content='one'),
            *[opening() for _ in range(VIEW_LIMIT)],
            use('edit_file', path='index.html', old='one', new='two'), opening(), reply('ok')])
        self.assertEqual(self.bridge.ask.call_count, VIEW_LIMIT + 1)
        self.assertNotIn('unverified', m)

    def test_noop_write_and_reload_do_not_reset_limit(self):
        self.bridge.ask.return_value = capture()
        opening = lambda: use('browser', action='open', path='index.html')
        write = lambda: use('write_file', path='index.html', content='one')
        _, m = self.run_script([write(), *[opening() for _ in range(VIEW_LIMIT)], write(), opening(), reply('ok')])
        self.assertEqual(self.bridge.ask.call_count, VIEW_LIMIT)
        self.assertIn('Лимит повторных', m['unverified'])

    def test_interactions_and_different_pages(self):
        checks = Checks('Проверь сайт в браузере', True, True)
        for path in ('a.html', 'b.html'):
            args = dict(action='open', path=path)
            self.assertTrue(checks.allow_view(args))
            checks.view_key = checks.view_target(args)
            for _ in range(8):
                self.assertTrue(checks.allow_view(dict(action='click', selector='button')))
            for _ in range(VIEW_LIMIT - 1):
                self.assertTrue(checks.allow_view(dict(action='crop', selector='canvas')))
        self.assertFalse(checks.allow_view(dict(action='open', path='./A.html')))

    def test_unchanged_inline_page_is_still_the_same_target(self):
        checks = Checks('Проверь страницу', True, True)
        for _ in range(VIEW_LIMIT):
            self.assertTrue(checks.allow_view(dict(action='open', html='<html>1</html>')))
        self.assertTrue(checks.allow_view(dict(action='open', html='<html>2</html>')))
        self.assertFalse(checks.allow_view(dict(action='open', html=' <html>1</html> ')))

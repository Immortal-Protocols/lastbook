"""Chat in a real browser: the answer as it is written, stopped, cut off, or replaced by matching pages.

The test library has no model. Where a test needs one, the server's assistant is swapped for a stand-in that streams the
same events assistant.chat sends (found, sources, state, tool, delta, done, error), slowly, so the page sees a real stream.

    python3 -B app/tests/chat_browser.py [--chromium /path/to/chromium]
"""
import json
import os
import socket
import struct
import time
import unittest
from unittest import mock

import ux_harness
from playwright.sync_api import expect

server = ux_harness.server
ONLINE = {'model': 'test-model', 'online': True, 'error': None, 'local': None, 'vision': False, 'index': {'state': 'off'}}
SOURCES = [
    {'key': 'S1', 'doc_id': 'manual', 'title': 'Field first aid manual', 'publisher': 'Test publisher', 'kind': 'pdf',
     'pages': 12, 'page': 3, 't': None, 'excerpt': 'Boil water for one minute to make it safe to drink.'},
    {'key': 'S2', 'doc_id': 'manual', 'title': 'Field first aid manual', 'publisher': 'Test publisher', 'kind': 'pdf',
     'pages': 12, 'page': 4, 't': None, 'excerpt': 'Let the water cool in a clean, covered pot.'},
]
QUESTION = 'How do I make water safe to drink?'


def model(lines=12, pause=0.1, end='done'):
    """A stand-in for assistant.chat. end: done, unavailable (the model is gone before it writes), internal (an error
    after some of the answer), reset (the connection drops after some of the answer)."""
    def chat(messages, about, emit, cancelled):
        emit({'type': 'found', 'count': 2})
        emit({'type': 'sources', 'sources': SOURCES})
        emit({'type': 'state', 'state': 'thinking'})
        time.sleep(pause)
        if end == 'unavailable':
            emit({'type': 'error', 'error': 'model_unavailable', 'text': 'The local model stopped responding.'})
            return
        emit({'type': 'tool', 'name': 'search_library', 'args': {'query': 'boil water'}, 'phase': 'start'})
        emit({'type': 'tool', 'name': 'search_library', 'args': {'query': 'boil water'}, 'phase': 'done', 'summary': {'count': 2}})
        emit({'type': 'state', 'state': 'writing'})
        answer = ''
        for n in range(lines):
            if cancelled():
                return
            piece = f'Step {n + 1}: bring the water to a rolling boil for one minute [S{n % 2 + 1}].\n\n'
            answer += piece
            emit({'type': 'delta', 'text': piece})
            time.sleep(pause)
        if end == 'internal':
            emit({'type': 'error', 'error': 'internal', 'text': 'The assistant stopped on an internal error (KeyError).'})
        elif end == 'reset':   # drop the connection at once, as a crash or a lost network would
            handler = next(c.cell_contents for c in emit.__closure__ if isinstance(c.cell_contents, server.Handler))
            handler.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('ii', 1, 0))
            os.close(handler.connection.detach())
        else:
            emit({'type': 'done', 'answer': answer, 'sources': SOURCES, 'consulted': [], 'invalid': [], 'tools': [],
                  'latency': {'first_token_s': 0.1, 'total_s': 1.0}})
    return chat


class Chat(ux_harness.LibraryTest):
    def online(self, **kw):
        self.enterContext(mock.patch.object(server.assistant, 'model_status', return_value=ONLINE))
        self.enterContext(mock.patch.object(server.assistant, 'chat', model(**kw)))

    def ask(self, question=QUESTION, **kw):
        page = self.open('#/ask', wait='#chatIn', **kw)
        page.fill('#chatIn', question)
        page.press('#chatIn', 'Enter')
        return page

    def bot(self, page):
        return page.locator('.msg.bot').last

    # 1. Enter while an answer is written
    def test_enter_twice_does_not_stop_the_answer(self):
        self.online()
        page = self.ask()
        page.press('#chatIn', 'Enter')
        expect(self.bot(page).locator('.ans-actions')).to_be_visible()
        expect(self.bot(page).locator('.answer')).to_contain_text('Step 12')
        expect(self.bot(page)).not_to_contain_text('Stopped.')

    def test_enter_on_a_follow_up_does_not_cut_the_answer_off(self):
        self.online()
        page = self.ask()
        expect(self.bot(page).locator('.answer')).to_contain_text('Step 1')
        page.fill('#chatIn', 'And for how long?')
        page.press('#chatIn', 'Enter')
        expect(self.bot(page).locator('.ans-actions')).to_be_visible()
        expect(self.bot(page).locator('.answer')).to_contain_text('Step 12')
        expect(self.bot(page)).not_to_contain_text('Stopped.')
        expect(page.locator('#chatIn')).to_have_value('And for how long?')   # still there to send

    def test_stop_button_still_stops(self):
        self.online(lines=60)
        page = self.ask()
        expect(self.bot(page).locator('.answer')).to_contain_text('Step 1')
        page.click('#sendBtn')
        expect(self.bot(page)).to_contain_text('(Stopped.)')
        expect(page.locator('#sendBtn')).to_have_attribute('aria-label', 'Send')

    def test_escape_still_stops(self):
        self.online(lines=60)
        page = self.ask()
        expect(self.bot(page).locator('.answer')).to_contain_text('Step 1')
        page.press('#chatIn', 'Escape')
        expect(self.bot(page)).to_contain_text('(Stopped.)')

    # 2. The model fails: the matching pages are shown when the answer ends, and kept
    def test_model_failure_shows_and_keeps_matching_pages(self):
        self.online(end='unavailable')
        page = self.open('#/ask', wait='#chatIn', service_workers='block')
        self.delay(page, '**/api/retrieve*', 1)
        self.addCleanup(page.unroute_all, behavior='ignoreErrors')
        page.fill('#chatIn', QUESTION)
        page.press('#chatIn', 'Enter')
        expect(self.bot(page).locator('.ans-error')).to_contain_text('Here are the pages that best match your question')
        expect(page.locator('#sendBtn')).to_have_attribute('aria-label', 'Send')   # the answer has ended
        self.assertGreaterEqual(self.bot(page).locator('.srccards a.srccard').count(), 1)
        saved = page.evaluate("JSON.parse(localStorage.getItem('sg.chats'))[0].messages[1]")
        self.assertGreaterEqual(len(saved.get('fallback') or []), 1)

    # 3. Coming back to a chat while its answer is written
    def test_returning_mid_answer_shows_stop(self):
        self.online(lines=30)
        page = self.ask()
        expect(self.bot(page).locator('.answer')).to_contain_text('Step 1')
        chat = page.evaluate('location.hash')
        page.evaluate("location.hash = '#/guides'")
        expect(page.locator('#chatIn')).to_have_count(0)
        page.evaluate(f'location.hash = {json.dumps(chat)}')
        expect(page.locator('#sendBtn')).to_have_attribute('aria-label', 'Stop the answer')
        expect(page.locator('#sendBtn')).to_have_class('sendbtn stop')
        expect(self.bot(page).locator('.ans-actions')).to_be_visible()
        expect(page.locator('#sendBtn')).to_have_attribute('aria-label', 'Send')

    # 4. Keep retrieved pages without presenting them as verified evidence.
    def assert_partial_keeps_related_pages(self, page):
        bot = self.bot(page)
        expect(bot.locator('.ans-actions')).to_be_visible()
        expect(bot.locator('a.cite')).to_have_count(0)
        expect(bot.get_by_text('Related pages found before the answer ended (2)')).to_be_visible()

    def test_answer_cut_off_by_an_error_keeps_related_pages(self):
        self.online(lines=4, end='internal')
        page = self.ask()
        self.assert_partial_keeps_related_pages(page)
        expect(self.bot(page).get_by_text('The assistant stopped on an internal error (KeyError).')).to_be_visible()

    def test_lost_connection_is_said_plainly(self):
        self.online(lines=4, end='reset')
        page = self.ask()
        self.assert_partial_keeps_related_pages(page)
        expect(self.bot(page).get_by_text('The connection was lost before the answer finished.', exact=False)).to_be_visible()

    def test_reopened_partial_answer_warns_on_screen_copy_and_export(self):
        warning = 'Steps or warnings may be missing.'
        for saved in (
            {'running': True},
            {'running': False, 'error': 'This answer was interrupted when the page closed.'},
        ):
            with self.subTest(saved=saved):
                messages = [
                    {'role': 'user', 'content': QUESTION},
                    {'role': 'assistant', 'content': 'An unfinished draft [S1].', 'sources': SOURCES, **saved},
                ]
                storage = {'sg.chats': [{
                    'id': 'restored', 'title': QUESTION, 'created': 1, 'updated': 1, 'messages': messages,
                }]}
                page = self.open('#/ask/restored', storage=storage, wait='#chatIn')
                if self.browser.browser_type.name == 'chromium':
                    page.context.grant_permissions(['clipboard-read', 'clipboard-write'], origin=self.origin)
                else:
                    # WebKit cannot grant clipboard-read. Record the text only after the real write succeeds.
                    page.evaluate('''() => {
                        const write = navigator.clipboard.writeText.bind(navigator.clipboard);
                        navigator.clipboard.writeText = async text => { await write(text); window.copiedText = text };
                    }''')
                bot = self.bot(page)
                expect(bot.get_by_text(warning, exact=False)).to_be_visible()
                expect(bot.locator('a.cite')).to_have_count(0)

                bot.get_by_role('button', name='Copy', exact=True).click()
                expect(page.get_by_text('Copied', exact=True)).to_be_visible()
                copied = page.evaluate('navigator.clipboard.readText()' if self.browser.browser_type.name == 'chromium'
                                       else 'window.copiedText')
                with page.expect_download() as downloaded:
                    bot.get_by_role('button', name='Export chat').click()
                exported = downloaded.value.path().read_text(encoding='utf-8')
                for value in (copied, exported):
                    self.assertIn(warning, value)
                    self.assertIn('An unfinished draft [S1].', value)

    # 5. A very long question with no model still gets matching pages
    def test_long_question_without_a_model_shows_pages(self):
        page = self.ask('water ' * 20000)
        expect(self.bot(page).locator('.srccards a.srccard').first).to_be_visible()

    def test_failed_search_without_a_model_says_so(self):
        offline = {**ONLINE, 'online': False, 'model': None}
        self.enterContext(mock.patch.object(server.assistant, 'model_status', return_value=offline))
        # Playwright cannot intercept requests owned by a service worker, notably in WebKit.
        page = self.open('#/ask', wait='#chatIn', service_workers='block')
        page.route('**/api/retrieve*', lambda route: route.abort())
        page.fill('#chatIn', QUESTION)
        page.press('#chatIn', 'Enter')
        bot = self.bot(page)
        expect(bot.locator('.ans-error')).to_contain_text('The library search did not work either.')
        expect(bot.locator('.ans-error')).not_to_contain_text('Here are the pages that best match your question')
        expect(bot.locator('.fallback-sources')).to_have_count(0)

    # 6. The Chats panel on a narrow window
    def test_chats_panel_takes_focus_and_escape_closes_it(self):
        page = self.open('#/ask', width=800, height=800, wait='#chatIn')
        expect(page.locator('#chatIn')).to_be_focused()   # the page's own first focus comes just after it opens
        page.click('#openSide')
        expect(page.locator('#chatSide')).to_have_class('chat-side open')
        self.assertTrue(page.evaluate("!!document.activeElement.closest('#chatSide')"))
        self.assertTrue(page.evaluate("document.querySelector('.chat-main').inert"))
        page.keyboard.press('Escape')
        expect(page.locator('#chatSide')).to_have_class('chat-side')
        expect(page.locator('#openSide')).to_be_focused()
        self.assertFalse(page.evaluate("document.querySelector('.chat-main').inert"))
        page.click('#openSide')
        page.click('#closeSide')
        expect(page.locator('#openSide')).to_be_focused()

    def test_new_chat_closes_drawer_on_the_blank_chat(self):
        page = self.open('#/guides', width=390, height=844, phone=True)
        page.locator('.tabbar [data-nav=ask]').tap()
        expect(page.locator('#chatIn')).to_be_visible()
        drawer = page.locator('#chatSide')
        page.get_by_role('button', name='Show chats').tap()
        expect(drawer).to_have_class('chat-side open')
        self.assertTrue(page.locator('.chat-main').evaluate('(el) => el.inert'))

        drawer.get_by_role('link', name='New chat').tap()

        expect(page).to_have_url(self.origin + '/#/ask')
        expect(drawer).to_have_class('chat-side')
        self.assertFalse(page.locator('.chat-main').evaluate('(el) => el.inert'))
        composer = page.get_by_role('textbox', name='Your question')
        expect(composer).to_be_focused()
        page.keyboard.type('This question can be typed')
        expect(composer).to_have_value('This question can be typed')

    def test_new_chat_from_drawer_navigates_away_from_saved_chat(self):
        storage = {'sg.chats': [{
            'id': 'saved', 'title': 'Saved chat fixture', 'updated': 1,
            'messages': [{'role': 'user', 'content': 'Old question'}],
        }]}
        page = self.open('#/ask/saved', width=390, height=844, phone=True, storage=storage, wait='#chatIn')
        expect(page.locator('.msg.user')).to_have_text('Old question')
        page.get_by_role('button', name='Show chats').tap()
        page.locator('#chatSide').get_by_role('link', name='New chat').tap()

        expect(page).to_have_url(self.origin + '/#/ask')
        expect(page.locator('#chatSide')).to_have_class('chat-side')
        expect(page.locator('.msg.user')).to_have_count(0)
        composer = page.get_by_role('textbox', name='Your question')
        composer.tap()
        page.keyboard.type('New conversation')
        expect(composer).to_have_value('New conversation')
        page.get_by_role('button', name='Show chats').tap()
        saved_chat = page.locator('#chatSide').get_by_role('link', name='Saved chat fixture', exact=False)
        expect(saved_chat).to_be_visible()
        saved_chat.tap()
        expect(page).to_have_url(self.origin + '/#/ask/saved')
        expect(page.locator('.msg.user')).to_have_text('Old question')
        expect(page.locator('#chatSide')).to_have_class('chat-side')
        page.get_by_role('button', name='Show chats').tap()
        page.locator('#chatSide').get_by_role('link', name='Saved chat fixture', exact=False).tap()
        expect(page.locator('#chatIn')).to_be_focused()
        self.assertFalse(page.locator('.chat-main').evaluate('(el) => el.inert'))

    def test_widening_open_chats_drawer_restores_composer(self):
        page = self.open('#/ask', width=390, height=844, wait='#chatIn')
        page.click('#openSide')
        expect(page.locator('#chatSide')).to_have_class('chat-side open')
        self.assertTrue(page.evaluate("document.querySelector('.chat-main').inert"))
        page.set_viewport_size({'width': 1100, 'height': 844})
        expect(page.locator('#chatSide')).to_have_class('chat-side')
        self.assertFalse(page.evaluate("document.querySelector('.chat-main').inert"))
        self.assertNotEqual(page.evaluate("getComputedStyle(document.querySelector('#chatSide')).position"), 'fixed')
        expect(page.locator('#chatIn')).to_be_focused()
        page.keyboard.type('Still interactive after widening')
        expect(page.locator('#chatIn')).to_have_value('Still interactive after widening')


if __name__ == '__main__':
    ux_harness.main()

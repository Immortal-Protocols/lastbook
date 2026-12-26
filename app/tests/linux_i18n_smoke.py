"""Offline localization smoke check for the installed Ubuntu package.

Run as an ordinary user in an isolated X11 and D-Bus session:
  xvfb-run -a -s '-screen 0 1280x900x24 -nolisten tcp' dbus-run-session -- \
    bash -c 'openbox & exec python3 -B app/tests/linux_i18n_smoke.py'
Requires xdotool, python3-pyatspi and the packaged lastbook command.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import linux_at
import pyatspi

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import i18n_native  # noqa: E402  the generated catalogue the app itself reads


def spanish(key):
    """The es-419 catalogue text for a key; fails if it is missing or still the English text."""
    value, english = i18n_native.lookup(key, 'es-419'), i18n_native.lookup(key, 'en')
    assert isinstance(value, str) and value and value != english, f'no Spanish text for {key}'
    return value


def key(*keys):
    subprocess.run(['xdotool', 'key', '--clearmodifiers', *keys], check=True)


def wait_for(check, message, deadline=30):
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        try:
            if value := check():
                return value
        except SystemExit:
            pass
        time.sleep(.2)
    raise AssertionError(message)


def children(proc):
    return linux_at.walk(linux_at.app(str(proc.pid), tries=1))


def text(proc):
    nodes = children(proc)
    return linux_at.text(nodes) + '\n' + '\n'.join(
        linux_at.own_text(n['acc']) for n in nodes if n['role'] == pyatspi.ROLE_STATUS_BAR)


def wait_text(proc, name):
    try:
        return wait_for(lambda: name in text(proc), name)
    except AssertionError:
        print(text(proc), flush=True)
        raise


def select(proc, title, end):
    wait_text(proc, title)
    combos = [n for n in children(proc) if n['role'] == pyatspi.ROLE_COMBO_BOX]
    assert combos, 'no language select'
    for n in combos:
        if title in linux_at.words(n):
            break
    else:
        n = combos[0]
    assert n['acc'].queryComponent().grabFocus(), 'the select could not take focus'
    wait_for(lambda: n['acc'].getState().contains(pyatspi.STATE_FOCUSED), 'language select did not take focus')
    # English is first and Latin American Spanish is second. Other shipped
    # locales follow; do not rely on a two-option chooser or the current index.
    key('Home')
    if end:
        key('Down')


def press(proc, name):
    wait_text(proc, name)
    result = linux_at.press(children(proc), name)
    assert result['ok'], result


def showing_names(proc):
    return [linux_at.words(n) for n in children(proc) if n.get('showing')]


def check_native_menu(proc, item_key):
    """Open the header bar menu by its translated tooltip and wait for a translated item to be on screen."""
    item, menu = spanish(item_key), spanish('native.menu.menu')
    wait_text(proc, menu)
    result = linux_at.press(children(proc), menu, {pyatspi.ROLE_TOGGLE_BUTTON})
    assert result and result['ok'], result
    try:
        wait_for(lambda: any(item in w for w in showing_names(proc)), f'native menu item {item!r} not shown')
    except AssertionError:
        print('\n'.join(showing_names(proc)), flush=True)
        raise
    english = i18n_native.lookup(item_key, 'en')
    assert not any(english in w for w in showing_names(proc)), f'native menu still shows {english!r}'
    key('Escape')
    wait_for(lambda: not any(item in w for w in showing_names(proc)), 'native menu did not close')
    return item


def quit_app(proc):
    key('ctrl+q')
    proc.wait(timeout=12)
    assert proc.returncode == 0, proc.returncode


def run(tmp):
    tmp = Path(tmp)
    env = {**os.environ, 'XDG_CONFIG_HOME': str(tmp / 'config'), 'XDG_DATA_HOME': str(tmp / 'userdata'),
           'XDG_CACHE_HOME': str(tmp / 'cache'), 'LC_ALL': 'C.UTF-8'}
    env.pop('LASTBOOK_DATA', None)
    path = tmp / 'config/Lastbook/ui-language.json'
    library = tmp / 'one/LastbookData'
    other = tmp / 'two/LastbookData'
    for lib in (library, other):
        (lib / 'library-data').mkdir(parents=True)
        (lib / 'library-data/catalog.json').write_text('[]', encoding='utf-8')

    def start(arguments=()):
        return subprocess.Popen(['lastbook', *arguments], env=env)

    proc = start()
    try:
        wait_text(proc, 'Set up Lastbook')
        select(proc, 'Interface language', True)
        press(proc, 'Save language')
        wait_text(proc, spanish('language.saved'))
        wait_text(proc, spanish('setup.title'))
        assert json.loads(path.read_text(encoding='utf-8')) == {'language': 'es-419'}
        print('PASS: first-run Spanish save in the installed WebView', flush=True)
        press(proc, spanish('setup.chooseExistingFolder'))
        # The GTK chooser was built before the switch, so this process still titles it in English until restart.
        wait_for(lambda: subprocess.run(['xdotool', 'search', '--onlyvisible', '--name', '^Choose a folder$'],
                                        capture_output=True).returncode == 0, 'GTK chooser did not appear')
        key('ctrl+l')
        subprocess.run(['xdotool', 'type', '--', str(library.parent)], check=True)
        key('Return')
        press(proc, spanish('setup.openLibrary'))
        wait_text(proc, spanish('nav.guides'))
        assert json.loads(path.with_name('settings.json').read_text(encoding='utf-8')) == {'library': str(library)}
        print('PASS: Setup used an existing local library and relaunched into Spanish', flush=True)
        quit_app(proc)

        env['XDG_DATA_HOME'] = str(tmp / 'fresh-profile')
        env['XDG_CACHE_HOME'] = str(tmp / 'fresh-cache')
        proc = start(('--data', str(other)))
        wait_text(proc, spanish('nav.guides'))
        wait_text(proc, spanish('search.library'))
        assert json.loads(path.read_text(encoding='utf-8')) == {'language': 'es-419'}
        print('PASS: restart with a new WebView profile and different library', flush=True)
        item = check_native_menu(proc, 'native.menu.quitLastbook')
        print(f'PASS: native menu is in Spanish after restart ({item})', flush=True)
        press(proc, spanish('nav.settings'))
        wait_text(proc, spanish('setup.settingsTitle'))
        select(proc, spanish('language.label'), False)
        press(proc, spanish('language.save'))
        wait_text(proc, i18n_native.lookup('language.saved', 'en'))
        wait_text(proc, 'Library and local AI')
        assert json.loads(path.read_text(encoding='utf-8')) == {'language': 'en'}
        press(proc, 'Back to the library')
        wait_text(proc, 'Guides')
        print('PASS: Settings switched back to English without relaunch', flush=True)
        quit_app(proc)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='lastbook-native-i18n-') as tmp:
        run(tmp)

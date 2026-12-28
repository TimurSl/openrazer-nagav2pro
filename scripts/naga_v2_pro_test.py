#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Пошаговый тест Razer Naga V2 Pro: Hyperscroll, бинды, Hypershift.

На каждом шаге скрипт отправляет пакеты прямо в мышь через hidraw, проверяет
ответ и спрашивает, что получилось на самом деле:

    y - да, работает      n - нет            r - повторить шаг
    s - пропустить        q - закончить (настройки вернутся)

Перед первой записью текущие настройки читаются и сохраняются в файл, в конце
(и по Ctrl+C) возвращаются обратно.

    sudo python3 scripts/naga_v2_pro_test.py              все этапы
    sudo python3 scripts/naga_v2_pro_test.py --only modes,hypershift
    sudo python3 scripts/naga_v2_pro_test.py --restore ФАЙЛ
    sudo python3 scripts/naga_v2_pro_test.py --factory 0x60,0x6d  заводские функции
    python3 scripts/naga_v2_pro_test.py --demo            без мыши, на эмуляторе
"""
import argparse
import contextlib
import datetime
import errno
import glob
import json
import os
import select
import signal
import struct
import subprocess
import sys
import time

sys.path.insert(1, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), 'pylib'))

from openrazer import naga_v2_pro as naga  # noqa: E402

# Reports before version 2 can have a wrong mapping in their backup
REPORT_VERSION = 2

VENDOR_ID = 0x1532
PRODUCT_IDS = {0x00A7: 'кабель', 0x00A8: 'донгл'}
STATUS = {0: 'новая', 1: 'занята', 2: 'OK', 3: 'ошибка', 4: 'таймаут', 5: 'не поддерживается'}

STAGES = {
    'probe': 'Диагностика чтения (ничего не меняет)',
    'modes': 'Режимы колеса 1-6',
    'position': 'Номер режима и позиция в списке',
    'cycle': 'Кнопка под колесом',
    'custom': 'Режим Custom: шаги, натяжение, кривая',
    'direction': 'Custom: своё натяжение для каждого направления',
    'research': 'Неизвестные поля Custom',
    'buttons': 'Таблица биндов (ничего не меняет)',
    'calibrate': 'Калибровка: какая кнопка какой hex-код',
    'bind': 'Бинд кнопки',
    'hypershift': 'Hypershift',
    'driver': 'Драйвер razermouse из этого репозитория',
    'listen': 'Прослушка: всё, что присылает мышь (ничего не меняет)',
    'pr2956': 'OpenRazer PR #2956, HyperScroll (нужен модуль razermouse из этого PR)',
    'pr2962': 'OpenRazer PR #2962, бинды кнопок (нужен модуль razermouse из этого PR)',
}
# Only on request
EXTRA_STAGES = ('listen', 'pr2956', 'pr2962')

MODE_FEEL = {
    naga.STANDARD: 'обычные шаги',
    naga.DISTINCT: 'как Standard, но щелчки чётче, разница небольшая',
    naga.ULTRA_FINE: 'мелкие частые шаги',
    naga.ADAPTIVE: 'при быстрой прокрутке сопротивление падает',
    naga.SMOOTH: 'крутится без шагов',
    naga.CUSTOM: 'то, что настроено в Custom',
}

# None of the answers to a question, a stray press must not answer it
KEY_J, KEY_K = 0x0D, 0x0E

# The curve and samples of the "Saved custom scroll profile" capture: 14 points
# in each direction, so every curve needs two reports.
LONG_CURVE = ((0, 51), (17, 76), (50, 76), (73, 53), (100, 53))
LONG_SAMPLES = ((0, 6, 13, 20, 27, 35, 43, 50, 58, 66, 74, 83, 92, 100),
                (0, 9, 18, 27, 35, 43, 50, 58, 66, 74, 81, 88, 94, 100))


# Which part of the settings a command or a sysfs file changes
SECTIONS = {
    (0x15, 0x00): 'profiles', (0x15, 0x07): 'profiles',
    (0x15, 0x09): 'image', (0x15, 0x03): 'image', (0x15, 0x04): 'image',
    (0x02, 0x0c): 'buttons',
    (0x00, 0x04): 'device_mode',
    'hyperscroll_profile': 'profiles', 'hyperscroll_profile_enabled': 'profiles',
    'hyperscroll_custom_profile': 'image', 'hyperscroll_custom_profile_save': 'image',
    'button_mapping': 'buttons',
    # Pull requests of OpenRazer
    'scroll_profile': 'profiles', 'scroll_profiles_enabled': 'profiles', 'scroll_custom_profile': 'image', 'button_action': 'buttons',
}


# The functions of a new mouse, without the keys of the side plates
FACTORY = {
    0x01: '0101010000', 0x02: '0101020000', 0x03: '0101030000', 0x04: '0101040000', 0x05: '0101050000', 0x09: '0101090000', 0x0a: '01010a0000',
    0x0e: '0701040000', 0x34: '0e03680014', 0x35: '0e03690014', 0x60: '0601060000', 0x6d: '1201040000',
}


def factory_key(button):
    """HID key of a side button: 1-9, 0, - and = with twelve buttons, 1-6 with six"""
    for first, count in ((0x40, 12), (0x50, 6)):
        if first <= button < first + count:
            return naga.SIDE_BUTTON_KEYS[button - first]
    return None


def factory_mapping(button, layer, profile=1):
    """The mapping a new mouse has, None for an unknown button. The keys of the Hypershift layer really have length 1."""
    key = factory_key(button)
    if key is not None:
        return bytes((profile, button, layer, naga.FUNCTION_KEYBOARD, 1 if layer else 2, 0, key, 0, 0, 0))
    if button in FACTORY:
        return bytes((profile, button, layer)) + bytes.fromhex(FACTORY[button]).ljust(7, b'\0')
    return None


# What to press for the calibration, with the code to expect
SIDE_PLATES = {
    '12': [(f'Боковая {number}', 0x3f + number) for number in range(1, 13)],
    '6': [(f'Боковая {number}', 0x4f + number) for number in range(1, 7)],
    '2': [('Боковая задняя (назад)', 0x04), ('Боковая передняя (вперёд)', 0x05)],
}
OTHER_BUTTONS = [
    ('Нажатие на колесо', 0x03),
    ('Наклон колеса влево', 0x34),
    ('Наклон колеса вправо', 0x35),
    ('Кнопка режима колеса', 0x6d),
    ('Кнопка DPI', 0x60),
    ('Кнопка профиля снизу мыши', 0x0e),
]
BUTTON_NAMES = {
    0x01: '(левая)', 0x02: '(правая)', 0x04: '(боковая назад)', 0x05: '(боковая вперёд)', 0x09: '(колесо вверх)', 0x0a: '(колесо вниз)',
    **{code: f'({name[0].lower() + name[1:]})' for name, code in OTHER_BUTTONS},
    **{code: f'({name[0].lower() + name[1:]} из 12)' for name, code in SIDE_PLATES['12']},
    **{code: f'({name[0].lower() + name[1:]} из 6)' for name, code in SIDE_PLATES['6']},
}
# Left and right have to keep working, the wheel would type while scrolling
CALIBRATION_KEEP = (0x01, 0x02, 0x09, 0x0a)
# The key each button types during the calibration, from A on
CALIBRATION_KEYS = {button: 0x04 + index for index, button in enumerate(sorted(button for button in naga.BUTTONS.values() if button not in CALIBRATION_KEEP))}
CALIBRATION_SPARE_KEYS = tuple(range(0x1e, 0x28)) + tuple(range(0x68, 0x74))  # 1-0, F13-F24


def is_leftover(mapping):
    """Check if a button still types its key of an interrupted calibration"""
    _, button, layer = mapping[:3]
    return layer == naga.NORMAL and button in CALIBRATION_KEYS and mapping[3:] == naga.set_button(button, naga.key_function(CALIBRATION_KEYS[button])).arguments[3:]


class DeviceError(Exception):
    """The mouse didn't do what the protocol says"""


class Quit(Exception):
    """The user wants to stop"""


# ------------------------------------------------------------------- transports

class Mouse:
    """What the tests need from a mouse, real or emulated"""
    product_id = 0
    buttons = 0

    def __init__(self):
        self.reports = []  # raw reports of the keyboard interfaces, for the log

    def transfer(self, packet):
        raise NotImplementedError

    def events(self, timeout, stdin=False):
        raise NotImplementedError

    def drain(self):
        """Forget the input so far"""
        raise NotImplementedError

    def gesture(self, name, *args):
        """Tell the emulator what the user is asked to do"""

    def has_attribute(self, name):
        """Check for a sysfs file of the razermouse driver"""
        return False

    def read_attribute(self, name, binary=False):
        raise NotImplementedError

    def write_attribute(self, name, value):
        raise NotImplementedError

    def decode(self, interface, data):
        """Turn an input report into (kind, value) tuples"""
        if data[:2] == b'\x05\x3a':
            return [('stage', (data[2], data[3] & 0x7f))]
        if interface == 0 and len(data) == 8:
            result = []
            if data[0] != self.buttons:
                self.buttons = data[0]
                result.append(('button', data[0]))
            wheel = struct.unpack('b', data[3:4])[0]
            if wheel:
                result.append(('wheel', wheel))
            return result
        if interface == 2 and len(data) == 8:
            return [('key', key) for key in data[2:] if key]
        if interface == 1 and data[0] == 0x01:
            return [('key', key) for key in data[2:] if key]
        return [('raw', f'{interface}: {data.hex(" ")}')]


class HidrawMouse(Mouse):
    """The real mouse through /dev/hidraw*"""

    def __init__(self, product_id, nodes):
        super().__init__()
        self.product_id = product_id
        self.descriptors = {}
        for interface, node in nodes.items():
            self.descriptors[interface] = os.open(node, os.O_RDWR | os.O_NONBLOCK)
        self.sysfs = os.path.realpath(f'/sys/class/hidraw/{os.path.basename(nodes[0])}/device')

    @staticmethod
    def find():
        """Get {product ID: {interface: device node}}"""
        found = {}
        for path in glob.glob('/sys/class/hidraw/hidraw*'):
            with open(os.path.join(path, 'device', 'uevent'), encoding='utf-8') as file:
                values = dict(line.strip().split('=', 1) for line in file if '=' in line)
            _, vendor, product = (int(part, 16) for part in values.get('HID_ID', '0:0:0').split(':'))
            phys = values.get('HID_PHYS', '')
            if vendor == VENDOR_ID and product in PRODUCT_IDS and '/input' in phys:
                interface = int(phys.rsplit('/input', 1)[1])
                found.setdefault(product, {})[interface] = '/dev/' + os.path.basename(path)
        return {product: nodes for product, nodes in found.items() if 0 in nodes}

    @staticmethod
    def _ioctl(descriptor, number, buffer):
        import fcntl
        request = (3 << 30) | (len(buffer) << 16) | (ord('H') << 8) | number
        fcntl.ioctl(descriptor, request, buffer)

    def transfer(self, packet):
        # Report ID 0 goes in front of the 90 bytes
        self._ioctl(self.descriptors[0], 0x06, bytearray(b'\0' + packet))
        deadline = time.monotonic() + 1
        while True:
            time.sleep(0.03)
            buffer = bytearray(91)
            self._ioctl(self.descriptors[0], 0x07, buffer)
            response = bytes(buffer[1:])
            matches = response[1] == packet[1] and response[6:8] == packet[6:8]
            if matches and response[0] > 1:
                return response
            if time.monotonic() > deadline:
                if matches:
                    return response
                raise DeviceError('мышь не ответила за секунду (спит? выключена? другая программа шлёт команды?)')

    def events(self, timeout, stdin=False):
        waiting = {descriptor: interface for interface, descriptor in self.descriptors.items()}
        ready, _, _ = select.select(list(waiting) + ([sys.stdin] if stdin else []), [], [], timeout)
        result = []
        for item in ready:
            if item is sys.stdin:
                result.append(('enter', None))
                continue
            data = os.read(item, 64)
            if waiting[item] != 0:
                self.reports.append(f'{waiting[item]}: {data.hex(" ")}')
            result += self.decode(waiting[item], data)
        return result

    def drain(self):
        # The kernel keeps up to 64 reports per interface. Don't wait for the
        # end of a movement which goes on.
        deadline = time.monotonic() + 0.3
        descriptors = list(self.descriptors.values())
        while time.monotonic() < deadline:
            ready, _, _ = select.select(descriptors, [], [], 0)
            if not ready:
                break
            for descriptor in ready:
                data = os.read(descriptor, 64)
                if descriptor == self.descriptors[0] and len(data) == 8:
                    self.buttons = data[0]

    def has_attribute(self, name):
        return os.path.exists(os.path.join(self.sysfs, name))

    def read_attribute(self, name, binary=False):
        with open(os.path.join(self.sysfs, name), 'rb') as file:
            value = file.read()
        return value if binary else value.decode('ascii').strip()

    def write_attribute(self, name, value):
        # The driver has to get everything in one write
        with open(os.path.join(self.sysfs, name), 'wb', buffering=0) as file:
            file.write(value if isinstance(value, bytes) else value.encode('ascii'))


class DemoMouse(Mouse):
    """
    Emulated mouse, answers like a real one with firmware 1.03

    That includes its oddities: see openrazer/naga_v2_pro.py.
    """
    product_id = 0x00A8

    def __init__(self):
        super().__init__()
        self.position = 1
        self.profiles = [1, 2, 3, 4, 5, 6]
        image = naga.custom_image(24, 50)
        self.blocks = {self._slot(command): command.arguments for command in naga.image_commands(image)}
        self.saved_settings = image[:naga.BLOCK_SIZE]
        self.mode = 0
        self.map = {}
        self.last_layer = {}
        for button in naga.BUTTONS.values():
            for layer in (naga.NORMAL, naga.HYPERSHIFT):
                self.map[button, layer] = factory_mapping(button, layer)[3:]
        self.queue = []

    @staticmethod
    def _slot(command):
        arguments = command.arguments
        return (command.command_id & 0x7f, arguments[2:5] if command.command_id & 0x7f == 0x04 else b'')

    def _points(self, number):
        """Get all points of a curve"""
        points = naga.parse_points(self.blocks[0x04, bytes((number, 0, 0))])
        count = struct.unpack_from('>H', self.blocks[0x03, b''], 18 + 2 * number)[0]
        if count > naga.POINTS_PER_BLOCK and (0x04, bytes((number, 0, 8))) in self.blocks:
            points += naga.parse_points(self.blocks[0x04, bytes((number, 0, 8))])
        return points

    def _read_curve(self, arguments):
        offset, count = struct.unpack_from('>HH', arguments, 3)
        points = self._points(1) + [(0, 0)] * naga.POINTS_MAX
        data = b''.join(struct.pack('<2f', *point) for point in points[offset:offset + count])
        return (bytes(arguments[:7]) + data).ljust(naga.BLOCK_SIZE, b'\0')

    def _read_header(self):
        header = bytearray(self.blocks[0x03, b''])
        for number, offset in ((1, 8), (2, 16)):
            if header[offset:offset + 4] == bytes(4):
                header[offset:offset + 4] = struct.pack('<f', self._points(number)[-1][0] / 2)
        return header

    def _stage_event(self):
        self.queue.append(('stage', (self.position, self.profiles[self.position - 1])))

    def transfer(self, packet):
        response = bytearray(packet)
        response[0] = 2
        command = naga.Command(packet[6], packet[7], packet[8:8 + packet[5]])
        arguments = bytearray(command.arguments)
        key = command[:2]

        if key == (0x15, 0x80):
            arguments[1] = self.position
        elif key == (0x15, 0x00) and 1 <= arguments[1] <= len(self.profiles):
            self.position = arguments[1]
            self._stage_event()
        elif key == (0x15, 0x87):
            arguments[:] = naga.set_stages(self.profiles, self.position).arguments
        elif key == (0x15, 0x07) and 1 <= arguments[1] <= arguments[2]:
            self.position, self.profiles = arguments[1], naga.parse_stages(bytes(arguments))
            self._stage_event()
        elif key == (0x15, 0x89):
            arguments[:] = self.saved_settings
        elif key == (0x15, 0x83):
            arguments[:] = self._read_header()
        elif key == (0x15, 0x84):
            arguments[:] = self._read_curve(arguments)
        elif key in ((0x15, 0x09), (0x15, 0x03), (0x15, 0x04)):
            self.blocks[self._slot(command)] = command.arguments
            if command.command_id == 0x04 and arguments[2] == 3:
                self._stage_event()
        elif key == (0x02, 0x0c):
            self.map[arguments[1], arguments[2]] = bytes(arguments[3:])
            self.last_layer[arguments[1]] = arguments[2]
        elif key == (0x02, 0x8c) and (arguments[1], arguments[2]) in self.map:
            arguments[3:] = self.map[arguments[1], arguments[2]]
            arguments[2] = self.last_layer.get(arguments[1], naga.NORMAL)
        elif key == (0x00, 0x04):
            self.mode = arguments[0]
        elif key == (0x00, 0x84):
            arguments[0] = self.mode
        elif key == (0x00, 0x81):
            arguments[:2] = b'\x02\x61'
        elif key == (0x05, 0x84):
            arguments[0] = 1
        elif key == (0x07, 0x80):
            arguments[1] = 0xa6
        else:
            response[0] = 3
        response[8:8 + len(arguments)] = arguments
        return bytes(response)

    def gesture(self, name, *args):
        if name == 'cycle':
            for _ in range(args[0]):
                self.position = self.position % len(self.profiles) + 1
                self._stage_event()
        elif name == 'press':
            button, held = args
            layer = naga.NORMAL
            if held is not None and self.map.get((held, naga.NORMAL), b'\0')[0] == naga.FUNCTION_HYPERSHIFT:
                layer = naga.HYPERSHIFT
            function = self.map.get((button, layer), bytes(7))
            if function[0] == naga.FUNCTION_KEYBOARD:
                self.queue.append(('key', function[3]))
            elif function[0] == naga.FUNCTION_MOUSE:
                self.queue += [('button', 1 << (function[2] - 1)), ('button', 0)]
            elif function[0] == naga.FUNCTION_SCROLL_MODE:
                self.gesture('cycle', 1)

    def events(self, timeout, stdin=False):
        events, self.queue = self.queue, []
        return events or [('enter', None)]

    def drain(self):
        self.queue = []


# ------------------------------------------------------------------- the session

class Terminal:
    """Questions and colours"""
    COLOURS = {'ok': '32', 'bad': '31', 'dim': '2', 'head': '1', 'ask': '36'}
    ANSWERS = {'y': 'y', 'yes': 'y', 'д': 'y', 'да': 'y', 'n': 'n', 'no': 'n', 'нет': 'n',
               's': 's', 'r': 'r', 'q': 'q'}

    def __init__(self, always_yes=False):
        self.always_yes = always_yes
        self.colour = sys.stdout.isatty()

    def print(self, text='', style=None):
        if style and self.colour:
            text = f'\033[{self.COLOURS[style]}m{text}\033[0m'
        try:
            print(text, flush=True)
        except OSError:
            pass  # The terminal is closed, the settings still have to be restored

    def input(self, prompt):
        if self.colour:
            prompt = f'\033[{self.COLOURS["ask"]}m{prompt}\033[0m'
        try:
            return input(prompt)
        except EOFError as error:
            raise Quit from error

    def ask(self, question):
        if self.always_yes:
            self.print(f'  ? {question}  [y] (авто)', 'ask')
            return 'y'
        while True:
            answer = self.ANSWERS.get(self.input(f'  ? {question}  [y/n/r/s/q] ').strip().lower())
            if answer:
                return answer
            self.print('    Ответь латинской буквой: y, n, r, s или q', 'dim')

    def choose(self, question, options):
        if self.always_yes:
            return options[0]
        while True:
            answer = self.input(f'  ? {question}  [{"/".join(options)}/q] ').strip().lower()
            if answer in options:
                return answer
            if answer in ('q', 'й'):
                raise Quit
            self.print(f'    Варианты: {", ".join(options)} или q', 'dim')

    def comment(self):
        if self.always_yes:
            return ''
        return self.input('    Что было не так? (Enter - без комментария) ').strip()

    @staticmethod
    def quiet():
        """Hide what the mouse types while the script listens to it"""
        try:
            import termios
            descriptor = sys.stdin.fileno()
            before = termios.tcgetattr(descriptor)
        except Exception:  # pylint: disable=broad-except
            return lambda: None
        after = before[:]
        after[3] &= ~termios.ECHO
        termios.tcsetattr(descriptor, termios.TCSADRAIN, after)
        return lambda: termios.tcsetattr(descriptor, termios.TCSAFLUSH, before)


@contextlib.contextmanager
def uninterrupted(terminal):
    """Finish writing the settings back before Ctrl+C or a closed terminal stops the test, unless the user insists"""
    presses = []

    def handler(number, _):
        presses.append(number)
        if presses.count(signal.SIGINT) > 2:
            raise KeyboardInterrupt
        terminal.print('  Подожди, возвращаю настройки (ещё раз Ctrl+C - бросить)' if len(presses) > 1 else '  Подожди, возвращаю настройки', 'bad')
    before = {number: signal.signal(number, handler) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for number, old in before.items():
            signal.signal(number, old)


class Session:
    """Sends commands, keeps the log, the results and the settings to restore"""

    def __init__(self, mouse, terminal, button, shift_button, force=False):
        self.mouse = mouse
        self.terminal = terminal
        self.button = button
        self.shift_button = shift_button
        self.force = force
        self.transaction = 0
        self.start = time.monotonic()
        self.log = []
        self.results = []
        self.checks = []
        self.backup = {'position': None, 'profiles': None, 'image': None, 'buttons': [], 'device_mode': None}
        self.onboard_profile = 1
        self.curves_readable = False
        self.info = {}
        self.button_map = {}
        self.changed = set()
        self.changed_buttons = set()
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        self.report_path = os.path.abspath(f'naga-v2-pro-test-{stamp}.json')

    # commands

    def command(self, command, note='', required=True, quiet=False):
        """Send one command and get the arguments of the answer"""
        # Synapse counts from 0x00 to 0x1e. The driver warns about 0x00, so it is skipped.
        self.transaction = self.transaction % 0x1e + 1
        packet = naga.packet(self.transaction, command)
        shown = command.arguments.hex(' ')
        if len(command.arguments) > 10:
            shown = command.arguments.rstrip(b'\0').ljust(7, b'\0').hex(' ')
        shown = shown if len(shown) <= 72 else shown[:69] + '...'
        if not quiet:
            self.terminal.print(f'  -> {command.command_class:02x}:{command.command_id:02x}  {shown}' + (f'   {note}' if note else ''), 'dim')

        entry = {'time': round(time.monotonic() - self.start, 3), 'sent': packet.hex(), 'note': note}
        self.log.append(entry)
        response = self.mouse.transfer(packet)
        entry['received'] = response.hex()

        if response[0] not in (1, 2):
            status = STATUS.get(response[0], hex(response[0]))
            if not quiet:
                self.terminal.print(f'  <- статус {response[0]:02x}: {status}', 'bad' if required else 'dim')
            if required:
                raise DeviceError(f'команда {command.command_class:02x}:{command.command_id:02x}: {status}')
            return None
        return response[8:8 + max(response[5], len(command.arguments))]

    def write(self, command, note='', quiet=False):
        self.mark_changed(command[:2], command.arguments)
        self.mouse.drain()
        return self.command(command, note, quiet=quiet)

    def mark_changed(self, what, value=b''):
        """Remember what has to be restored"""
        self.changed.add(SECTIONS[what])
        if SECTIONS[what] == 'buttons':
            self.changed_buttons.add((value[1], value[2]))

    def check(self, passed, text):
        """Something the script can check without the user"""
        self.checks.append({'passed': bool(passed), 'text': text})
        self.terminal.print(f'  {"+" if passed else "x"} {text}', 'ok' if passed else 'bad')
        return passed

    def note(self, text):
        self.checks.append({'passed': None, 'text': text})
        self.terminal.print(f'  . {text}')

    # input

    def collect(self, prompt, gesture, done=None, seconds=20, enter='дальше'):
        """Collect input events until done(events), Enter or the timeout"""
        self.mouse.drain()
        self.mouse.reports.clear()
        self.terminal.print(f'  > {prompt} (Enter - {enter})', 'ask')
        self.mouse.gesture(*gesture)
        restore = self.terminal.quiet()
        events = []
        try:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                new = self.mouse.events(0.2, stdin=sys.stdin.isatty())
                events += new
                if ('enter', None) in new or (done and done(events)):
                    break
        finally:
            restore()
        self.log.append({'time': round(time.monotonic() - self.start, 3), 'prompt': prompt, 'reports': self.mouse.reports[:],
                         'events': [list(event) for event in events if event[0] != 'enter']})
        return [event for event in events if event[0] != 'enter']

    def stage_event(self):
        """Get the notification the mouse sends after a mode change"""
        deadline = time.monotonic() + 0.5
        found = None
        while time.monotonic() < deadline and found is None:
            for kind, value in self.mouse.events(0.1):
                if kind == 'stage':
                    found = value
                elif kind == 'enter':
                    return found
        return found

    # tests

    def test(self, name, title, action, question=None, observe=False):
        """
        Run one test and ask about it

        :param observe: There is no wrong answer, only record it
        """
        while True:
            self.checks = []
            self.terminal.print()
            self.terminal.print(f'[{len(self.results) + 1}] {title}', 'head')
            try:
                action()
            except DeviceError as error:
                self.check(False, str(error))
            except OSError as error:
                self.check(False, f'ошибка обмена с мышью: {error}')
            answer = self.terminal.ask(question) if question else None
            if answer != 'r':
                break

        automatic = all(check['passed'] is not False for check in self.checks)
        if answer == 'q':
            raise Quit
        if answer == 's':
            status = 'SKIP'
        elif observe:
            status = 'INFO' if automatic else 'FAIL'
        else:
            status = 'PASS' if automatic and answer != 'n' else 'FAIL'
        comment = self.terminal.comment() if answer == 'n' and not observe else ''
        self.results.append({'name': name, 'title': title, 'status': status, 'question': question,
                             'answer': answer, 'comment': comment, 'checks': self.checks})
        self.terminal.print(f'  = {status}', {'PASS': 'ok', 'FAIL': 'bad'}.get(status, 'dim'))
        return status

    def skip(self, name, title, reason):
        self.terminal.print()
        self.terminal.print(f'{title}: пропускаю, {reason}', 'bad')
        self.results.append({'name': name, 'title': title, 'status': 'SKIP', 'question': None, 'answer': None, 'comment': reason, 'checks': []})

    # settings

    def read_stages(self, quiet=False):
        position = self.command(naga.get_position(), 'активная позиция', quiet=quiet)[1]
        profiles = naga.parse_stages(self.command(naga.get_stages(position), 'список режимов', quiet=quiet))
        if not 1 <= position <= len(profiles):
            raise DeviceError(f'позиция {position} вне списка {profiles}')
        return position, profiles

    def show(self, command, note=''):
        """Send a read command and print the whole answer"""
        try:
            arguments = self.command(command, note, required=False)
        except DeviceError as error:
            self.terminal.print(f'  <- {error}')
            return None
        if arguments is None:
            return None
        text = arguments.hex(' ') if len(arguments) <= 10 else arguments.rstrip(b'\0').ljust(7, b'\0').hex(' ')
        self.terminal.print(f'  <- {text}')
        return bytes(arguments)

    def read_head(self, quiet=False):
        """Read the settings and the header of the custom profile"""
        return b''.join(bytes(self.command(naga.read_block(index), 'Custom', quiet=quiet)) for index in (0, 1))

    def read_curve(self, image, quiet=False):
        """Read the first force curve, the mouse doesn't return the other ones. The image tells its length."""
        points = []
        for index in (2, 3):
            count = naga.block_points(image, index)
            if count:
                points += naga.parse_points(bytes(self.command(naga.read_block(index, count), 'Custom, кривая 1', quiet=quiet)))
        return points

    def read_image(self, quiet=False, head=None):
        """Read the custom profile, as far as the mouse returns it"""
        head = head or self.read_head(quiet)
        curve = self.read_curve(head, quiet)
        if not curve:
            raise ValueError('мышь не вернула ни одной точки')
        image = naga.image_from_curves(head, curve, naga.second_curve(head, curve))
        naga.parse_custom_image(image)
        return image

    def image_problems(self, image):
        """Compare what the mouse has with an image, as far as it can be read"""
        head = self.read_head(quiet=True)
        problems = []
        if head[naga.BLOCK_SIZE + 20:naga.BLOCK_SIZE + 26] != image[naga.BLOCK_SIZE + 20:naga.BLOCK_SIZE + 26]:
            problems.append('число точек')
        if self.curves_readable and self.read_curve(image, quiet=True) != naga.parse_custom_image(image).curves[0]:
            problems.append('кривая 1')
        return problems

    def write_image(self, image, note='Custom', blocks=None):
        for index, command in zip(naga.used_blocks(image), naga.image_commands(image)):
            if blocks is None or index in blocks:
                self.write(command, note)

    def read_button(self, button, layer, quiet=False, required=True):
        arguments = self.command(naga.get_button(button, layer, self.onboard_profile), quiet=quiet, required=required)
        if arguments is None:
            return None
        if arguments[1] != button:
            raise DeviceError(f'в ответе другая кнопка: {arguments.hex(" ")}')
        # Byte 2 of the answer is the layer written last, not the requested one
        return bytes((arguments[0], button, layer)) + bytes(arguments[3:10])

    def read_layers(self, button, quiet=False):
        """Get {layer: mapping} of a button"""
        layers = {layer: self.read_button(button, layer, quiet=quiet, required=False) for layer in (naga.NORMAL, naga.HYPERSHIFT)}
        return {layer: mapping for layer, mapping in layers.items() if mapping is not None}

    def allow_buttons(self, needed):
        """
        Make sure that the mappings a stage changes can be restored

        :param needed: List of (button, layer)
        """
        known = {tuple(bytes.fromhex(mapping)[1:3]) for mapping in self.backup['buttons']}
        added = []
        for button, layer in needed:
            if (button, layer) in known or self.force:
                continue
            name = f'{"слой Hypershift" if layer else "обычный слой"} кнопки 0x{button:02x}'
            key = factory_key(button)
            if key is None:
                self.terminal.print(f'  x {name} мышь не отдаёт, а заводской бинд этой кнопки неизвестен', 'bad')
                return False
            self.terminal.print()
            self.terminal.print(f'Мышь не говорит, что сейчас назначено на {name}.')
            answer = self.terminal.ask(f'После теста поставить туда заводскую клавишу {key_name(key)}? (n - пропустить этап)')
            if answer == 'q':
                raise Quit
            if answer != 'y':
                return False
            added.append(naga.set_button(button, naga.key_function(key), layer, self.onboard_profile).arguments.hex())
        self.backup['buttons'] += added
        return True

    def make_backup(self):
        """Read everything the tests change"""
        self.terminal.print('Читаю текущие настройки', 'head')
        firmware = self.command(naga.Command(0x00, 0x81, bytes(2)), 'прошивка', required=False)
        battery = self.command(naga.Command(0x07, 0x80, bytes(2)), 'батарея', required=False)
        mode = self.command(naga.Command(0x00, 0x84, bytes(2)), 'режим устройства', required=False)
        onboard = self.command(naga.Command(0x05, 0x84, bytes(1)), 'активный профиль памяти', required=False)
        self.info = {
            'product_id': f'{self.mouse.product_id:04x}',
            'firmware': firmware and f'{firmware[0]}.{firmware[1]:02d}',
            'battery': battery and round(battery[1] / 2.55),
            'device_mode': mode and mode[0],
            'onboard_profile': onboard and onboard[0],
        }
        if onboard and 1 <= onboard[0] <= 5:
            self.onboard_profile = onboard[0]
        if mode:
            self.backup['device_mode'] = mode[0]

        try:
            self.backup['position'], self.backup['profiles'] = self.read_stages()
        except (DeviceError, ValueError) as error:
            self.terminal.print(f'  x список режимов не читается: {error}', 'bad')
        try:
            head = self.read_head()
            try:
                image = self.read_image(head=head)
                self.backup['image'] = image.hex()
                self.curves_readable = True
                if not naga.settings_fit(head, naga.parse_custom_image(image).curves[0]):
                    self.terminal.print('  . кривую Custom для прокрутки вниз мышь не отдаёт, при возврате запишу отражение верхней')
            except (DeviceError, ValueError) as error:
                self.backup['image'] = naga.image_from_settings(head[:naga.BLOCK_SIZE]).hex()
                self.terminal.print(f'  . кривые Custom не читаются ({error}), для возврата соберу их из ползунков Synapse')
        except (DeviceError, ValueError) as error:
            self.terminal.print(f'  x Custom не читается: {error}', 'bad')
        try:
            self.remove_leftovers()
            for button in (self.button, self.shift_button):
                self.backup['buttons'] += [mapping.hex() for mapping in self.read_layers(button).values()]
        except (DeviceError, ValueError) as error:
            self.terminal.print(f'  x бинды не читаются: {error}', 'bad')

        self.terminal.print()
        self.terminal.print(f'Прошивка {self.info["firmware"]}, батарея {self.info["battery"]}%, профиль памяти {self.onboard_profile}')
        if self.backup['profiles']:
            names = [naga.PROFILE_NAMES[profile] for profile in self.backup['profiles']]
            self.terminal.print(f'Режимы: {", ".join(names)}; активен {names[self.backup["position"] - 1]}')
        self.save_report()
        self.terminal.print(f'Копия настроек и отчёт: {self.report_path}')

    def remember_buttons(self, needed):
        """Add mappings to the backup, a list of (button, layer)"""
        known = {tuple(bytes.fromhex(mapping)[1:3]) for mapping in self.backup['buttons']}
        for button, layer in needed:
            if (button, layer) not in known:
                self.backup['buttons'].append(self.read_button(button, layer, quiet=True).hex())
        self.save_report()

    def write_attribute(self, name, value):
        """Write a sysfs file of the driver: text or bytes"""
        data = value if isinstance(value, bytes) else bytes.fromhex(value) if name == 'button_mapping' else b''
        self.mark_changed(name, data)
        text = value.hex(' ') if isinstance(value, bytes) else value
        self.terminal.print(f'  -> {name}: {text if len(text) < 60 else text[:57] + "..."}', 'dim')
        self.mouse.write_attribute(name, value)
        self.log.append({'time': round(time.monotonic() - self.start, 3), 'attribute': name, 'written': text})

    def check_refused(self, name, value, text):
        """The driver has to answer EINVAL"""
        try:
            self.write_attribute(name, value)
        except OSError as error:
            self.check(error.errno == errno.EINVAL, f'{text}: {"отказ, как и надо" if error.errno == errno.EINVAL else error}')
        else:
            self.check(False, f'{text}: драйвер это принял')

    def remove_leftovers(self):
        """
        Look for the temporary keys of a calibration which didn't get to restore them

        They would be taken for the user's own functions and be written back.
        """
        found = []
        for button in CALIBRATION_KEYS:
            mapping = self.read_button(button, naga.NORMAL, quiet=True, required=False)
            if mapping is not None and is_leftover(mapping):
                found.append(button)
        if not found:
            return
        self.terminal.print()
        self.terminal.print('Похоже, прошлая калибровка не вернула бинды этих кнопок, они печатают её временные буквы:', 'bad')
        for button in found:
            self.terminal.print(f'  0x{button:02x} {BUTTON_NAMES[button]}: {key_name(CALIBRATION_KEYS[button])}')
        answer = self.terminal.ask('Поставить им заводские функции? (n - это мои бинды)')
        if answer == 'q':
            raise Quit
        if answer == 'y':
            set_factory(self, found, (naga.NORMAL,))
            # This isn't something to undo
            self.changed.discard('buttons')
            self.changed_buttons.clear()

    def restore_buttons(self):
        """Write the changed mappings back at once and get the buttons where that failed"""
        failed = []
        for mapping in self.backup['buttons']:
            wanted = bytes.fromhex(mapping)
            if (wanted[1], wanted[2]) not in self.changed_buttons:
                continue
            self.write(naga.Command(0x02, 0x0c, wanted), quiet=True)
            if self.read_button(wanted[1], wanted[2], quiet=True) == wanted:
                self.changed_buttons.discard((wanted[1], wanted[2]))
            else:
                failed.append(wanted[1])
        return failed

    def restore(self, backup=None):
        """
        Write the settings the tests changed back and check that they are there

        :param backup: Restore everything out of this backup instead
        """
        if backup is None:
            backup = {key: value if key in self.changed or key == 'position' else None for key, value in self.backup.items()}
            backup['buttons'] = [mapping for mapping in self.backup['buttons'] if tuple(bytes.fromhex(mapping)[1:3]) in self.changed_buttons]
        self.terminal.print()
        self.terminal.print('Возвращаю настройки', 'head')
        problems = []
        unchecked = []

        def attempt(what, action):
            try:
                action()
            except (DeviceError, ValueError, OSError) as error:
                problems.append(f'{what}: {error}')

        if backup['image']:
            attempt('Custom', lambda: self.write_image(bytes.fromhex(backup['image'])))
        if backup['profiles']:
            attempt('режимы', lambda: self.write(naga.set_stages(backup['profiles'], backup['position']), 'режимы'))
        for mapping in backup['buttons'] or []:
            attempt('бинды', lambda mapping=mapping: self.write(naga.Command(0x02, 0x0c, bytes.fromhex(mapping)), 'бинд'))
        if backup['device_mode'] is not None:
            attempt('режим устройства', lambda: self.write(naga.Command(0x00, 0x04, bytes((backup['device_mode'], 0))), 'режим устройства'))

        def compare():
            if backup['image']:
                problems.extend(f'Custom после записи отличается от копии: {problem}' for problem in self.image_problems(bytes.fromhex(backup['image'])))
            if backup['profiles'] and self.read_stages(quiet=True) != (backup['position'], backup['profiles']):
                problems.append('режимы после записи отличаются от копии')
            for mapping in backup['buttons'] or []:
                wanted = bytes.fromhex(mapping)
                current = self.read_button(wanted[1], wanted[2], quiet=True, required=False)
                if current is None:
                    unchecked.append(f'0x{wanted[1]:02x} {"Hypershift" if wanted[2] else "обычный слой"}')
                elif current != wanted:
                    problems.append(f'бинд кнопки 0x{wanted[1]:02x} отличается от копии')

        attempt('проверка', compare)
        for problem in problems:
            self.terminal.print(f'  x {problem}', 'bad')
        if not problems:
            self.changed.clear()
            self.changed_buttons.clear()
            self.terminal.print('  + всё записано обратно, прочитанное совпадает с копией', 'ok')
            if unchecked:
                self.terminal.print(f'  . записано, но мышь не даёт прочитать: {", ".join(unchecked)}')
        return not problems

    def save_report(self):
        report = {'tool': 'naga_v2_pro_test', 'version': REPORT_VERSION, 'demo': isinstance(self.mouse, DemoMouse), 'mouse': self.info,
                  'button': self.button, 'shift_button': self.shift_button,
                  'backup': self.backup, 'button_map': self.button_map, 'results': self.results, 'log': self.log}
        with open(self.report_path, 'w', encoding='utf-8') as file:
            json.dump(report, file, ensure_ascii=False, indent=1)
        if 'SUDO_UID' in os.environ:
            os.chown(self.report_path, int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID']))


# ------------------------------------------------------------------- the stages

def key_name(key):
    if 0x04 <= key <= 0x1D:
        return chr(ord('A') + key - 0x04)
    if 0x1E <= key <= 0x27:
        return '1234567890'[key - 0x1E]
    if 0x3A <= key <= 0x45:
        return f'F{key - 0x39}'
    if 0x68 <= key <= 0x73:
        return f'F{key - 0x5B}'
    return {0x28: 'Enter', 0x29: 'Esc', 0x2C: 'пробел', 0x2D: '-', 0x2E: '='}.get(key, f'0x{key:02x}')


def describe(function):
    kind, data = function
    if kind == naga.FUNCTION_DISABLED:
        return 'выключена'
    if kind == naga.FUNCTION_MOUSE and data:
        return 'мышь: ' + {1: 'левая', 2: 'правая', 3: 'средняя', 4: 'назад', 5: 'вперёд', 9: 'колесо вверх', 10: 'колесо вниз'}.get(data[0], f'0x{data[0]:02x}')
    if kind == naga.FUNCTION_KEYBOARD and len(data) >= 2:
        return f'клавиша {key_name(data[1])}' + (f' + модификаторы 0x{data[0]:02x}' if data[0] else '')
    if kind == naga.FUNCTION_HYPERSHIFT:
        return 'Hypershift'
    if function == naga.scroll_mode_function():
        return 'режимы колеса по кругу'
    return f'тип 0x{kind:02x}, данные {data.hex(" ") or "-"}'


def describe_mapping(mapping):
    """Like describe(), but factory mappings have a too short length for keys"""
    if mapping[3] == naga.FUNCTION_KEYBOARD:
        return describe(naga.key_function(mapping[6], mapping[5]))
    return describe(naga.parse_button(mapping))


def expect_stage(session, position, profile):
    event = session.stage_event()
    session.check(event == (position, profile),
                  f'мышь сообщила: {"ничего" if event is None else f"позиция {event[0]}, режим {event[1]}"} (ожидалось: позиция {position}, режим {profile})')


def all_modes(session, active=naga.STANDARD):
    session.write(naga.set_stages([1, 2, 3, 4, 5, 6], active), 'включить все режимы')
    session.stage_event()


def stage_modes(session):
    all_modes(session)
    for profile, name in naga.PROFILE_NAMES.items():
        def action(profile=profile, name=name):
            session.write(naga.set_position(profile), name)
            expect_stage(session, profile, profile)
            position, _ = session.read_stages(quiet=True)
            session.check(position == profile, f'мышь читает активную позицию {position}')
        session.test(f'mode-{profile}', f'Режим {profile}: {name}', action, f'Покрути колесо. Похоже на {name} ({MODE_FEEL[profile]})?')


def stage_position(session):
    def action():
        all_modes(session)
        session.write(naga.set_stages([1, 3, 4, 5, 6], 1), 'выключить Distinct')
        expect_stage(session, 1, naga.STANDARD)
        # Profile 3 is Ultra-fine, the third stage of this list is Adaptive
        session.write(naga.set_position(3), 'позиция 3 в новом списке')
        expect_stage(session, 3, naga.ADAPTIVE)
    session.test('position', 'Позиция 3 при выключенном Distinct - это Adaptive', action, 'Сейчас Adaptive, а не мелкие частые шаги (Ultra-fine)?')


def stage_cycle(session):
    def action():
        session.write(naga.set_stages([1, 5], 1), 'только Standard и Smooth')
        session.stage_event()
        events = session.collect('Нажми 4 раза кнопку режима под колесом', ('cycle', 4),
                                 lambda events: sum(kind == 'stage' for kind, _ in events) >= 4)
        seen = [value[1] for kind, value in events if kind == 'stage']
        session.note('режимы по нажатиям: ' + (' -> '.join(naga.PROFILE_NAMES.get(profile, str(profile)) for profile in seen) or 'событий нет'))
        session.check(len(seen) >= 2 and set(seen) == {1, 5}, 'переключались только включённые режимы')
    session.test('cycle', 'Кнопка под колесом перебирает только включённые режимы', action, 'Колесо чередовалось: с шагами <-> без шагов?')
    all_modes(session)


def custom_test(session, name, title, question, image, blocks=None, observe=False):
    """Write a custom profile, activate it and check it"""
    def action():
        all_modes(session, naga.CUSTOM)
        session.write_image(image, blocks=blocks)
        expect_stage(session, naga.CUSTOM, naga.CUSTOM)
        if session.backup['image'] and blocks is None:
            problems = session.image_problems(image)
            session.check(not problems, 'мышь вернула при чтении ту же кривую' if not problems else f'при чтении не совпало: {", ".join(problems)}')
    return session.test(name, title, action, question, observe)


def stage_custom(session):
    custom_test(session, 'custom-8', 'Custom: 8 шагов, натяжение 100', 'Шаги крупные и тугие?', naga.custom_image(8, 100))
    custom_test(session, 'custom-96', 'Custom: 96 шагов, натяжение 100', 'Шаги стали очень мелкими?', naga.custom_image(96, 100))
    custom_test(session, 'custom-24', 'Custom: 24 шага, натяжение 43, ровная кривая (как в дампе)', 'Шаги обычного размера, средней тугости?',
                naga.custom_image(24, 43, naga.CURVE_FLAT))
    custom_test(session, 'custom-free', 'Custom: натяжение 0', 'Колесо крутится свободно, без шагов?', naga.custom_image(24, 0))
    custom_test(session, 'custom-long', 'Custom: длинная кривая, 7 пакетов вместо 5', 'Шаги чувствуются, колесо работает нормально?',
                naga.custom_image(46, 37, LONG_CURVE, samples=LONG_SAMPLES))


def stage_direction(session):
    custom_test(session, 'direction', 'Разные направления: вверх натяжение 100, вниз 0', 'Туго крутится ОТ себя (вверх), а К себе (вниз) - свободно?',
                naga.custom_image(24, (100, 0)))


def stage_research(session):
    speed = ((-720, 0), (0, 1), (720, 0))
    custom_test(session, 'speed-curve', 'Кривая 3: множитель 1 на месте и 0 на краях', 'Крутани резко. При быстрой прокрутке шаги слабеют или пропадают?',
                naga.custom_image(24, 100, speed_curve=speed), observe=True)
    custom_test(session, 'settings-block', 'Те же 24 шага, обычная кривая 3', 'Быстрая прокрутка снова с шагами?', naga.custom_image(24, 100), observe=True)
    custom_test(session, 'no-settings-block', '8 шагов без пакета 15:09', 'Стало 8 крупных шагов, хотя 15:09 не отправлялся?',
                naga.custom_image(8, 100), blocks=(1, 2, 3, 4, 5, 6), observe=True)


def stage_probe(session):
    """Look for a way to read what can't be read yet, only with read commands"""
    def curves():
        head = session.read_head(quiet=True)
        session.show(naga.read_block(0), 'ползунки, сохранённые в Synapse')
        session.show(naga.read_block(1), 'заголовок')
        first, second = struct.unpack_from('>2H', head, naga.BLOCK_SIZE + 20)
        for number, offset, count in ((1, 0, min(first, 8)), (2, 0, min(second, 8)), (3, 0, 3)):
            selector = struct.pack('>BBBHH', 1, naga.CUSTOM, number, offset, count)
            session.show(naga.Command(0x15, 0x84, selector.ljust(naga.BLOCK_SIZE, b'\0')), f'кривая {number}, с точки {offset}, точек {count}')
    session.test('probe-curves', 'Чтение Custom', curves, observe=True)


def stage_buttons(session):
    def action():
        found = []
        empty = timeouts = 0
        for button in range(0x01, 0x80):
            try:
                layers = session.read_layers(button, quiet=True)
                timeouts = 0
            except DeviceError:
                timeouts += 1
                if timeouts == 3:
                    raise
                continue
            if not layers:
                continue
            found.append(button)
            if not any(any(mapping[3:]) for mapping in layers.values()):
                empty += 1
                continue
            functions = [f'{"Hypershift" if layer else "обычный слой"}: {describe_mapping(mapping)}' for layer, mapping in sorted(layers.items())]
            session.note(f'0x{button:02x} {BUTTON_NAMES.get(button, "")}'.rstrip() + ': ' + ' | '.join(functions))
        if empty:
            session.note(f'ещё {empty} номеров читаются, но пустые')
        session.check(session.button in found and session.shift_button in found,
                      f'кнопки для теста 0x{session.button:02x} и 0x{session.shift_button:02x} есть в списке')
    session.test('buttons', 'Таблица кнопок из памяти мыши', action, 'Похоже на твои бинды?')


def stage_calibrate(session):
    """
    Find the code of each button

    Every button types another key for a moment, so the key tells which code the
    button has. The old functions are back before the last question.
    """
    def pressed_button(events, codes):
        """Get the code behind the first press, None without one"""
        # Keys first, a click can happen by accident
        for kind, value in sorted(events, key=lambda event: event[0] != 'key'):
            if kind == 'key':
                if value in codes:
                    return codes[value]
                session.note(f'пришла клавиша {key_name(value)}, её я не назначал: мышь не дала прочитать номер этой кнопки')
            elif kind == 'button' and value in (1, 2):
                return value
        return None

    def key_press(events):
        return any(kind == 'key' for kind, _ in events)

    def any_press(events):
        return key_press(events) or any(kind == 'button' and value in (1, 2) for kind, value in events)

    def action():
        plate = session.terminal.choose('Какая боковая панель стоит, сколько на ней кнопок?', list(SIDE_PLATES))
        session.terminal.print('  Читаю кнопки, около 5 секунд', 'dim')
        known = {tuple(bytes.fromhex(mapping)[1:3]) for mapping in session.backup['buttons']}
        buttons = []
        for button in range(0x01, 0x80):
            mapping = session.read_button(button, naga.NORMAL, quiet=True, required=False)
            if mapping is None or button in CALIBRATION_KEEP:
                continue
            buttons.append(button)
            if (button, naga.NORMAL) not in known:
                session.backup['buttons'].append(mapping.hex())
        session.save_report()
        unknown = [button for button in buttons if button not in CALIBRATION_KEYS]
        if not session.check(buttons and len(unknown) <= len(CALIBRATION_SPARE_KEYS), f'кнопок с номерами: {len(buttons)}, их бинды сохранены'):
            return

        codes = {CALIBRATION_KEYS[button]: button for button in buttons if button in CALIBRATION_KEYS}
        codes.update(zip(CALIBRATION_SPARE_KEYS, unknown))
        session.button_map.clear()
        found = session.button_map
        try:
            for key, button in codes.items():
                command = naga.set_button(button, naga.key_function(key), naga.NORMAL, session.onboard_profile)
                session.write(command, quiet=True)
                if session.read_button(button, naga.NORMAL, quiet=True) != command.arguments:
                    raise DeviceError(f'кнопка 0x{button:02x} не приняла временную клавишу')
            session.terminal.print('  Теперь каждая кнопка печатает свою букву. Не уходи из этого окна терминала.')

            for name, expected in SIDE_PLATES[plate] + OTHER_BUTTONS:
                while True:
                    events = session.collect(f'{name}: нажми один раз', ('press', expected, None), key_press, 60, 'такой кнопки нет')
                    button = pressed_button([event for event in events if event[0] == 'key'], codes)
                    if button is None:
                        break
                    if button in found.values():
                        other = next(key for key, value in found.items() if value == button)
                        session.terminal.print(f'    0x{button:02x} - это уже «{other}». Нажми другую', 'bad')
                        continue
                    found[name] = button
                    session.terminal.print(f'    0x{button:02x}' + ('' if button == expected else f'  (я ждал 0x{expected:02x})'), 'ok')
                    break

            while True:
                events = session.collect('Остались кнопки? Нажимай, покажу код', ('nothing',), any_press, 60, 'закончить')
                button = pressed_button(events, codes)
                if button is None:
                    break
                name = next((key for key, value in found.items() if value == button), None)
                if name is None:
                    name = {1: 'Левая', 2: 'Правая'}.get(button, f'Без названия {sum(key.startswith("Без") for key in found) + 1}')
                    found[name] = button
                session.terminal.print(f'    0x{button:02x}  {name}', 'ok')
        finally:
            with uninterrupted(session.terminal):
                failed = session.restore_buttons()
            session.check(not failed, 'старые бинды вернулись' if not failed else 'не вернулись бинды: ' + ', '.join(f'0x{button:02x}' for button in failed))

        expected = dict(SIDE_PLATES[plate] + OTHER_BUTTONS)
        for name, button in found.items():
            session.note(f'0x{button:02x}  {name}' + (f'  (ожидался 0x{expected[name]:02x})' if expected.get(name, button) != button else ''))
        missing = [name for name in expected if name not in found]
        if missing:
            session.note('пропущены: ' + ', '.join(missing))
        if not any(name in found for name, _ in SIDE_PLATES[plate]):
            session.note('боковая панель не прислала ничего. Проверь её этапом listen')
        unused = [button for button in buttons if button not in found.values()]
        if unused:
            session.note('коды, которые никто не прислал: ' + ', '.join(f'0x{button:02x}' for button in unused))
        session.check(found, f'найдено кнопок: {len(found)}')
    session.test('calibrate', STAGES['calibrate'], action, 'Таблица верная?')


def stage_listen(session):
    """Print everything the mouse sends, without changing anything"""
    names = {0x01: 'левая', 0x02: 'правая', 0x04: 'средняя', 0x08: 'назад', 0x10: 'вперёд'}

    def action():
        session.mouse.drain()
        session.mouse.reports.clear()
        session.terminal.print('  > Нажимай кнопки по одной, до двух минут (Enter - закончить)', 'ask')
        session.mouse.gesture('press', session.button, None)
        restore = session.terminal.quiet()
        heard = []
        shown = 0
        try:
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                events = session.mouse.events(0.2, stdin=sys.stdin.isatty())
                for report in session.mouse.reports[shown:]:
                    session.terminal.print(f'    интерфейс {report}', 'dim')
                shown = len(session.mouse.reports)
                for kind, value in events:
                    text = {
                        'key': lambda: f'клавиша {key_name(value)}',
                        'button': lambda: 'кнопка мыши: ' + (', '.join(name for bit, name in names.items() if value & bit) or f'0x{value:02x}') if value else None,
                        'stage': lambda: f'режим колеса {value[1]}, позиция {value[0]}',
                        'raw': lambda: f'неизвестный отчёт, интерфейс {value}',
                    }.get(kind, lambda: None)()
                    if text:
                        heard.append(text)
                        session.terminal.print(f'    {text}', 'ok')
                if ('enter', None) in events:
                    break
        finally:
            restore()
        session.log.append({'time': round(time.monotonic() - session.start, 3), 'prompt': 'listen', 'reports': session.mouse.reports[:], 'events': heard})
        session.note(f'нажатий: {len(heard)}' + (f' ({", ".join(dict.fromkeys(heard))})' if heard else ', мышь не прислала ничего'))
    session.test('listen', STAGES['listen'], action, observe=True)


def press_test(session, name, title, prompt, question, prepare, held, expected):
    """Set buttons up, let the user press the test button and compare"""
    def action():
        for button, layer, function in prepare:
            session.write(naga.set_button(button, function, layer, session.onboard_profile),
                          f'0x{button:02x}, {"Hypershift" if layer else "обычный слой"}: {describe(function)}')
            mapping = session.read_button(button, layer, quiet=True, required=False)
            if mapping is None:
                session.note(f'0x{button:02x}: бинд не читается')
            else:
                session.check(naga.parse_button(mapping) == function, f'0x{button:02x}: мышь вернула то же самое')
        events = session.collect(prompt, ('press', session.button, held),
                                 lambda events: expected in events or sum(kind in ('key', 'button') and bool(value) for kind, value in events) >= 4)
        heard = [(kind, value) for kind, value in events if kind in ('key', 'button') and value]
        names = [f'клавиша {key_name(value)}' if kind == 'key' else f'кнопки мыши 0x{value:02x}' for kind, value in heard]
        for kind, value in events:
            if kind == 'raw':
                session.note(f'неизвестный отчёт {value}')
        session.check(expected in heard, 'пришло: ' + (', '.join(dict.fromkeys(names)) or 'ничего'))
    return session.test(name, title, action, question)


def button_mode(session):
    """Onboard mappings only work outside of the driver mode"""
    if session.backup['device_mode'] == 3:
        session.write(naga.Command(0x00, 0x04, bytes(2)), 'обычный режим вместо режима драйвера')


def stage_bind(session):
    if not session.allow_buttons([(session.button, naga.NORMAL)]):
        session.skip('bind', STAGES['bind'], 'старый бинд нельзя было бы вернуть')
        return
    button_mode(session)
    press_test(session, 'bind-key', f'Кнопка 0x{session.button:02x} -> клавиша J', 'Нажми эту боковую кнопку', 'Нажатие сработало как J, а не как раньше?',
               [(session.button, naga.NORMAL, naga.key_function(KEY_J))], None, ('key', KEY_J))
    press_test(session, 'bind-mouse', f'Кнопка 0x{session.button:02x} -> левый клик (пакет из дампа)', 'Нажми эту боковую кнопку', 'Сработал левый клик?',
               [(session.button, naga.NORMAL, naga.mouse_function(1))], None, ('button', 1))

    def scroll_mode():
        all_modes(session)
        function = naga.scroll_mode_function()
        session.write(naga.set_button(session.button, function, naga.NORMAL, session.onboard_profile), f'0x{session.button:02x}: {describe(function)}')
        events = session.collect('Нажми эту боковую кнопку 2 раза', ('press', session.button, None),
                                 lambda events: sum(kind == 'stage' for kind, _ in events) >= 2)
        seen = [naga.PROFILE_NAMES.get(value[1], str(value[1])) for kind, value in events if kind == 'stage']
        session.check(seen, 'режимы по нажатиям: ' + (' -> '.join(seen) or 'событий нет'))
    if session.backup['profiles']:
        session.test('bind-scroll', f'Кнопка 0x{session.button:02x} -> режимы колеса по кругу', scroll_mode, 'Режим колеса переключился боковой кнопкой?')


def stage_hypershift(session):
    if not session.allow_buttons([(button, layer) for button in (session.button, session.shift_button) for layer in (naga.NORMAL, naga.HYPERSHIFT)]):
        session.skip('hypershift', STAGES['hypershift'], 'старые бинды нельзя было бы вернуть')
        return
    button_mode(session)
    session.terminal.print()
    session.terminal.print(f'Дальше: 0x{session.shift_button:02x} - кнопка Hypershift, 0x{session.button:02x} - J, с Hypershift - K')
    setup = [(session.button, naga.NORMAL, naga.key_function(KEY_J)),
             (session.button, naga.HYPERSHIFT, naga.key_function(KEY_K)),
             (session.shift_button, naga.NORMAL, naga.hypershift_function())]
    press_test(session, 'hypershift-off', 'Без Hypershift - обычный слой', f'Нажми только 0x{session.button:02x}', 'Пришла J?', setup, None, ('key', KEY_J))
    status = press_test(session, 'hypershift-on', 'С Hypershift - второй слой', f'Зажми 0x{session.shift_button:02x} и нажми 0x{session.button:02x}', 'Пришла K?',
                        [], session.shift_button, ('key', KEY_K))
    if status == 'FAIL':
        press_test(session, 'hypershift-both', 'Кнопка Hypershift в обоих слоях', f'Зажми 0x{session.shift_button:02x} и нажми 0x{session.button:02x}', 'Теперь пришла K?',
                   [(session.shift_button, naga.HYPERSHIFT, naga.hypershift_function())], session.shift_button, ('key', KEY_K))
    press_test(session, 'hypershift-released', 'Hypershift отпущен', f'Отпусти всё и нажми только 0x{session.button:02x}', 'Снова J?', [], None, ('key', KEY_J))


def stage_driver(session):
    title = STAGES['driver']
    mouse = session.mouse
    if not mouse.has_attribute('hyperscroll_profile'):
        session.skip('driver', title, 'файлов hyperscroll_* в sysfs нет (драйвер из этого репозитория не загружен)')
        return
    if not mouse.has_attribute('button_mapping'):
        session.skip('driver', title, 'загружен старый драйвер, без button_mapping')
        return
    read = mouse.read_attribute
    write = session.write_attribute

    def modes():
        write('hyperscroll_profile_enabled', '63')
        write('hyperscroll_profile', '1')
        write('hyperscroll_profile_enabled', '61')
        write('hyperscroll_profile', '3')
        session.check(session.read_stages(quiet=True) == (2, [1, 3, 4, 5, 6]), 'мышь: позиция 2 в списке без Distinct')
        session.check(read('hyperscroll_profile') == '3', 'драйвер читает профиль 3')
        write('hyperscroll_profile_enabled', '63')
        session.check(session.read_stages(quiet=True) == (3, [1, 2, 3, 4, 5, 6]), 'после включения Distinct активным остался Ultra-fine')
    session.test('driver-modes', 'Драйвер: режим 3 при выключенном режиме 2', modes, 'Сейчас мелкие частые шаги (Ultra-fine)?')

    def custom():
        image = naga.custom_image(8, 100)
        write('hyperscroll_custom_profile', image.hex())
        write('hyperscroll_custom_profile_save', '1')
        write('hyperscroll_profile', '6')
        problems = session.image_problems(image)
        session.check(not problems, 'мышь получила кривые' if not problems else f'не совпало: {", ".join(problems)}')
        session.check(bytes.fromhex(read('hyperscroll_custom_profile')) == image, 'драйвер вернул тот же профиль')
    if session.backup['image'] or session.force:
        session.test('driver-custom', 'Драйвер: Custom, 8 шагов', custom, 'Шаги крупные и тугие?')

    def buttons():
        mapping = naga.set_button(session.button, naga.key_function(KEY_K), naga.HYPERSHIFT, session.onboard_profile).arguments
        write('button_mapping', mapping.hex())
        session.check(read('button_mapping') == mapping.hex(), 'драйвер прочитал бинд обратно')
        session.check(session.read_button(session.button, naga.HYPERSHIFT, quiet=True) == mapping, 'бинд есть в мыши')
    if session.allow_buttons([(session.button, naga.HYPERSHIFT)]):
        session.test('driver-buttons', 'Драйвер: бинд в слое Hypershift', buttons)


def stage_pr2956(session):
    """The sysfs files of https://github.com/openrazer/openrazer/pull/2956, checked against the mouse itself"""
    read, write = session.mouse.read_attribute, session.write_attribute
    if not session.mouse.has_attribute('scroll_profiles_enabled'):
        session.skip('pr2956', STAGES['pr2956'], 'этот модуль не загружен')
        return

    def profiles():
        write('scroll_profiles_enabled', '63')
        wrong = []
        for profile in naga.PROFILE_NAMES:
            write('scroll_profile', str(profile))
            if session.read_stages(quiet=True)[0] != profile or read('scroll_profile') != str(profile):
                wrong.append(naga.PROFILE_NAMES[profile])
        session.check(not wrong, 'мышь включила все 6 режимов' if not wrong else f'не включились: {", ".join(wrong)}')
        write('scroll_profiles_enabled', '61')
        session.check(session.read_stages(quiet=True) == (5, [1, 3, 4, 5, 6]) and read('scroll_profiles_enabled') == '61', 'Distinct убран из списка')
        session.check_refused('scroll_profile', '2', 'включить выключенный режим')
        session.check_refused('scroll_profiles_enabled', '0', 'пустой список')
        write('scroll_profiles_enabled', '63')
        write('scroll_profile', '3')
    session.test('pr2956-profiles', 'PR #2956: режимы и список', profiles, 'Сейчас мелкие частые шаги (Ultra-fine)?')

    def pack(up, down, speed):
        return bytes((len(up), len(down), len(speed))) + b''.join(struct.pack('<2f', *point) for point in (*up, *down, *speed))

    def custom(image):
        def action():
            write('scroll_custom_profile', pack(*naga.parse_custom_image(image).curves))
            write('scroll_profile', '6')
            problems = session.image_problems(image)
            session.check(not problems, 'мышь получила кривую' if not problems else f'не совпало: {", ".join(problems)}')
        return action

    def refused():
        up, down, speed = naga.parse_custom_image(naga.custom_image(24, 50)).curves
        before = session.read_curve(session.read_head(quiet=True), quiet=True)
        session.check_refused('scroll_custom_profile', pack([(x, 0.21) for x, _ in up], down, speed), 'сила больше 0.2')
        session.check_refused('scroll_custom_profile', pack(up[::-1], down, speed), 'точки в обратном порядке')
        session.check_refused('scroll_custom_profile', pack([(x * 4, y) for x, y in up], down, speed), 'шаг больше 45 градусов')
        session.check_refused('scroll_custom_profile', pack(up, down, speed)[:-1], 'не хватает байта')
        session.check(session.read_curve(session.read_head(quiet=True), quiet=True) == before, 'кривая в мыши не изменилась')

    if session.backup['image'] or session.force:
        session.test('pr2956-long', 'PR #2956: длинная кривая, 14 точек', custom(naga.custom_image(46, 37, LONG_CURVE, samples=LONG_SAMPLES)))
        session.test('pr2956-custom', 'PR #2956: вверх натяжение 100, вниз 0', custom(naga.custom_image(24, (100, 0))),
                     'Туго крутится ОТ себя (вверх), а К себе (вниз) - свободно?')
        session.test('pr2956-refused', 'PR #2956: неправильные кривые', refused)

    def acceleration():
        before = read('scroll_acceleration')
        try:
            for value in ('1', '0'):
                session.mouse.write_attribute('scroll_acceleration', value)
                session.check(read('scroll_acceleration') == value, f'scroll_acceleration = {value}')
        finally:
            session.mouse.write_attribute('scroll_acceleration', before)
    session.test('pr2956-acceleration', 'PR #2956: ускорение прокрутки', acceleration)


def stage_pr2962(session):
    """The bindings of https://github.com/openrazer/openrazer/pull/2962, without the macros"""
    mouse, profile = session.mouse, session.onboard_profile
    if not mouse.has_attribute('button_action'):
        session.skip('pr2962', STAGES['pr2962'], 'этот модуль не загружен')
        return
    plate = session.terminal.choose('Какая боковая панель стоит, сколько на ней кнопок?', list(SIDE_PLATES))
    buttons = SIDE_PLATES[plate]

    def read(button, layer):
        mouse.write_attribute('button_action', bytes((profile, button, layer)))
        return mouse.read_attribute('button_action', binary=True)

    def side_plate():
        value, expected = mouse.read_attribute('side_plate'), {'2': '1', '12': '3', '6': '4'}[plate]
        session.check(value == expected, f'side_plate = {value} (ожидалось {expected})')
    session.test('pr2962-plate', f'PR #2962: драйвер узнаёт панель на {plate} кнопок', side_plate)

    def table():
        wrong = []
        for button in naga.BUTTONS.values():
            for layer in (naga.NORMAL, naga.HYPERSHIFT):
                action = read(button, layer)
                # Byte 2 isn't the requested layer
                if len(action) != 10 or action[:2] != bytes((profile, button)) or action[3:] != session.read_button(button, layer, quiet=True)[3:]:
                    wrong.append(f'0x{button:02x}/{layer}')
        session.check(not wrong, f'бинды {len(naga.BUTTONS)} кнопок в обоих слоях прочитаны верно' if not wrong else f'не совпали с мышью: {", ".join(wrong)}')
    session.test('pr2962-read', 'PR #2962: чтение биндов', table)

    def bind(button, layer, action):
        session.write_attribute('button_action', bytes((profile, button, layer)) + action)
        wanted = naga.Command(0x02, 0x0c, bytes((profile, button, layer)) + action.ljust(7, b'\0')).arguments
        if session.read_button(button, layer, quiet=True) != wanted:
            session.check(False, f'0x{button:02x}: в мыши другой бинд')

    def restore():
        with uninterrupted(session.terminal):
            failed = session.restore_buttons()
        session.check(not failed, 'старые бинды вернулись' if not failed else 'не вернулись бинды: ' + ', '.join(f'0x{button:02x}' for button in failed))

    def press():
        session.remember_buttons([(button, naga.NORMAL) for _, button in buttons])
        button_mode(session)
        wrong = []
        try:
            for _, button in buttons:
                bind(button, naga.NORMAL, bytes((0x02, 0x02, 0, CALIBRATION_KEYS[button])))
            for name, button in buttons:
                key = CALIBRATION_KEYS[button]
                events = session.collect(f'{name}: нажми один раз', ('press', button, None), lambda events: any(kind == 'key' for kind, _ in events), 60, 'не работает')
                keys = [value for kind, value in events if kind == 'key']
                if keys != [key]:
                    wrong.append(f'{name}: {", ".join(map(key_name, keys)) or "ничего"} вместо {key_name(key)}')
        finally:
            restore()
        session.check(not wrong, f'все кнопки панели ({len(buttons)}) печатают новую букву' if not wrong else '; '.join(wrong))
    session.test('pr2962-press', 'PR #2962: бинд каждой кнопки панели', press)

    def hypershift():
        (name, button), (held_name, held) = buttons[:2]
        session.remember_buttons([(button, naga.HYPERSHIFT), (button, naga.NORMAL), (held, naga.NORMAL)])
        button_mode(session)
        try:
            bind(button, naga.NORMAL, bytes((0x02, 0x02, 0, KEY_J)))
            bind(button, naga.HYPERSHIFT, bytes((0x02, 0x02, 0, KEY_K)))
            bind(held, naga.NORMAL, bytes((0x0c, 0x01, 0x01)))
            for prompt, hold, key in ((f'Держи «{held_name}» и нажми «{name}»', held, KEY_K), (f'Отпусти всё и нажми «{name}»', None, KEY_J)):
                events = session.collect(prompt, ('press', button, hold), lambda events: any(kind == 'key' for kind, _ in events))
                keys = [value for kind, value in events if kind == 'key']
                session.check(keys == [key], f'пришло: {", ".join(map(key_name, keys)) or "ничего"} (ожидалось {key_name(key)})')
        finally:
            restore()
    session.test('pr2962-hypershift', 'PR #2962: слой Hypershift', hypershift)


REQUIRES = {
    'modes': 'profiles', 'position': 'profiles', 'cycle': 'profiles', 'custom': 'image', 'direction': 'image', 'research': 'image',
    'calibrate': 'buttons', 'driver': 'profiles', 'pr2956': 'profiles', 'pr2962': 'buttons',
}


def run_stages(session, names):
    for name in names:
        session.terminal.print()
        session.terminal.print(f'=== {STAGES[name]} ===', 'head')
        needed = REQUIRES.get(name)
        if needed and not session.backup[needed] and not session.force:
            session.skip(name, STAGES[name], 'текущие настройки не прочитались и их нельзя было бы вернуть (--force - всё равно запустить)')
            continue
        try:
            globals()[f'stage_{name}'](session)
        except (DeviceError, OSError) as error:
            # Tests catch this themselves, this is about the commands between them
            session.terminal.print(f'  x {error}', 'bad')
            session.results.append({'name': name, 'title': f'{STAGES[name]}: этап прерван', 'status': 'FAIL', 'question': None, 'answer': None,
                                    'comment': str(error), 'checks': []})
        session.save_report()


def summary(session):
    terminal = session.terminal
    terminal.print()
    terminal.print('Итог', 'head')
    for result in session.results:
        line = f'  {result["status"]:4}  {result["title"]}'
        if result['status'] == 'INFO' and result['answer']:
            line += f' - ответ: {"да" if result["answer"] == "y" else "нет"}'
        if result['comment']:
            line += f' - {result["comment"]}'
        terminal.print(line, {'PASS': 'ok', 'FAIL': 'bad'}.get(result['status']))
        for check in result['checks']:
            if check['passed'] is False:
                terminal.print(f'          x {check["text"]}', 'bad')
    counts = {status: sum(result['status'] == status for result in session.results) for status in ('PASS', 'FAIL', 'INFO', 'SKIP')}
    terminal.print('  ' + ', '.join(f'{status}: {count}' for status, count in counts.items() if count))
    terminal.print(f'  Отчёт со всеми пакетами: {session.report_path}')
    return counts['FAIL']


def open_mouse(terminal, product_id):
    """Find the connection the mouse answers on"""
    if not sys.platform.startswith('linux'):
        sys.exit('Тест работает через hidraw, это есть только в Linux. Без мыши можно запустить --demo.')
    found = HidrawMouse.find()
    if product_id:
        found = {product: nodes for product, nodes in found.items() if product == product_id}
    if not found:
        sys.exit('Naga V2 Pro не найдена. Проверь: lsusb | grep -i 1532:00a')

    for product, nodes in sorted(found.items()):
        try:
            mouse = HidrawMouse(product, nodes)
        except PermissionError:
            sys.exit(f'Нет доступа к {nodes[0]}. Запусти через sudo.')
        try:
            response = mouse.transfer(naga.packet(0x1f, naga.get_position()))
        except (DeviceError, OSError) as error:
            terminal.print(f'{PRODUCT_IDS[product]} (1532:{product:04x}): {error}', 'bad')
            continue
        if response[0] in (1, 2):
            terminal.print(f'Мышь: {PRODUCT_IDS[product]} (1532:{product:04x}), {", ".join(nodes[interface] for interface in sorted(nodes))}')
            return mouse
        terminal.print(f'{PRODUCT_IDS[product]} (1532:{product:04x}): статус {STATUS.get(response[0], response[0])}', 'bad')
    return sys.exit('Мышь нашлась, но не отвечает. Включи её и пошевели, чтобы она проснулась.')


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--only', metavar='ЭТАПЫ', help='через запятую: ' + ', '.join(STAGES))
    parser.add_argument('--button', type=lambda text: int(text, 16), default=0x40, metavar='ID', help='кнопка для теста биндов (по умолчанию 0x40)')
    parser.add_argument('--shift-button', type=lambda text: int(text, 16), default=0x41, metavar='ID', help='кнопка Hypershift для теста (по умолчанию 0x41)')
    parser.add_argument('--pid', type=lambda text: int(text, 16), choices=PRODUCT_IDS, metavar='PID', help='00a7 - кабель, 00a8 - донгл')
    parser.add_argument('--restore', metavar='ФАЙЛ', help='вернуть настройки из отчёта прошлого запуска')
    parser.add_argument('--factory', metavar='ID', help='вернуть кнопкам заводские функции, номера через запятую, например 0x60,0x6d')
    parser.add_argument('--force', action='store_true', help='запускать этапы, даже если старые настройки не прочитались')
    parser.add_argument('--demo', action='store_true', help='эмулятор вместо мыши')
    parser.add_argument('--yes', action='store_true', help='отвечать "да" на всё, только вместе с --demo')
    arguments = parser.parse_args()
    if arguments.yes and not arguments.demo:
        parser.error('--yes работает только вместе с --demo')
    if arguments.button == arguments.shift_button or not all(1 <= button <= 0xff for button in (arguments.button, arguments.shift_button)):
        parser.error('--button и --shift-button должны быть разными и от 0x01 до 0xff')
    if arguments.button in (1, 2) or arguments.shift_button in (1, 2):
        parser.error('левую и правую кнопку мыши тест не переназначает')
    try:
        arguments.factory = [int(text, 16) for text in arguments.factory.split(',')] if arguments.factory else []
    except ValueError:
        parser.error('--factory: номера вида 0x41')
    unknown = [f'0x{button:02x}' for button in arguments.factory if factory_mapping(button, naga.NORMAL) is None]
    if unknown:
        parser.error(f'--factory: не знаю заводскую функцию кнопок {", ".join(unknown)}')
    arguments.stages = arguments.only.split(',') if arguments.only else [name for name in STAGES if name not in EXTRA_STAGES]
    for name in arguments.stages:
        if name not in STAGES:
            parser.error(f'нет этапа {name!r}, есть: {", ".join(STAGES)}')
    return arguments


def set_factory(session, buttons, layers=(naga.HYPERSHIFT, naga.NORMAL)):
    """Give buttons the functions a new mouse has"""
    onboard = session.command(naga.Command(0x05, 0x84, bytes(1)), 'активный профиль памяти', required=False)
    if onboard and 1 <= onboard[0] <= 5:
        session.onboard_profile = onboard[0]
    passed = True
    for button in buttons:
        for layer in layers:
            wanted = factory_mapping(button, layer, session.onboard_profile)
            before = session.read_button(button, layer, quiet=True)
            session.write(naga.Command(0x02, 0x0c, wanted), f'{"Hypershift" if layer else "обычный слой"}, было: {before[3:].hex(" ")}')
            passed &= session.check(session.read_button(button, layer, quiet=True) == wanted, f'0x{button:02x} {BUTTON_NAMES[button]}: {describe_mapping(wanted)}')
    return passed


def main():
    arguments = parse_arguments()
    terminal = Terminal(arguments.yes)

    if arguments.demo:
        terminal.print('ДЕМО: это эмулятор, результаты ничего не говорят о настоящей мыши', 'bad')
        mouse = DemoMouse()
    else:
        mouse = open_mouse(terminal, arguments.pid)
        if subprocess.run(['pgrep', '-f', 'openrazer-daemon'], stdout=subprocess.DEVNULL, check=False).returncode == 0:
            terminal.print('Работает openrazer-daemon. Лучше остановить его на время теста: systemctl --user stop openrazer-daemon', 'bad')

    session = Session(mouse, terminal, arguments.button, arguments.shift_button, arguments.force)

    if arguments.restore:
        with open(arguments.restore, encoding='utf-8') as file:
            report = json.load(file)
        if report.get('version', 1) < REPORT_VERSION:
            sys.exit('Этот отчёт от старой версии теста, бинд кнопки Hypershift в нём сохранён с ошибкой. '
                     'Для боковой кнопки используй --factory, например --factory 0x41')
        for index, mapping in enumerate(report['backup']['buttons']):
            profile, button, layer = bytes.fromhex(mapping)[:3]
            if is_leftover(bytes.fromhex(mapping)):
                terminal.print(f'В отчёте у 0x{button:02x} {BUTTON_NAMES[button]} буква от прошлой калибровки, поставлю заводскую функцию', 'bad')
                report['backup']['buttons'][index] = factory_mapping(button, layer, profile).hex()
        with uninterrupted(terminal):
            return 0 if session.restore(report['backup']) else 1

    if arguments.factory:
        return 0 if set_factory(session, arguments.factory) else 1

    def stop(*_):
        raise KeyboardInterrupt
    # A closed terminal has to restore the settings, too
    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGTERM, stop)

    restored = True
    try:
        session.make_backup()
        run_stages(session, arguments.stages)
    except (Quit, KeyboardInterrupt):
        terminal.print()
        terminal.print('Останавливаюсь')
    finally:
        if session.changed:
            with uninterrupted(terminal):
                restored = session.restore()
        session.save_report()
    failed = summary(session)
    if not restored:
        terminal.print(f'  Настройки вернулись не полностью. Повторить: --restore {session.report_path}', 'bad')
    return 1 if failed or not restored else 0


if __name__ == '__main__':
    sys.exit(main())

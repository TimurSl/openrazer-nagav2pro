# SPDX-License-Identifier: GPL-2.0-or-later

"""
Protocol of the Razer Naga V2 Pro HyperScroll Pro wheel and button mappings

This module only builds and parses bytes, it doesn't talk to the device and has
no dependencies. The commands which write come from Synapse USB captures. What
the mouse answers when settings are read was tested on firmware 1.03:

- 0x15/0x84 returns as many curve points as the request asks for, but only of the
  first curve. It ignores the curve number and has zeros behind the first curve.
- 0x15/0x83 always returns half a step as the peak of a flat curve.
- 0x15/0x89 returns the settings Synapse saved, not the ones written last.
- 0x02/0x8C returns the function of the requested layer, but byte 2 is the layer
  which was written last.

Custom wheel feel
-----------------
Each scroll direction has a force curve which spans one wheel step:

    angle = 360 / steps * x / 100             (degrees)
    force = FORCE_MAX * tension / 100 * y / 100

x and y are percentages on the curve drawn in Synapse. Five control points
describe it as two quadratic Bezier segments, P0-P1-P2 and P2-P3-P4. The first
curve is for scrolling up (away from the user), the second one for down.
"""
import struct
from typing import NamedTuple, Sequence

# HyperScroll profiles, in the default order of the scroll mode button
STANDARD, DISTINCT, ULTRA_FINE, ADAPTIVE, SMOOTH, CUSTOM = range(1, 7)
PROFILE_NAMES = {
    STANDARD: 'Standard',
    DISTINCT: 'Distinct',
    ULTRA_FINE: 'Ultra-fine',
    ADAPTIVE: 'Adaptive',
    SMOOTH: 'Smooth',
    CUSTOM: 'Custom',
}

STEPS_MIN, STEPS_MAX = 8, 96
FORCE_MAX = 0.2

BLOCK_SIZE = 80
POINTS_PER_BLOCK = 8
POINTS_MAX = 2 * POINTS_PER_BLOCK

# Commands of the seven blocks which make up a custom profile image
IMAGE_COMMANDS = (0x09, 0x03, 0x04, 0x04, 0x04, 0x04, 0x04)
IMAGE_SIZE = BLOCK_SIZE * len(IMAGE_COMMANDS)

# What has to be sent to read each block (command | 0x80)
IMAGE_SELECTORS = (
    b'\x01',
    b'\x01\x06\x01',
    b'\x01\x06\x01\x00\x00',
    b'\x01\x06\x01\x00\x08',
    b'\x01\x06\x02\x00\x00',
    b'\x01\x06\x02\x00\x08',
    b'\x01\x06\x03\x00\x00',
)

# Layers of a button mapping
NORMAL, HYPERSHIFT = 0, 1

# Function classes of a button mapping, seen on a Naga V2 Pro
FUNCTION_DISABLED = 0x00
FUNCTION_MOUSE = 0x01
FUNCTION_KEYBOARD = 0x02
FUNCTION_HYPERSHIFT = 0x0C
FUNCTION_SCROLL_MODE = 0x12

# Button IDs. All but left, right, back, forward and the wheel directions were
# found by pressing the buttons of a real mouse.
BUTTONS = {
    'left': 0x01,
    'right': 0x02,
    'wheel-click': 0x03,
    'back': 0x04,
    'forward': 0x05,
    'wheel-up': 0x09,
    'wheel-down': 0x0a,
    'profile': 0x0e,
    'tilt-left': 0x34,
    'tilt-right': 0x35,
    'dpi': 0x60,
    'scroll-mode': 0x6d,
    **{f'side12-{number}': 0x3f + number for number in range(1, 13)},
    **{f'side6-{number}': 0x4f + number for number in range(1, 7)},
}

# The 12-button side plate and its factory keys
SIDE_BUTTONS = range(0x40, 0x4c)
SIDE_BUTTON_KEYS = (0x1E, 0x1F, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x2D, 0x2E)

Point = tuple[float, float]
Curve = Sequence[Point]

# The curve Synapse starts with, and a constant force
CURVE_DEFAULT: Curve = ((0, 95), (15, 99), (50, 100), (78, 99), (100, 95))
CURVE_FLAT: Curve = ((0, 95), (25, 95), (50, 95), (75, 95), (100, 95))

# Force multiplier over the wheel speed. Synapse always sends this one, so the
# meaning of the x axis (degrees per second?) is a guess.
SPEED_CURVE_DEFAULT: Curve = ((-720, 1), (0, 1), (720, 1))


class Command(NamedTuple):
    """One report: command class, command ID and the arguments"""
    command_class: int
    command_id: int
    arguments: bytes


class ButtonFunction(NamedTuple):
    """What a button does: function class and up to five data bytes"""
    function: int
    data: bytes


class CustomProfile(NamedTuple):
    """Parsed custom profile image. Curves are (angle or speed, force) points."""
    steps: tuple[int, int]
    tension: tuple[int, int]
    control_points: tuple[Curve, Curve]
    curves: tuple[Curve, Curve, Curve]


def packet(transaction_id: int, command: Command) -> bytes:
    """
    Build the 90-byte feature report of a command
    """
    arguments = command.arguments
    if len(arguments) > BLOCK_SIZE:
        raise ValueError("a report has at most 80 argument bytes")

    report = bytearray(90)
    report[1] = transaction_id
    report[5] = len(arguments)
    report[6] = command.command_class
    report[7] = command.command_id
    report[8:8 + len(arguments)] = arguments
    for byte in report[2:88]:
        report[88] ^= byte
    return bytes(report)


# HyperScroll stages

def get_position() -> Command:
    """
    Read the position of the active stage in the enabled stage list
    """
    return Command(0x15, 0x80, b'\x01\x00')


def set_position(position: int) -> Command:
    """
    Activate a stage by its 1-based position in the enabled stage list

    This is not the profile ID as soon as a stage in front of it is disabled.
    """
    return Command(0x15, 0x00, bytes((0x01, position)))


def get_stages(position: int = 0) -> Command:
    """
    Read the enabled stage list
    """
    return Command(0x15, 0x87, bytes((0x01, position)).ljust(9, b'\0'))


def set_stages(profiles: Sequence[int], position: int = 1) -> Command:
    """
    Set the stages the scroll mode button cycles through and activate one
    """
    if not profiles or len(set(profiles)) != len(profiles) or not set(profiles) <= set(PROFILE_NAMES):
        raise ValueError("profiles have to be unique and between 1 and 6")
    if not 1 <= position <= len(profiles):
        raise ValueError("position has to be inside of the profile list")

    arguments = bytes((0x01, position, len(profiles))) + bytes(0x80 | profile for profile in profiles)
    return Command(0x15, 0x07, arguments.ljust(9, b'\0'))


def parse_stages(arguments: bytes) -> list[int]:
    """
    Get the profiles out of the answer to get_stages()
    """
    count = arguments[2]
    profiles = [byte & 0x7f for byte in arguments[3:3 + count]]
    if not 1 <= count <= 6 or len(set(profiles)) != count or not set(profiles) <= set(PROFILE_NAMES):
        raise ValueError("unexpected stage list: " + arguments.hex(' '))
    return profiles


# Custom wheel feel

def mirror(curve: Curve) -> Curve:
    """
    Get the curve Synapse uses for the other direction while both are linked
    """
    return tuple((100 - x, y) for x, y in reversed(curve))


def _bezier(curve: Curve, index: int) -> Point:
    """
    Get one of the 101 samples (0-100) Synapse takes from the control points
    """
    first, step = (0, index) if index <= 50 else (2, index - 50)
    start, control, end = curve[first:first + 3]
    t = step / 50
    return ((1 - t) ** 2 * start[0] + 2 * t * (1 - t) * control[0] + t * t * end[0],
            (1 - t) ** 2 * start[1] + 2 * t * (1 - t) * control[1] + t * t * end[1])


def _distance(point: Point, start: Point, end: Point) -> float:
    width, height = end[0] - start[0], end[1] - start[1]
    length = (width ** 2 + height ** 2) ** 0.5
    if length == 0:
        return float(((point[0] - start[0]) ** 2 + (point[1] - start[1]) ** 2) ** 0.5)
    return float(abs(height * (point[0] - start[0]) - width * (point[1] - start[1])) / length)


def sample_curve(curve: Curve, tolerance: float = 0.25) -> list[int]:
    """
    Choose the samples to send: as few as possible, 16 at most

    Synapse sends the same samples but thins them out differently.
    """
    samples = [_bezier(curve, index) for index in range(101)]
    chosen = [0, 100]
    while len(chosen) < POINTS_MAX:
        error, worst = max((_distance(samples[index], samples[left], samples[right]), index)
                           for left, right in zip(chosen, chosen[1:])
                           for index in range(left, right + 1))
        if error <= tolerance:
            break
        chosen = sorted(chosen + [worst])
    return chosen


def force_curve(curve: Curve, steps: int, tension: int, samples: Sequence[int] | None = None) -> list[Point]:
    """
    Convert control points to the (degrees, force) points the wheel uses
    """
    if samples is None:
        samples = sample_curve(curve)
    points = (_bezier(curve, index) for index in samples)
    return [(360 / steps * x / 100, FORCE_MAX * tension / 100 * y / 100) for x, y in points]


def _curve_block(number: int, offset: int, points: Curve) -> bytes:
    if not points:
        return bytes(BLOCK_SIZE)
    block = struct.pack('>BBBHH', 0x01, CUSTOM, number, offset, len(points))
    block += b''.join(struct.pack('<2f', *point) for point in points)
    return block.ljust(BLOCK_SIZE, b'\0')


def _peak(curve: Curve, samples: Sequence[int]) -> int:
    return max(samples, key=lambda index: _bezier(curve, index)[1])


def custom_image(steps: int | tuple[int, int], tension: int | tuple[int, int], curve: Curve = CURVE_DEFAULT,
                 other_curve: Curve | None = None, speed_curve: Curve = SPEED_CURVE_DEFAULT,
                 samples: tuple[Sequence[int], Sequence[int]] | None = None) -> bytes:
    """
    Build the 560-byte custom profile image

    :param steps: Steps per wheel revolution (8-96), a tuple sets up and down
    :param tension: Scroll tension (0-100), a tuple sets up and down
    :param curve: Five control points (x, y) in percent
    :param other_curve: Control points for scrolling down, mirrored if not given
    :param speed_curve: Up to eight points of the speed curve
    :param samples: Curve samples to use, chosen automatically if not given
    """
    steps_pair = (steps, steps) if isinstance(steps, int) else steps
    tension_pair = (tension, tension) if isinstance(tension, int) else tension
    controls = (curve, mirror(curve) if other_curve is None else other_curve)

    if any(not STEPS_MIN <= value <= STEPS_MAX for value in steps_pair):
        raise ValueError("steps have to be between 8 and 96")
    if any(not 0 <= value <= 100 for value in tension_pair):
        raise ValueError("tension has to be between 0 and 100")
    for control in controls:
        if len(control) != 5 or any(not 0 <= value <= 100 or value != int(value) for point in control for value in point):
            raise ValueError("a curve needs five points with whole percentages")
    if not 1 <= len(speed_curve) <= POINTS_PER_BLOCK:
        raise ValueError("the speed curve has one to eight points")

    if samples is None:
        samples = (sample_curve(controls[0]), sample_curve(controls[1]))
    forces = [force_curve(controls[index], steps_pair[index], tension_pair[index], samples[index]) for index in (0, 1)]
    if any(not 1 <= len(force) <= POINTS_MAX for force in forces):
        raise ValueError("a force curve has one to sixteen points")

    # The positions of the sliders and curve handles, for Synapse to show
    settings = bytes((0x01, 0x28, CUSTOM, 0x01, 0x01, steps_pair[0], tension_pair[0], steps_pair[1], tension_pair[1]))
    for control in controls:
        settings += bytes(int(value) for point in control for value in point) + b'\xff\xff'

    peaks = [360 / steps_pair[index] * _bezier(controls[index], _peak(controls[index], samples[index]))[0] / 100 for index in (0, 1)]
    header = bytes((0x01, CUSTOM, 0x01, 0x01)) + struct.pack('<4f', 0, peaks[0], 0, peaks[1])
    header += struct.pack('>3H', len(forces[0]), len(forces[1]), len(speed_curve))

    image = settings.ljust(BLOCK_SIZE, b'\0') + header.ljust(BLOCK_SIZE, b'\0')
    for number, force in enumerate(forces, start=1):
        image += _curve_block(number, 0, force[:POINTS_PER_BLOCK])
        image += _curve_block(number, POINTS_PER_BLOCK, force[POINTS_PER_BLOCK:])
    return image + _curve_block(3, 0, speed_curve)


def _point_counts(image: bytes) -> tuple[int, int, int]:
    first, second, third = struct.unpack_from('>3H', image, BLOCK_SIZE + 20)
    return int(first), int(second), int(third)


def used_blocks(image: bytes) -> list[int]:
    """
    Get the indexes of the image blocks which have to be sent

    The continuation of a curve is left out if the curve has up to eight points.
    """
    counts = _point_counts(image)
    unused = {index for index, count in ((3, counts[0]), (5, counts[1])) if count <= POINTS_PER_BLOCK}
    return [index for index in range(len(IMAGE_COMMANDS)) if index not in unused]


def image_commands(image: bytes) -> list[Command]:
    """
    Get the commands which write a custom profile image, in this order

    The wheel applies the profile when it gets the last one.
    """
    if len(image) != IMAGE_SIZE:
        raise ValueError("a custom profile image has to be 560 bytes")
    return [Command(0x15, IMAGE_COMMANDS[index], image[index * BLOCK_SIZE:(index + 1) * BLOCK_SIZE])
            for index in used_blocks(image)]


def block_points(image: bytes, index: int) -> int:
    """
    Get how many points a curve block has according to the header of the image
    """
    first = {2: (0, 0), 3: (0, 8), 4: (1, 0), 5: (1, 8), 6: (2, 0)}
    if index not in first:
        return 0
    number, offset = first[index]
    return max(0, min(POINTS_PER_BLOCK, _point_counts(image)[number] - offset))


def read_block(index: int, points: int = 0) -> Command:
    """
    Read one of the seven blocks of a custom profile image

    :param index: Index of the block
    :param points: Number of points to ask for, only used by the curve blocks
    """
    selector = IMAGE_SELECTORS[index]
    if IMAGE_COMMANDS[index] == 0x04:
        selector += struct.pack('>H', points)
    return Command(0x15, 0x80 | IMAGE_COMMANDS[index], selector.ljust(BLOCK_SIZE, b'\0'))


def parse_settings(block: bytes) -> tuple[tuple[int, int], tuple[int, int], tuple[Curve, Curve]]:
    """
    Get steps, tension and control points out of the first block of an image
    """
    if len(block) < BLOCK_SIZE or block[2] != CUSTOM:
        raise ValueError("not a custom profile image")

    controls: list[Curve] = []
    position = 9
    for _ in range(2):
        points: list[Point] = []
        while block[position] != 0xff:
            points.append((block[position], block[position + 1]))
            position += 2
            if position + 1 >= BLOCK_SIZE:
                raise ValueError("unterminated curve in the custom profile image")
        controls.append(points)
        position += 2

    return (block[5], block[7]), (block[6], block[8]), (controls[0], controls[1])


def image_from_settings(block: bytes) -> bytes:
    """
    Rebuild a custom profile image from its first block

    The force curves have the same shape, but other samples than the ones
    Synapse chose.
    """
    steps, tension, controls = parse_settings(block)
    return custom_image(steps, tension, controls[0], controls[1])


def parse_points(block: bytes) -> list[Point]:
    """
    Get the points out of a curve block
    """
    count = struct.unpack_from('>H', block, 5)[0]
    if count > POINTS_PER_BLOCK:
        raise ValueError("a curve block has at most eight points")
    return [struct.unpack_from('<2f', block, 7 + 8 * index) for index in range(count)]


def image_from_curves(settings: bytes, curve: Curve, other_curve: Curve, speed_curve: Curve = SPEED_CURVE_DEFAULT) -> bytes:
    """
    Build a custom profile image from (degrees, force) points

    :param settings: First block of the image, Synapse shows it
    """
    header = bytes((0x01, CUSTOM, 0x01, 0x01))
    for points in (curve, other_curve):
        header += struct.pack('<2f', 0, max(points, key=lambda point: point[1])[0])
    header += struct.pack('>3H', len(curve), len(other_curve), len(speed_curve))

    image = settings[:BLOCK_SIZE] + header.ljust(BLOCK_SIZE, b'\0')
    for number, points in ((1, curve), (2, other_curve)):
        image += _curve_block(number, 0, points[:POINTS_PER_BLOCK])
        image += _curve_block(number, POINTS_PER_BLOCK, points[POINTS_PER_BLOCK:])
    return image + _curve_block(3, 0, speed_curve)


def settings_fit(settings: bytes, curve: Curve) -> bool:
    """
    Check if the settings Synapse saved belong to the first curve in use

    :param settings: First block of a custom profile image
    :param curve: The first force curve as (degrees, force) points
    """
    steps, tension, controls = parse_settings(settings)
    if not all(STEPS_MIN <= value <= STEPS_MAX for value in steps):
        return False
    expected = force_curve(controls[0], steps[0], tension[0])
    return (abs(expected[-1][0] - curve[-1][0]) < 0.001
            and abs(max(force for _, force in expected) - max(force for _, force in curve)) < 0.001)


def second_curve(settings: bytes, curve: Curve) -> list[Point]:
    """
    Get the force curve for scrolling down, which the mouse doesn't tell

    It comes from the Synapse settings if they fit to the first curve. Otherwise
    it is the first curve mirrored, like Synapse does while both are linked.

    :param settings: First block of a custom profile image
    :param curve: The first force curve as (degrees, force) points
    """
    if settings_fit(settings, curve):
        steps, tension, controls = parse_settings(settings)
        return force_curve(controls[1], steps[1], tension[1])
    return [(curve[-1][0] - angle, force) for angle, force in reversed(curve)]


def complete_image(image: bytes) -> bytes:
    """
    Replace the second curve of an image from the driver if it is missing

    The mouse answers with the first curve again when the driver asks for the
    second one.
    """
    first, second = ([point for index in blocks for point in parse_points(image[index * BLOCK_SIZE:(index + 1) * BLOCK_SIZE])]
                     for blocks in ((2, 3), (4, 5)))
    if not first or first[-1][0] <= 0 or second != first:
        return image
    return image_from_curves(image, first, second_curve(image, first))


def parse_custom_image(image: bytes) -> CustomProfile:
    """
    Parse a custom profile image and check that it is consistent
    """
    if len(image) != IMAGE_SIZE:
        raise ValueError("a custom profile image has to be 560 bytes")
    steps, tension, controls = parse_settings(image)
    if image[BLOCK_SIZE:BLOCK_SIZE + 2] != bytes((0x01, CUSTOM)):
        raise ValueError("not a custom profile image")

    counts = _point_counts(image)
    curves: list[Curve] = []
    for number, blocks in ((1, (2, 3)), (2, (4, 5)), (3, (6,))):
        points: list[Point] = []
        for index in blocks:
            if index not in used_blocks(image):
                continue
            block = image[index * BLOCK_SIZE:(index + 1) * BLOCK_SIZE]
            offset, count = struct.unpack_from('>HH', block, 3)
            if block[:3] != bytes((0x01, CUSTOM, number)) or offset != len(points) or not 1 <= count <= POINTS_PER_BLOCK:
                raise ValueError(f"unexpected curve block {index} in the custom profile image")
            points += [struct.unpack_from('<2f', block, 7 + 8 * point) for point in range(count)]
        if len(points) != counts[number - 1]:
            raise ValueError(f"curve {number} has a wrong number of points")
        # An answer without data must not pass as a curve
        if number < 3 and not 360 / STEPS_MAX - 0.01 <= points[-1][0] <= 360 / STEPS_MIN + 0.01:
            raise ValueError(f"curve {number} doesn't span one step")
        if number == 3 and any(left[0] >= right[0] for left, right in zip(points, points[1:])):
            raise ValueError("the speed curve isn't one")
        curves.append(points)

    return CustomProfile(steps, tension, controls, (curves[0], curves[1], curves[2]))


def with_tension(image: bytes, tension: int) -> bytes:
    """
    Get a custom profile image with the same steps and curves but another tension

    The shape of the curves comes from the Synapse settings in the first block.
    If they are out of date, the steps are kept and the default curve is used.
    """
    steps, _, controls = parse_settings(image)
    last = 3 if _point_counts(image)[0] > POINTS_PER_BLOCK else 2
    points = parse_points(image[last * BLOCK_SIZE:(last + 1) * BLOCK_SIZE])
    if points and points[-1][0] > 0:
        current = round(360 / points[-1][0])
        if current != steps[0]:
            return custom_image(current, tension)
    return custom_image(steps, (tension, tension), controls[0], controls[1])


# Button mappings

def button_id(name: str) -> int:
    """
    Get a button ID by its name in BUTTONS or as a hexadecimal number
    """
    if name in BUTTONS:
        return BUTTONS[name]
    try:
        return int(name, 16)
    except ValueError:
        raise ValueError(f"unknown button {name}, use a hexadecimal ID or one of: {', '.join(BUTTONS)}") from None


def mouse_function(button: int) -> ButtonFunction:
    """
    Click a mouse button: 1 = left, 2 = right, 3 = middle
    """
    return ButtonFunction(FUNCTION_MOUSE, bytes((button,)))


def key_function(key: int, modifiers: int = 0) -> ButtonFunction:
    """
    Press a key by its USB HID usage ID, with modifiers as in a keyboard report
    """
    return ButtonFunction(FUNCTION_KEYBOARD, bytes((modifiers, key)))


def hypershift_function() -> ButtonFunction:
    """
    Switch to the Hypershift layer while the button is held
    """
    return ButtonFunction(FUNCTION_HYPERSHIFT, b'\x01')


def scroll_mode_function() -> ButtonFunction:
    """
    Go to the next HyperScroll stage, what the button below the wheel (0x6d) does
    """
    return ButtonFunction(FUNCTION_SCROLL_MODE, b'\x04')


def set_button(button: int, function: ButtonFunction, layer: int = NORMAL, profile: int = 1) -> Command:
    """
    Set the function of a button in an onboard profile
    """
    if len(function.data) > 5:
        raise ValueError("a button function has at most five data bytes")
    arguments = bytes((profile, button, layer, function.function, len(function.data))) + function.data
    return Command(0x02, 0x0c, arguments.ljust(10, b'\0'))


def get_button(button: int, layer: int = NORMAL, profile: int = 1) -> Command:
    """
    Read the function of a button in an onboard profile
    """
    return Command(0x02, 0x8c, bytes((profile, button, layer)).ljust(10, b'\0'))


def parse_button(arguments: bytes) -> ButtonFunction:
    """
    Get the function out of the answer to get_button()

    Don't take the layer from the answer, it is the one written last.
    """
    if len(arguments) < 10 or arguments[4] > 5:
        raise ValueError("unexpected button mapping: " + arguments.hex(' '))
    return ButtonFunction(arguments[3], bytes(arguments[5:5 + arguments[4]]))

#!/usr/bin/python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Checks the Naga V2 Pro protocol module without a device.
- Builds the same packets as Synapse in the USB captures.
- Runs scripts/naga_v2_pro_test.py against its emulated mouse.
"""
import contextlib
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest

repo_root = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(1, os.path.join(repo_root, "pylib"))

from openrazer import naga_v2_pro as naga

# (bytes 0-87 without the zeros at the end, checksum)
CAPTURED_24_STEPS = [
    ('00180000005015090128060101182b182b005f0f5f1a5f1a5f645fffff005f4a5f4a5f555f645fffff', '39'),
    ('00190000005015030106010100000000000000000000000000000000000200020003', '42'),
    ('001a00000050150401060100000002000000005452a73d000070415452a73d', '74'),
    ('001b00000050150401060200000002000000005452a73d000070415452a73d', '77'),
    ('001c00000050150401060300000003000034c40000803f000000000000803f000034440000803f', '79'),
]
CAPTURED_LONG_CURVE = [
    ('001400000050150901280601012e252e250033114c324c49356435ffff00351b35324c534c6433ffff', '73'),
    ('001500000050150301060101000000004e6f7a40000000004e6f7a40000e000e0003', '42'),
    ('0016000000501504010601000000080000000042951a3d42b7ac3e98ad2b3df0c6463f36dd3c3d8ce1a13f66144b3d0da8e63f2953563d'
     'a2791e40098a5f3da4b94d40b3df643d4e6f7a40ea5b663d', '74'),
    ('001700000050150401060100080006e5e78f40d4d5513d701ba3407fe1403d47d2b640ea7e333deb9ccd403db4283dbd0de540076e223d'
     '4e6ffa4027a5203d', '7a'),
    ('0018000000501504010602000000080000000027a5203d3f24403f63e7223d8a8bbd3f17ae293d20360c4044f9343dfc82334011ce423d'
     '3ec959409e34543d4e6f7a40ea5b663d35a396404f6b643d', 'a0'),
    ('0019000000501504010602000800068f01ae407e995e3db752c34077e6543de54ad440123b493df9b0e34040973a3ddaa3ef4098ad2b3d'
     '4e6ffa4042951a3d', 'f2'),
    ('001a00000050150401060300000003000034c40000803f000000000000803f000034440000803f', '79'),
]
LONG_CURVE = ((0, 51), (17, 76), (50, 76), (73, 53), (100, 53))
LONG_SAMPLES = ((0, 6, 13, 20, 27, 35, 43, 50, 58, 66, 74, 83, 92, 100), (0, 9, 18, 27, 35, 43, 50, 58, 66, 74, 81, 88, 94, 100))


class TestNagaV2Pro(unittest.TestCase):
    def assert_captured(self, commands, captured):
        self.assertEqual(len(commands), len(captured))
        for command, (start, checksum) in zip(commands, captured):
            packet = naga.packet(int(start[2:4], 16), command)
            self.assertEqual(packet.hex(), start.ljust(176, '0') + checksum + '00')

    def test_custom_flat(self):
        curve = ((0, 95), (15, 95), (26, 95), (26, 95), (100, 95))
        self.assert_captured(naga.image_commands(naga.custom_image(24, 43, curve)), CAPTURED_24_STEPS)

    def test_custom_long(self):
        image = naga.custom_image(46, 37, LONG_CURVE, samples=LONG_SAMPLES)
        self.assert_captured(naga.image_commands(image), CAPTURED_LONG_CURVE)

    def test_short_commands(self):
        self.assert_captured([naga.set_position(1)], [('001e0000000215000101', '17')])
        self.assert_captured([naga.set_stages([1, 2, 3, 4, 5, 6], 2)], [('000c000000091507010206818283848586', '19')])
        self.assert_captured([naga.set_button(0x40, naga.mouse_function(1))], [('00100000000a020c014000010101', '44')])
        self.assert_captured([naga.set_button(0x40, naga.mouse_function(1), naga.HYPERSHIFT)], [('00110000000a020c014001010101', '45')])

    def test_images_round_trip(self):
        for steps in (8, 24, 46, 96):
            for tension in (0, 1, 43, 100):
                for curve in (naga.CURVE_DEFAULT, naga.CURVE_FLAT, LONG_CURVE, ((0, 0), (0, 100), (0, 0), (100, 100), (100, 0))):
                    profile = naga.parse_custom_image(naga.custom_image(steps, tension, curve))
                    self.assertEqual(profile.steps, (steps, steps))
                    self.assertEqual(profile.tension, (tension, tension))
                    self.assertEqual(tuple(profile.control_points[0]), curve)
                    for points in profile.curves[:2]:
                        self.assertAlmostEqual(points[-1][0], 360 / steps, places=4)
                        self.assertTrue(all(0 <= force <= naga.FORCE_MAX + 1e-6 for _, force in points))

    def test_tension(self):
        image = naga.with_tension(naga.custom_image((24, 46), (43, 10), LONG_CURVE), 100)
        profile = naga.parse_custom_image(image)
        self.assertEqual((profile.steps, profile.tension), ((24, 46), (100, 100)))
        self.assertAlmostEqual(max(force for _, force in profile.curves[0]), 0.2 * 0.76, places=5)

    def test_rebuild_from_settings(self):
        image = naga.custom_image((24, 46), (43, 10), LONG_CURVE)
        self.assertEqual(naga.image_from_settings(image[:naga.BLOCK_SIZE]), image)

    def test_empty_answer(self):
        # A curve without points must not pass as a profile to restore
        image = bytearray(naga.custom_image(24, 43))
        for index in (2, 4, 6):
            image[index * naga.BLOCK_SIZE + 7:(index + 1) * naga.BLOCK_SIZE] = bytes(naga.BLOCK_SIZE - 7)
        with self.assertRaises(ValueError):
            naga.parse_custom_image(bytes(image))
        self.assertEqual(naga.with_tension(bytes(image), 43), naga.custom_image(24, 43))

    def test_firmware_answers(self):
        # Read from a mouse with firmware 1.03: 16 steps, tension 55, flat curve
        settings = bytes.fromhex('012806010110371037005f0f5f1a5f1a5f645fffff005f4a5f4a5f555f645fffff').ljust(naga.BLOCK_SIZE, b'\0')
        curve = bytes.fromhex('01060100000002000000001904d63d0000b4411904d63d').ljust(naga.BLOCK_SIZE, b'\0')
        points = naga.parse_points(curve)
        image = naga.image_from_curves(settings, points, points)
        self.assertEqual(naga.parse_custom_image(image).curves[0], points)
        self.assertEqual(image, naga.custom_image(16, 55, ((0, 95), (15, 95), (26, 95), (26, 95), (100, 95))))

        # Asked for the speed curve, it answers with points of the force curves
        wrong = bytes.fromhex('01060300000003000000001904d63d0000b4411904d63d000000001904d63d').ljust(naga.BLOCK_SIZE, b'\0')
        with self.assertRaises(ValueError):
            naga.parse_custom_image(image[:6 * naga.BLOCK_SIZE] + wrong)

    def test_old_settings(self):
        # The settings block can be older than the curves, the steps in use win
        image = naga.custom_image(24, 43)[:naga.BLOCK_SIZE] + naga.custom_image(96, 20)[naga.BLOCK_SIZE:]
        self.assertEqual(naga.with_tension(image, 100), naga.custom_image(96, 100))

    def test_read_points(self):
        image = naga.custom_image(46, 37, LONG_CURVE, samples=LONG_SAMPLES)
        self.assertEqual([naga.block_points(image, index) for index in range(7)], [0, 0, 8, 6, 8, 6, 3])
        self.assertEqual(naga.read_block(3, 6).arguments[:7].hex(), '01060100080006')

    def test_missing_second_curve(self):
        def from_driver(image, settings=None):
            """The driver returns curve one twice if it doesn't know curve two"""
            block = naga.BLOCK_SIZE
            first = image[2 * block:4 * block]
            copy = b''.join(first[start:start + 2] + b'\x02' + first[start + 3:start + block] if first[start] else bytes(block) for start in (0, block))
            header = bytearray(image[block:2 * block])
            header[22:24] = header[20:22]
            return (settings or image[:block]) + bytes(header) + first + copy + image[6 * block:]

        for image in (naga.custom_image(24, 43), naga.custom_image((24, 46), (100, 0)), naga.custom_image(96, 20, LONG_CURVE)):
            # The settings fit, or the driver knew the curve
            completed = naga.complete_image(from_driver(image))
            self.assertEqual(naga.parse_custom_image(completed).curves, naga.parse_custom_image(image).curves)
            self.assertEqual(naga.complete_image(image), image)

        # The settings are older: mirror the curve
        curve = ((0, 95), (30, 97), (50, 100), (60, 90), (100, 80))
        image = naga.custom_image(24, 43, curve)
        completed = naga.complete_image(from_driver(image, naga.custom_image(16, 55)[:naga.BLOCK_SIZE]))
        first, second = naga.parse_custom_image(completed).curves[:2]
        self.assertEqual(first, naga.parse_custom_image(image).curves[0])
        self.assertEqual([force for _, force in second], [force for _, force in reversed(first)])
        self.assertEqual((second[0][0], second[-1][0]), (0, first[-1][0]))

        self.assertEqual(naga.complete_image(bytes(naga.IMAGE_SIZE)), bytes(naga.IMAGE_SIZE))

    def test_button_names(self):
        self.assertEqual([naga.button_id(name) for name in ('side12-1', 'side12-12', 'side6-1', 'side6-6', 'tilt-left', '0x6d')],
                         [0x40, 0x4b, 0x50, 0x55, 0x34, 0x6d])
        for name in ('side12-13', '', 'wheel'):
            with self.assertRaises(ValueError):
                naga.button_id(name)

    def test_invalid(self):
        for arguments in ((7, 50), (97, 50), (24, 101), (24, 50, ((0, 0), (100, 0)))):
            with self.assertRaises(ValueError):
                naga.custom_image(*arguments)
        for image in (bytes(560), b'\xff' * 560, bytes(10)):
            with self.assertRaises(ValueError):
                naga.parse_custom_image(image)
        with self.assertRaises(ValueError):
            naga.set_stages([1, 1])
        with self.assertRaises(ValueError):
            naga.set_stages([1, 2], 3)

    def test_interactive_script(self):
        script = os.path.join(repo_root, "scripts", "naga_v2_pro_test.py")
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, script, "--demo", "--yes"], cwd=directory, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_interrupted_calibration(self):
        # Don't take the temporary keys of a calibration for the user's functions
        spec = importlib.util.spec_from_file_location("naga_v2_pro_test", os.path.join(repo_root, "scripts", "naga_v2_pro_test.py"))
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        mouse = script.DemoMouse()
        factory = dict(mouse.map)
        for button, function in ((0x60, "0202001c000000"), (0x6d, "0202001d000000")):
            mouse.map[button, naga.NORMAL] = bytes.fromhex(function)
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            session = script.Session(mouse, script.Terminal(True), 0x40, 0x41)
            session.report_path = os.path.join(directory, "report.json")
            session.make_backup()
        self.assertEqual(mouse.map, factory)
        self.assertFalse(session.changed)


if __name__ == "__main__":
    unittest.main()

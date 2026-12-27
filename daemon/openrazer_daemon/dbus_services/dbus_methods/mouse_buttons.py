# SPDX-License-Identifier: GPL-2.0-or-later

from openrazer_daemon.dbus_services import endpoint


@endpoint('razer.device.buttons', 'setButtonMapping', in_sig='yyyyay')
def set_button_mapping(self, profile, button, layer, function, data):
    """
    Set the function of a button in the onboard memory

    :param profile: Onboard profile (1-5)
    :type profile: int

    :param button: Button ID
    :type button: int

    :param layer: 0 for the normal layer, 1 for the Hypershift layer
    :type layer: int

    :param function: Function class (e.g. 1 = mouse button, 2 = keyboard key)
    :type function: int

    :param data: Up to five bytes of function data
    :type data: list of int
    """
    self.logger.debug("DBus call set_button_mapping")

    if profile < 1 or profile > 5:
        raise ValueError("profile has to be between 1 and 5")
    if button < 1:
        raise ValueError("button must not be 0")
    if layer not in (0, 1):
        raise ValueError("layer has to be 0 or 1")
    if len(data) > 5:
        raise ValueError("data has to be at most 5 bytes")

    mapping = bytes([profile, button, layer, function, len(data)]) + bytes(int(byte) for byte in data)

    driver_path = self.get_driver_path('button_mapping')

    with open(driver_path, 'w') as driver_file:
        driver_file.write(mapping.ljust(10, b'\0').hex())


@endpoint('razer.device.buttons', 'getButtonMapping', in_sig='yyy', out_sig='ay')
def get_button_mapping(self, profile, button, layer):
    """
    Get the function of a button in the onboard memory

    :param profile: Onboard profile (1-5)
    :type profile: int

    :param button: Button ID
    :type button: int

    :param layer: 0 for the normal layer, 1 for the Hypershift layer
    :type layer: int

    :return: Function class followed by its data bytes
    :rtype: list of int
    """
    self.logger.debug("DBus call get_button_mapping")

    if profile < 1 or profile > 5:
        raise ValueError("profile has to be between 1 and 5")
    if button < 1:
        raise ValueError("button must not be 0")
    if layer not in (0, 1):
        raise ValueError("layer has to be 0 or 1")

    driver_path = self.get_driver_path('button_mapping')

    # Writing only profile, button and layer selects what is read back
    with open(driver_path, 'w') as driver_file:
        driver_file.write(bytes([profile, button, layer]).hex())

    with open(driver_path, 'r') as driver_file:
        mapping = bytes.fromhex(driver_file.read().strip())

    if len(mapping) != 10 or mapping[4] > 5:
        raise ValueError("unexpected button mapping from the driver")

    return [mapping[3]] + list(mapping[5:5 + mapping[4]])

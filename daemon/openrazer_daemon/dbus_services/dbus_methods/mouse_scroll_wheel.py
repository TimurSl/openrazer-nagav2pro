# SPDX-License-Identifier: GPL-2.0-or-later

from openrazer_daemon.dbus_services import endpoint


@endpoint('razer.device.scroll', 'setScrollMode', in_sig='y')
def set_scroll_mode(self, mode):
    """
    Set the device's scroll mode

    :param mode: The mode to set (0 = tactile, 1 = free spin)
    :type mode: int
    """
    self.logger.debug("DBus call set_scroll_mode")

    if mode not in (0, 1):
        raise ValueError("mode has to be 0 or 1")

    driver_path = self.get_driver_path('scroll_mode')

    with open(driver_path, 'w') as driver_file:
        driver_file.write(str(int(mode)))


@endpoint('razer.device.scroll', 'getScrollMode', out_sig='y')
def get_scroll_mode(self):
    """
    Get the device's current scroll mode

    :return: The device's current scroll mode (0 = tactile, 1 = free spin)
    :rtype: int
    """
    self.logger.debug("DBus call get_scroll_mode")

    driver_path = self.get_driver_path('scroll_mode')

    with open(driver_path, 'r') as driver_file:
        return int(driver_file.read().strip())


@endpoint('razer.device.scroll', 'setScrollAcceleration', in_sig='b')
def set_scroll_acceleration(self, enabled):
    """
    Set the device's scroll acceleration state

    :param enabled: true to enable acceleration, false to disable it
    :type enabled: bool
    """
    self.logger.debug("DBus call set_scroll_acceleration")

    driver_path = self.get_driver_path('scroll_acceleration')

    with open(driver_path, 'w') as driver_file:
        driver_file.write(str(int(enabled)))


@endpoint('razer.device.scroll', 'getScrollAcceleration', out_sig='b')
def get_scroll_acceleration(self):
    """
    Get the device's scroll acceleration state

    :return: true if acceleration enabled, false otherwise
    :rtype: bool
    """
    self.logger.debug("DBus call get_scroll_acceleration")

    driver_path = self.get_driver_path('scroll_acceleration')

    with open(driver_path, 'r') as driver_file:
        return bool(int(driver_file.read().strip()))


@endpoint('razer.device.scroll', 'setScrollSmartReel', in_sig='b')
def set_scroll_smart_reel(self, enabled):
    """
    Set the device's "smart reel" state

    :param enabled: true to enable smart reel, false to disable it
    :type enabled: bool
    """
    self.logger.debug("DBus call set_scroll_smart_reel")

    driver_path = self.get_driver_path('scroll_smart_reel')

    with open(driver_path, 'w') as driver_file:
        driver_file.write(str(int(enabled)))


@endpoint('razer.device.scroll', 'getScrollSmartReel', out_sig='b')
def get_scroll_smart_reel(self):
    """
    Get the device's "smart reel" state

    :return: true if smart reel enabled, false otherwise
    :rtype: bool
    """
    self.logger.debug("DBus call get_scroll_smart_reel")

    driver_path = self.get_driver_path('scroll_smart_reel')

    with open(driver_path, 'r') as driver_file:
        return bool(int(driver_file.read().strip()))


@endpoint('razer.device.scroll', 'setHyperscrollProfile', in_sig='y')
def set_hyperscroll_profile(self, profile):
    """
    Set the active hyperscroll profile

    The profile has to be enabled, see set_hyperscroll_profile_enabled.

    :param profile: The profile to activate (1-6)
    :type profile: int
    """
    self.logger.debug("DBus call set_hyperscroll_profile")

    if profile < 1 or profile > 6:
        raise ValueError("profile has to be between 1 and 6")

    driver_path = self.get_driver_path('hyperscroll_profile')

    with open(driver_path, 'w') as driver_file:
        driver_file.write(str(int(profile)))


@endpoint('razer.device.scroll', 'getHyperscrollProfile', out_sig='y')
def get_hyperscroll_profile(self):
    """
    Get the active hyperscroll profile

    :return: The active profile (1-6)
    :rtype: int
    """
    self.logger.debug("DBus call get_hyperscroll_profile")

    driver_path = self.get_driver_path('hyperscroll_profile')

    with open(driver_path, 'r') as driver_file:
        return int(driver_file.read().strip())


@endpoint('razer.device.scroll', 'setHyperscrollProfileEnabled', in_sig='y')
def set_hyperscroll_profile_enabled(self, enabled):
    """
    Set the enabled hyperscroll profile stages

    :param enabled: Bit mask of enabled stages (1-63)
    :type enabled: int
    """
    self.logger.debug("DBus call set_hyperscroll_profile_enabled")

    if enabled < 1 or enabled > 63:
        raise ValueError("enabled profile mask has to be between 1 and 63")

    driver_path = self.get_driver_path('hyperscroll_profile_enabled')

    with open(driver_path, 'w') as driver_file:
        driver_file.write(str(int(enabled)))


@endpoint('razer.device.scroll', 'getHyperscrollProfileEnabled', out_sig='y')
def get_hyperscroll_profile_enabled(self):
    """
    Get the enabled hyperscroll profile stages

    :return: Bit mask of enabled stages (1-63)
    :rtype: int
    """
    self.logger.debug("DBus call get_hyperscroll_profile_enabled")

    driver_path = self.get_driver_path('hyperscroll_profile_enabled')

    with open(driver_path, 'r') as driver_file:
        return int(driver_file.read().strip())


@endpoint('razer.device.scroll', 'setHyperscrollCustomProfile', in_sig='s')
def set_hyperscroll_custom_profile(self, profile):
    """
    Set the complete custom hyperscroll curve data

    :param profile: The 560-byte opaque curve data as exactly 1120 hexadecimal characters
    :type profile: str
    """
    self.logger.debug("DBus call set_hyperscroll_custom_profile")

    if len(profile) != 1120 or any(character not in '0123456789abcdefABCDEF' for character in profile):
        raise ValueError("custom profile has to be exactly 1120 hexadecimal characters")

    driver_path = self.get_driver_path('hyperscroll_custom_profile')

    with open(driver_path, 'w') as driver_file:
        driver_file.write(profile.lower())


@endpoint('razer.device.scroll', 'getHyperscrollCustomProfile', out_sig='s')
def get_hyperscroll_custom_profile(self):
    """
    Get the complete custom hyperscroll curve data

    :return: The 560-byte opaque curve data as 1120 hexadecimal characters
    :rtype: str
    """
    self.logger.debug("DBus call get_hyperscroll_custom_profile")

    driver_path = self.get_driver_path('hyperscroll_custom_profile')

    with open(driver_path, 'r') as driver_file:
        return driver_file.read().strip()


@endpoint('razer.device.scroll', 'saveHyperscrollCustomProfile')
def save_hyperscroll_custom_profile(self):
    """Save the custom hyperscroll curve data to the device."""
    self.logger.debug("DBus call save_hyperscroll_custom_profile")

    driver_path = self.get_driver_path('hyperscroll_custom_profile_save')

    with open(driver_path, 'w') as driver_file:
        driver_file.write('1')

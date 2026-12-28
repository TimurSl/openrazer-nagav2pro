# SPDX-License-Identifier: GPL-2.0-or-later

import dbus as _dbus  # type: ignore
from openrazer import naga_v2_pro as _naga_v2_pro
from openrazer.client.devices import RazerDevice as __RazerDevice


class RazerMouse(__RazerDevice):
    @property
    def max_dpi(self) -> int:
        """
        Gets max DPI

        :return: Max DPI, if device does not have DPI it'll raise an exception
        :rtype: int
        """
        if self.has('dpi'):
            return int(self._dbus_interfaces['dpi'].maxDPI())
        else:
            raise NotImplementedError()

    @property
    def available_dpi(self) -> list[int]:
        """
        Gets the available DPI

        :return: Available DPI, if device has only a couple of fixed possible DPI values
        :rtype: list
        """
        if self.has('available_dpi'):
            dbuslist = self._dbus_interfaces['dpi'].availableDPI()
            # Repack list from dbus ints to normal ints
            return [int(d) for d in dbuslist]
        else:
            raise NotImplementedError()

    @property
    def dpi(self) -> tuple[int, int]:
        """
        Get mouse DPI

        Will return a tuple
        :return: DPI (500, 500)
        :rtype: tuple

        :raises NotImplementedError: If function is not supported
        """
        if self.has('available_dpi'):
            dpi_x = self._dbus_interfaces['dpi'].getDPI()[0]
            return int(dpi_x), 0
        elif self.has('dpi'):
            dpi_x, dpi_y = self._dbus_interfaces['dpi'].getDPI()
            # Converting to integers to remove the dbus types
            return int(dpi_x), int(dpi_y)
        else:
            raise NotImplementedError()

    @dpi.setter
    def dpi(self, value: tuple[int, int]) -> None:
        """
        Set mouse dpi

        Daemon does type validation but can't be too careful
        :param value: DPI X, Y tuple
        :type value: tuple

        :raises ValueError: If the tuple isn't long enough or contains invalid crap
        :raises NotImplementedError: If function is not supported
        """
        if self.has('dpi'):
            if len(value) != 2:
                raise ValueError("DPI tuple is not of length 2. Length: {0}".format(len(value)))
            max_dpi = self.max_dpi
            dpi_x, dpi_y = value
            dpi_x_only = self.has('available_dpi')

            if not isinstance(dpi_x, int) or not isinstance(dpi_y, int):
                raise ValueError("DPI X or Y is not an integer, X:{0} Y:{1}".format(type(dpi_x), type(dpi_y)))

            if dpi_x < 0 or dpi_x > max_dpi:
                raise ValueError("DPI X either too small or too large, X:{0}".format(dpi_x))

            if dpi_x_only and not dpi_y == 0:
                raise ValueError("DPI Y is not supported for this device")
            elif dpi_y < 0 or dpi_y > max_dpi:
                raise ValueError("DPI Y either too small or too large, Y:{0}".format(dpi_y))

            self._dbus_interfaces['dpi'].setDPI(dpi_x, dpi_y)
        else:
            raise NotImplementedError()

    @property
    def dpi_stages(self) -> tuple[int, list[tuple[int, int]]]:
        """
        Get mouse DPI stages

        Will return a tuple containing the active DPI stage number and the list
        of DPI stages as tuples.
        The active DPI stage number must be: >= 1 and <= nr of DPI stages.
        :return: active DPI stage number and DPI stages
                 (1, [(500, 500), (1000, 1000), (2000, 2000) ...]
        :rtype: (int, list)

        :raises NotImplementedError: if function is not supported
        """
        if self.has('dpi_stages'):
            response = self._dbus_interfaces['dpi'].getDPIStages()
            dpi_stages = []

            active_stage = int(response[0])

            for dpi_x, dpi_y in response[1]:
                dpi_stages.append((int(dpi_x), int(dpi_y)))

            return (active_stage, dpi_stages)
        else:
            raise NotImplementedError()

    @dpi_stages.setter
    def dpi_stages(self, value: tuple[int, list[tuple[int, int]]]) -> None:
        """
        Set mouse DPI stages

        Daemon does type validation but can't be too careful
        :param value: active DPI stage number and list of DPI X, Y tuples
        :type value: (int, list)

        :raises ValueError: when the input is invalid
        :raises NotImplementedError: If function is not supported
        """
        if self.has('dpi_stages'):
            max_dpi = self.max_dpi
            dpi_stages = []

            active_stage = value[0]
            if not isinstance(active_stage, int):
                raise ValueError(
                    "Active DPI stage is not an integer: {0}".format(
                        type(active_stage)))

            if active_stage < 1:
                raise ValueError(
                    "Active DPI stage has invalid value: {0} < 1".format(
                        active_stage))

            for stage in value[1]:
                if len(stage) != 2:
                    raise ValueError(
                        "DPI tuple is not of length 2. Length: {0}".format(
                            len(stage)))

                dpi_x, dpi_y = stage

                if not isinstance(dpi_x, int) or not isinstance(dpi_y, int):
                    raise ValueError(
                        "DPI X or Y is not an integer, X:{0} Y:{1}".format(
                            type(dpi_x), type(dpi_y)))

                if dpi_x < 0 or dpi_x > max_dpi:
                    raise ValueError(
                        "DPI X either too small or too large, X:{0}".format(
                            dpi_x))
                if dpi_y < 0 or dpi_y > max_dpi:
                    raise ValueError(
                        "DPI Y either too small or too large, Y:{0}".format(
                            dpi_y))

                dpi_stages.append((dpi_x, dpi_y))

            if active_stage > len(dpi_stages):
                raise ValueError(
                    "Active DPI stage has invalid value: {0} > {1}".format(
                        active_stage, len(dpi_stages)))

            self._dbus_interfaces['dpi'].setDPIStages(active_stage, dpi_stages)
        else:
            raise NotImplementedError()

    @property
    def scroll_mode(self) -> int:
        """
        Get the scroll wheel mode of the device

        :return: The device's current scroll mode (0 = tactile, 1 = free spin)
        :rtype: int

        :raises NotImplementedError: If function is not supported
        """
        if self.has('scroll_mode'):
            return int(self._dbus_interfaces['scroll'].getScrollMode())
        else:
            raise NotImplementedError()

    @scroll_mode.setter
    def scroll_mode(self, mode: int) -> None:
        """
        Set the scroll mode of the device

        :param mode: The mode to set (0 = tactile, 1 = free spin)
        :type mode: int

        :raises NotImplementedError: If function is not supported
        """
        if self.has('scroll_mode'):
            self._dbus_interfaces['scroll'].setScrollMode(mode)
        else:
            raise NotImplementedError()

    @property
    def scroll_acceleration(self) -> bool:
        """
        Get the device's scroll acceleration state

        :return: true if acceleration enabled, false otherwise
        :rtype: bool

        :raises NotImplementedError: If function is not supported
        """
        if self.has('scroll_acceleration'):
            return bool(self._dbus_interfaces['scroll'].getScrollAcceleration())
        else:
            raise NotImplementedError()

    @scroll_acceleration.setter
    def scroll_acceleration(self, enabled: bool) -> None:
        """
        Set the device's scroll acceleration state

        :param enabled: true to enable acceleration, false to disable it
        :type enabled: bool

        :raises NotImplementedError: If function is not supported
        """
        if self.has('scroll_acceleration'):
            self._dbus_interfaces['scroll'].setScrollAcceleration(enabled)
        else:
            raise NotImplementedError()

    @property
    def scroll_smart_reel(self) -> bool:
        """
        Get the device's "smart reel" state

        :return: true if smart reel enabled, false otherwise
        :rtype: bool

        :raises NotImplementedError: If function is not supported
        """
        if self.has('scroll_smart_reel'):
            return bool(self._dbus_interfaces['scroll'].getScrollSmartReel())
        else:
            raise NotImplementedError()

    @scroll_smart_reel.setter
    def scroll_smart_reel(self, enabled: bool) -> None:
        """
        Set the device's "smart reel" state

        :param enabled: true to enable smart reel, false to disable it
        :type enabled: bool

        :raises NotImplementedError: If function is not supported
        """
        if self.has('scroll_smart_reel'):
            self._dbus_interfaces['scroll'].setScrollSmartReel(enabled)
        else:
            raise NotImplementedError()

    @property
    def hyperscroll_profile(self) -> int:
        """
        Get the active hyperscroll profile

        :return: The active profile (1-6)
        :rtype: int

        :raises NotImplementedError: If function is not supported
        """
        if self.has('hyperscroll_profile'):
            return int(self._dbus_interfaces['scroll'].getHyperscrollProfile())
        else:
            raise NotImplementedError()

    @hyperscroll_profile.setter
    def hyperscroll_profile(self, profile: int) -> None:
        """
        Set the active hyperscroll profile

        :param profile: The profile to activate (1-6)
        :type profile: int

        :raises NotImplementedError: If function is not supported
        """
        if self.has('hyperscroll_profile'):
            self._dbus_interfaces['scroll'].setHyperscrollProfile(profile)
        else:
            raise NotImplementedError()

    @property
    def hyperscroll_profile_enabled(self) -> int:
        """
        Get the enabled hyperscroll profile stages

        :return: Bit mask of enabled stages (1-63)
        :rtype: int

        :raises NotImplementedError: If function is not supported
        """
        if self.has('hyperscroll_profile_enabled'):
            return int(self._dbus_interfaces['scroll'].getHyperscrollProfileEnabled())
        else:
            raise NotImplementedError()

    @hyperscroll_profile_enabled.setter
    def hyperscroll_profile_enabled(self, enabled: int) -> None:
        """
        Set the enabled hyperscroll profile stages

        :param enabled: Bit mask of enabled stages (1-63)
        :type enabled: int

        :raises NotImplementedError: If function is not supported
        """
        if self.has('hyperscroll_profile_enabled'):
            self._dbus_interfaces['scroll'].setHyperscrollProfileEnabled(enabled)
        else:
            raise NotImplementedError()

    @property
    def hyperscroll_custom_profile(self) -> str:
        """
        Get the complete custom hyperscroll curve data

        The Naga V2 Pro doesn't tell its curve for scrolling down. If it wasn't
        saved through the driver, it is worked out from the one for scrolling up.

        :return: The 560-byte opaque curve data as 1120 hexadecimal characters
        :rtype: str

        :raises NotImplementedError: If function is not supported
        """
        if self.has('hyperscroll_custom_profile'):
            profile = bytes.fromhex(str(self._dbus_interfaces['scroll'].getHyperscrollCustomProfile()))
            return _naga_v2_pro.complete_image(profile).hex()
        else:
            raise NotImplementedError()

    @hyperscroll_custom_profile.setter
    def hyperscroll_custom_profile(self, profile: str) -> None:
        """
        Set the complete custom hyperscroll curve data

        :param profile: The 560-byte opaque curve data as exactly 1120 hexadecimal characters
        :type profile: str

        :raises NotImplementedError: If function is not supported
        """
        if self.has('hyperscroll_custom_profile'):
            self._dbus_interfaces['scroll'].setHyperscrollCustomProfile(profile)
        else:
            raise NotImplementedError()

    def save_hyperscroll_custom_profile(self) -> None:
        """
        Save the custom hyperscroll curve data to the device

        :raises NotImplementedError: If function is not supported
        """
        if self.has('hyperscroll_custom_profile_save'):
            self._dbus_interfaces['scroll'].saveHyperscrollCustomProfile()
        else:
            raise NotImplementedError()

    def set_hyperscroll_custom(self, steps: int, tension: int, curve: _naga_v2_pro.Curve = _naga_v2_pro.CURVE_DEFAULT) -> None:
        """
        Build a custom wheel feel and save it to the device

        This changes the Custom profile, it doesn't activate it.

        :param steps: Steps per wheel revolution (8-96)
        :type steps: int

        :param tension: Scroll tension (0-100)
        :type tension: int

        :param curve: Five (x, y) control points of the force curve in percent
        :type curve: tuple

        :raises ValueError: If a parameter is out of range
        :raises NotImplementedError: If function is not supported
        """
        if not self.has('hyperscroll_custom_profile') or not self.has('hyperscroll_custom_profile_save'):
            raise NotImplementedError()

        self.hyperscroll_custom_profile = _naga_v2_pro.custom_image(steps, tension, curve).hex()
        self.save_hyperscroll_custom_profile()

    def get_button_mapping(self, button: int, hypershift: bool = False, profile: int = 1) -> _naga_v2_pro.ButtonFunction:
        """
        Get the function of a button in the onboard memory

        :param button: Button ID
        :type button: int

        :param hypershift: Read the Hypershift layer instead of the normal one
        :type hypershift: bool

        :param profile: Onboard profile (1-5)
        :type profile: int

        :return: Function class and data
        :rtype: ButtonFunction

        :raises NotImplementedError: If function is not supported
        """
        if self.has('button_mapping'):
            mapping = bytes(int(byte) for byte in self._dbus_interfaces['buttons'].getButtonMapping(profile, button, int(hypershift)))
            return _naga_v2_pro.ButtonFunction(mapping[0], mapping[1:])
        else:
            raise NotImplementedError()

    def set_button_mapping(self, button: int, function: _naga_v2_pro.ButtonFunction, hypershift: bool = False, profile: int = 1) -> None:
        """
        Set the function of a button in the onboard memory

        The functions are built with openrazer.naga_v2_pro, for example
        key_function(0x04) or hypershift_function().

        :param button: Button ID
        :type button: int

        :param function: Function class and data
        :type function: ButtonFunction

        :param hypershift: Change the Hypershift layer instead of the normal one
        :type hypershift: bool

        :param profile: Onboard profile (1-5)
        :type profile: int

        :raises NotImplementedError: If function is not supported
        """
        if self.has('button_mapping'):
            data = _dbus.Array(function.data, signature='y')
            self._dbus_interfaces['buttons'].setButtonMapping(profile, button, int(hypershift), function.function, data)
        else:
            raise NotImplementedError()

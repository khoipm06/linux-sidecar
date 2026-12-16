import pathlib
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from linux_sidecar.icons import (
    APP_ID,
    APP_NAME,
    configure_app_identity,
    icon_file_path,
    tray_icon_spec,
)
from linux_sidecar.theme import (
    choose_fallback_gtk_theme,
    find_installed_gtk3_themes,
    parse_color_scheme_prefer_dark,
    sync_gtk_theme,
)


class _FakeSettings:
    def __init__(self, theme: str = "", dark: bool = False) -> None:
        self.props: dict[str, object] = {
            "gtk-theme-name": theme,
            "gtk-application-prefer-dark-theme": dark,
        }

    def get_property(self, name: str) -> object:
        return self.props.get(name)

    def set_property(self, name: str, value: object) -> None:
        self.props[name] = value


class _FakeVariant:
    def __init__(self, val: object) -> None:
        self._val = val

    def unpack(self) -> object:
        return self._val


class _FakeProxy:
    def __init__(self, responses: dict[tuple[str, str], object]) -> None:
        self._responses = responses
        self.signal_cb = None

    def call_sync(self, method: str, params: object, *_args: object) -> _FakeVariant:
        assert method == "Read"
        ns, key = params.unpack()
        return _FakeVariant((self._responses.get((ns, key)),))

    def connect(self, sig: str, cb: object) -> None:
        if sig == "g-signal":
            self.signal_cb = cb


class ThemeAndIconsTests(unittest.TestCase):
    def test_parse_color_scheme_prefer_dark(self) -> None:
        self.assertTrue(parse_color_scheme_prefer_dark(1))
        self.assertFalse(parse_color_scheme_prefer_dark(2))
        self.assertIsNone(parse_color_scheme_prefer_dark(0))
        self.assertTrue(parse_color_scheme_prefer_dark(0, "prefer-dark"))
        self.assertFalse(parse_color_scheme_prefer_dark(None, "prefer-light"))
        self.assertIsNone(parse_color_scheme_prefer_dark(True))

    def test_choose_fallback_gtk_theme_respects_kde_and_overrides(self) -> None:
        installed = {"Breeze", "Breeze-Dark", "Adwaita", "Yaru"}
        self.assertEqual(
            choose_fallback_gtk_theme("", "", True, "KDE", True, installed),
            "Breeze",
        )
        self.assertEqual(
            choose_fallback_gtk_theme("Adwaita", "", True, "KDE", True, installed),
            "Breeze",
        )
        self.assertEqual(
            choose_fallback_gtk_theme("", "", True, "KDE", False, installed),
            "Breeze-Dark",
        )
        self.assertEqual(
            choose_fallback_gtk_theme("", "Adwaita", False, "GNOME", False, installed),
            "Adwaita",
        )
        self.assertEqual(
            choose_fallback_gtk_theme("Adwaita", "Yaru", False, "GNOME", False, installed),
            "Yaru",
        )
        self.assertIsNone(
            choose_fallback_gtk_theme("CustomTheme", "", True, "KDE", True, installed)
        )
        self.assertIsNone(
            choose_fallback_gtk_theme("", "", True, "KDE", True, installed, gtk_theme_env="Adwaita:dark")
        )

    def test_find_installed_gtk3_themes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "Breeze" / "gtk-3.0").mkdir(parents=True)
            (root / "NotAGtk3Theme").mkdir(parents=True)
            found = find_installed_gtk3_themes([root])
            self.assertEqual(found, {"Breeze"})

    def test_sync_gtk_theme_and_live_signal(self) -> None:
        settings = _FakeSettings(theme="", dark=False)
        proxy = _FakeProxy({
            ("org.freedesktop.appearance", "color-scheme"): 1,
            ("org.gnome.desktop.interface", "color-scheme"): "prefer-dark",
            ("org.gnome.desktop.interface", "gtk-theme"): "",
        })

        class _FakeGtk:
            class Settings:
                @staticmethod
                def get_default() -> _FakeSettings:
                    return settings

        class _FakeGLib:
            @staticmethod
            def Variant(_sig: str, val: object) -> _FakeVariant:
                return _FakeVariant(val)

        class _FakeGio:
            class BusType:
                SESSION = 0

            class DBusProxyFlags:
                NONE = 0

            class DBusCallFlags:
                NONE = 0

            @staticmethod
            def bus_get_sync(*_args: object) -> object:
                return object()

            class DBusProxy:
                @staticmethod
                def new_sync(*_args: object) -> _FakeProxy:
                    return proxy

        with (
            patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": "KDE", "GTK_THEME": ""}, clear=False),
            patch("linux_sidecar.theme.has_kde_gtk3_colors_css", return_value=True),
            patch("linux_sidecar.theme.find_installed_gtk3_themes", return_value={"Breeze", "Breeze-Dark"}),
        ):
            returned = sync_gtk_theme(_FakeGtk, _FakeGLib, _FakeGio)
            self.assertIs(returned, proxy)
            self.assertTrue(settings.props["gtk-application-prefer-dark-theme"])
            self.assertEqual(settings.props["gtk-theme-name"], "Breeze")

            # Live portal SettingChanged switches to light mode.
            assert proxy.signal_cb is not None
            proxy.signal_cb(
                proxy,
                ":1.0",
                "SettingChanged",
                _FakeVariant(("org.freedesktop.appearance", "color-scheme", 2)),
            )
            self.assertFalse(settings.props["gtk-application-prefer-dark-theme"])

        # Without KDE colors.css, live color-scheme changes toggle Breeze <-> Breeze-Dark.
        settings_no_css = _FakeSettings(theme="", dark=False)
        proxy_no_css = _FakeProxy({
            ("org.freedesktop.appearance", "color-scheme"): 1,
            ("org.gnome.desktop.interface", "gtk-theme"): "",
        })

        class _FakeGtk2:
            class Settings:
                @staticmethod
                def get_default() -> _FakeSettings:
                    return settings_no_css

        class _FakeGio2(_FakeGio):
            class DBusProxy:
                @staticmethod
                def new_sync(*_args: object) -> _FakeProxy:
                    return proxy_no_css

        with (
            patch.dict("os.environ", {"XDG_CURRENT_DESKTOP": "KDE", "GTK_THEME": ""}, clear=False),
            patch("linux_sidecar.theme.has_kde_gtk3_colors_css", return_value=False),
            patch("linux_sidecar.theme.find_installed_gtk3_themes", return_value={"Breeze", "Breeze-Dark"}),
        ):
            sync_gtk_theme(_FakeGtk2, _FakeGLib, _FakeGio2)
            self.assertEqual(settings_no_css.props["gtk-theme-name"], "Breeze-Dark")
            assert proxy_no_css.signal_cb is not None
            proxy_no_css.signal_cb(
                proxy_no_css,
                ":1.0",
                "SettingChanged",
                _FakeVariant(("org.freedesktop.appearance", "color-scheme", 2)),
            )
            self.assertEqual(settings_no_css.props["gtk-theme-name"], "Breeze")

    def test_bundled_svg_icons_are_flat_2d_without_gradients(self) -> None:
        for active in (True, False):
            path = icon_file_path(active=active)
            self.assertTrue(path.is_file(), f"Missing icon: {path}")
            self.assertEqual(tray_icon_spec(active=active), str(path))
            content = path.read_text(encoding="utf-8")
            root = ET.fromstring(content)
            self.assertTrue(root.tag.endswith("svg"))
            lower = content.lower()
            self.assertNotIn("lineargradient", lower)
            self.assertNotIn("radialgradient", lower)
            self.assertNotIn("<filter", lower)

    def test_configure_app_identity_sets_prgname_and_default_icon(self) -> None:
        recorded: dict[str, str] = {}

        class _FakeGLib:
            @staticmethod
            def set_prgname(val: str) -> None:
                recorded["prgname"] = val

            @staticmethod
            def set_application_name(val: str) -> None:
                recorded["app_name"] = val

        class _FakeGtk:
            class Window:
                @staticmethod
                def set_default_icon_from_file(path: str) -> None:
                    recorded["icon_file"] = path

        configure_app_identity(_FakeGLib, _FakeGtk)
        self.assertEqual(recorded["prgname"], APP_ID)
        self.assertEqual(recorded["app_name"], APP_NAME)
        self.assertEqual(recorded["icon_file"], str(icon_file_path(active=True)))


if __name__ == "__main__":
    unittest.main()

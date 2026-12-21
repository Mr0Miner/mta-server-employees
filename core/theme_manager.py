import ttkbootstrap as ttk

from core.app_settings import AppSettings
from core.constants import THEME_DARK, THEME_LIGHT
from core.i18n import I18n


class ThemeManager:
    def __init__(self, style: ttk.Style, settings: AppSettings, i18n: I18n):
        self.style = style
        self.settings = settings
        self.i18n = i18n

    @property
    def is_dark(self) -> bool:
        return self.settings.dark_mode

    def apply_theme(self) -> None:
        theme = THEME_DARK if self.settings.dark_mode else THEME_LIGHT
        self.style.theme_use(theme)

    def toggle_theme(self) -> bool:
        self.settings.dark_mode = not self.settings.dark_mode
        self.apply_theme()
        return self.settings.dark_mode

    def theme_label(self) -> str:
        return self.i18n.theme_label(self.is_dark)

    def toggle_button_text(self) -> str:
        return self.i18n.theme_toggle_text(self.is_dark)

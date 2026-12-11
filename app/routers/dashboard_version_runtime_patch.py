"""Normalize dashboard asset versions from the active UI implementation.

Never overwrite the active module's version with a second hardcoded value.
"""
import re

from . import dashboard_email_milestone_patch as target

_original_html = target._html
UI_VERSION = target.UI_VERSION


def _html():
    html = _original_html()
    version = target.UI_VERSION
    html = re.sub(r'UI \d{4}\.\d{2}\.\d{2}-\d+', f'UI {version}', html)
    html = re.sub(r'/dashboard\.js\?v=[\w.-]+', f'/dashboard.js?v={version}', html)
    return html


target._html = _html

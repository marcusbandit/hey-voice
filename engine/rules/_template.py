"""Copy this to a new file in rules/ (no leading underscore) to make a rule.

rewrite(text, ctx) gets one piece of dictated text, after the vocabulary has
run, and returns the text to type. ctx says where it is going:

    ctx.app      window class, lowercase ("firefox", "discord", "kitty")
    ctx.title    window title (a browser's includes the site name)
    ctx.lang     the language setting, like "en-DK"
    ctx.matches(regex)  True if the app or title matches, any case

Return the text unchanged when the rule doesn't apply. Add test lines to
tests.txt, then run ./check.
"""

import re


def rewrite(text, ctx):
    return text

#!/usr/bin/env python3
"""Print the post bodies of a saved phpBB topic page as plain text.

Reads only the file given on the command line and writes to stdout; the
page is treated as untrusted data and is never executed or rendered.

Usage:
    python3 -I html_posts_text.py <saved.html> [--all]
"""
import html
import re
import sys
from html.parser import HTMLParser

BLOCK_ENDINGS = ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "pre", "blockquote", "dd", "dt")


class PostText(HTMLParser):
    def __init__(self, everything=False):
        super().__init__(convert_charrefs=True)
        self.everything = everything
        self.depth = 0          # nesting inside a <div class="content"> body
        self.skip = 0           # nesting inside script/style
        self.posts = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if tag in ("script", "style"):
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "div" and self.depth:
            self.depth += 1
        elif tag == "div" and "content" in classes:
            self.depth = 1
            self.current = []
        if self.depth and tag in BLOCK_ENDINGS:
            self.current.append("\n")
        if self.depth and tag == "li":
            self.current.append("\n* ")
        if self.depth and tag in ("code", "c", "tt"):
            self.current.append("`")

    def handle_startendtag(self, tag, attrs):
        if self.depth and not self.skip and tag == "br":
            self.current.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or not self.depth:
            return
        if tag in BLOCK_ENDINGS:
            self.current.append("\n")
        if tag in ("code", "c", "tt"):
            self.current.append("`")
        if tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self.posts.append("".join(self.current))
                self.current = None

    def handle_data(self, data):
        if self.depth and not self.skip:
            self.current.append(data)


def tidy(text):
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    show_everything = "--all" in sys.argv[1:]
    if len(args) != 1:
        raise SystemExit(__doc__.splitlines()[0] + "\nusage: html_posts_text.py <saved.html> [--all]")
    raw = open(args[0], "rb").read().decode("utf-8", "replace")
    title = re.search(r"<title>(.*?)</title>", raw, re.S)
    print("TITLE:", html.unescape(title.group(1)).strip() if title else "(none)")
    parser = PostText()
    parser.feed(raw)
    for index, post in enumerate(parser.posts, 1):
        print(f"\n===== post {index} =====")
        print(tidy(html.unescape(post)))
    if not parser.posts:
        print("(no post bodies matched)")
    if show_everything:
        plain = PostText()
        plain_text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", raw)
        plain_text = re.sub(r"(?s)<[^>]+>", " ", plain_text)
        print("\n===== full page text =====")
        print(tidy(html.unescape(plain_text)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

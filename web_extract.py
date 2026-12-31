"""Extract a small, addressable Markdown document without executing page code."""
from dataclasses import dataclass
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit, unquote

from web_fetch import decode, target

MAX_TEXT = 120_000
CHUNK = 2800
VOID = set("area base br col embed hr img input link meta param source track wbr".split())
DROP = set("nav footer aside script style template noscript iframe svg canvas form button dialog audio video object".split())
BLOCK = set("main article section div p li ul ol dl dd dt pre blockquote figure figcaption tr table br hr header".split())
NOISE = re.compile(r"(?:^|[\s_-])(?:ads?|advert\w*|banner|cookies?|consent|gdpr|newsletter|subscribe|"
                   r"share|social|sidebar|pagination|breadcrumb\w*|menu|navigation|popup|modal|"
                   r"comments?|related|recommendations?|footer|mw-editsection|navbox|noprint)(?:$|[\s_-])", re.I)
HEADINGS = {f"h{i}": "#" * i + " " for i in range(1, 7)}


@dataclass
class Page:
    title: str
    text: str
    images: list
    truncated: bool

    def read(self, offset=0, find=""):
        if type(offset) is not int or not 0 <= offset <= len(self.text):
            raise ValueError(f"offset должен быть от 0 до {len(self.text)}.")
        if not isinstance(find, str) or len(find) > 100:
            raise ValueError("Ищи короткую фразу до 100 символов.")
        overview = not offset and not find
        result = dict(title=self.title, length=len(self.text), truncated=self.truncated)
        if find:
            pattern = re.compile(re.escape(find), re.I)
            match = pattern.search(self.text, offset)
            if not match:
                return dict(result, found=False)
            offset = max(0, match.start() - 400)
            result["match"] = match.start()
        end = min(offset + CHUNK, len(self.text))
        if end < len(self.text):
            boundary = self.text.rfind("\n", end - 500, end)
            if boundary != -1:
                end = boundary + 1
            result["next_offset"] = end
        if overview:
            result["sections"] = []
            for heading in re.finditer(r"(?m)^#{1,6} (.+)", self.text):
                result["sections"].append([heading.start(), heading[1][:72]])
                if len(result["sections"]) == 16:
                    break
            result["images"] = [{"image": i, "alt": alt} for i, (_, alt) in enumerate(self.images, 1)]
        return dict(result, offset=offset, markdown=self.text[offset:end])


class Reader(HTMLParser):
    def __init__(self, url):
        super().__init__()
        self.url = url
        self.stack = []
        self.hidden = self.focus = self.pre = 0
        self.title = ""
        self.blocks = []
        self.pending = []
        self.cell = False
        self.prefix = ""
        self.images = {}
        self.size = 0
        self.truncated = False

    def flush(self):
        value = "".join(self.pending).strip()
        self.pending.clear()
        self.cell = False
        if value:
            if self.pre:
                value = "```\n" + value + "\n```"
            else:
                value = self.prefix + " ".join(value.split())
            if len(self.blocks) < 12000 and self.size < MAX_TEXT * 2:
                self.blocks.append((bool(self.focus), value))
                self.size += len(value) + 2
            else:
                self.truncated = True
        self.prefix = ""

    def add_image(self, attrs, cover=False):
        if len(self.images) >= 64:
            return
        src = attrs.get("content") if cover else (
            attrs.get("data-src") or attrs.get("data-original") or attrs.get("data-lazy-src") or attrs.get("src"))
        if not src or src.startswith("data:"):
            choices = (attrs.get("data-srcset") or attrs.get("srcset") or "").split(",")
            src = next((part.split()[0] for part in choices if part.strip()), "")
        if not src or len(src) > 2048:
            return
        try:
            url = urljoin(self.url, src).split("#")[0]
            target(url)
            name = unquote(urlsplit(url).path.split("/")[-1])
        except ValueError:
            return
        if re.search(r"(?i)(?:logo|sprite|favicon|pixel|tracking|spacer|avatar|icon|\.svg(?:\.|$))", name):
            return
        dims = [int(v) for v in (attrs.get("width"), attrs.get("height")) if re.fullmatch(r"\d{1,6}", v or "")]
        if dims and min(dims) < 48:
            return
        alt = " ".join((attrs.get("alt") or attrs.get("title") or name).split())[:110]
        rank = (3 if self.focus else 0) + (6 if cover else 0) + bool(attrs.get("alt")) + (max(dims or [0]) >= 200)
        if url not in self.images or rank > self.images[url][0]:
            self.images[url] = (rank, alt)

    def handle_starttag(self, tag, attrs):
        if len(self.stack) >= 180:
            raise ValueError("Слишком сложная разметка сайта.")
        a = {k: v or "" for k, v in attrs}
        skip = (tag in DROP or "hidden" in a or a.get("aria-hidden") == "true"
                or a.get("role") in ("navigation", "banner", "contentinfo", "dialog", "complementary", "search")
                or (tag not in ("html", "head", "body", "main", "article")
                    and NOISE.search(a.get("id", "") + " " + a.get("class", "")))
                or re.search(r"(display\s*:\s*none|visibility\s*:\s*hidden)", a.get("style", ""), re.I))
        focus = tag in ("article", "main") or a.get("role") == "main"
        if not self.hidden and not skip:
            if tag in BLOCK or tag in HEADINGS or focus:
                self.flush()
                self.prefix = HEADINGS.get(tag, "- " if tag == "li" else "")
            if tag in ("td", "th"):
                if self.cell:
                    self.pending.append(" | ")
                self.cell = True
            if tag == "img":
                self.add_image(a)
            if tag == "meta" and (a.get("property") or a.get("name")) in ("og:image", "twitter:image"):
                self.add_image(a, True)
        if tag not in VOID:
            self.stack.append((tag, self.hidden, self.focus, self.pre))
            self.hidden += bool(skip)
            self.focus += focus
            self.pre += tag == "pre"

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                if not self.hidden and (tag in BLOCK or tag in HEADINGS):
                    self.flush()
                _, self.hidden, self.focus, self.pre = self.stack[i]
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.hidden:
            return
        if self.stack and self.stack[-1][0] == "title":
            self.title = (self.title + data)[:200]
        elif not any(entry[0] == "head" for entry in self.stack):
            self.pending.append(data)

    def document(self):
        self.flush()
        main = [value for focus, value in self.blocks if focus]
        blocks = main or [value for _, value in self.blocks]
        clean = []
        for value in blocks:
            if value != "|" and (not clean or value != clean[-1]):
                clean.append(value)
        text = "\n\n".join(clean)
        images = sorted(self.images.items(), key=lambda item: -item[1][0])[:8]
        return Page(" ".join(self.title.split()), text[:MAX_TEXT],
                    [(url, alt) for url, (_, alt) in images], self.truncated or len(text) > MAX_TEXT)


def extract(url, mime, charset, data):
    source = decode(data, charset).replace("\x00", "")
    if mime in ("text/plain", "text/markdown"):
        return Page("", source[:MAX_TEXT], [], len(source) > MAX_TEXT)
    reader = Reader(url)
    reader.feed(source)
    reader.close()
    result = reader.document()
    if not result.text and not result.images:
        raise ValueError("Нет читаемого содержимого без JavaScript. Выбери другой источник.")
    return result

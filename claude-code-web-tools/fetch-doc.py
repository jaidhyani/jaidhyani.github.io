#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["requests>=2.31", "trafilatura>=1.12", "beautifulsoup4>=4.12", "markdownify>=0.13", "pymupdf>=1.24"]
# ///
"""fetch-doc: a whole web document as markdown, with no model in the loop.

    fetch-doc URL            main text as markdown, checked for drops, on stdout
    fetch-doc URL --raw      the whole page body as markdown, nav and footers included

trafilatura extracts the main text, but it silently drops some of it: lists nested
inside list items, figure captions, footnotes. So every sentence on the page is
matched against its output. The article is the deepest element holding 90% of the
matched text; if any sentence inside it is missing, that element is converted
whole with markdownify instead. A "coverage:" line on stderr says which happened.
PDFs go through PyMuPDF; plain text and JSON come back verbatim. Nothing is
truncated, so write it to a file and read the parts you need.
"""
import re
import sys

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
INLINE = {"a", "abbr", "b", "br", "cite", "code", "em", "font", "i", "img", "kbd", "mark", "q",
          "s", "small", "span", "strong", "sub", "sup", "time", "tt", "u", "var"}
NOISE = "script, style, noscript, svg, template"


def norm(s):
    return " ".join(re.findall(r"[^\W_]+", s.lower()))


def own_text(el):
    """The element's own text, split where a nested block (a sublist, a quote) interrupts it."""
    runs, cur = [], []

    def walk(node):
        for c in node.children:
            if isinstance(c, str):
                cur.append(c)
            elif c.name in INLINE:
                walk(c)
            else:
                runs.append(" ".join(cur))
                cur.clear()
    walk(el)
    runs.append(" ".join(cur))
    return runs


def sentences(el):
    out = []
    for run in own_text(el):
        for s in re.split(r"(?<=[.!?])[\"')\]]*\s+", run):
            s = norm(s)
            if len(s.split()) >= 3:  # shorter ones are buttons and labels
                out.append(s)
    return out


def name(el):
    return "<" + el.name + "".join("." + c for c in (el.get("class") or [])[:2]) + ">"


def to_md(node):
    md = markdownify(str(node), heading_style="ATX", bullets="-")
    return re.sub(r"\n{3,}", "\n\n", md).strip()


def extract(html, url):
    import trafilatura
    md = trafilatura.extract(html, url=url, output_format="markdown", include_links=True,
                             include_tables=True, include_formatting=True, favor_recall=True)
    soup = BeautifulSoup(html, "html.parser")
    for n in soup.select(NOISE):
        n.decompose()
    body = soup.body or soup
    if not md or len(md) < 500:
        return to_md(body), "trafilatura found little; converted the whole page"
    have = norm(re.sub(r"\]\([^)]*\)", "]", md))  # link targets aren't page text
    blocks = [(el, s, s in have) for el in body.find_all(lambda t: t.name not in INLINE)
              for s in sentences(el)]
    hits = [(el, len(s.split())) for el, s, ok in blocks if ok]
    total = sum(w for _, w in hits)
    if not total:
        return md, "coverage not checked (no sentence matched)"
    held = {}
    for el, w in hits:
        for a in el.parents:
            held[id(a)] = held.get(id(a), 0) + w
    best, depth = None, -1  # the deepest element holding 90% of the matched words
    for el, _ in hits:
        anc = list(el.parents)
        for i, a in enumerate(anc):
            if held[id(a)] >= 0.9 * total:
                if len(anc) - i > depth:
                    best, depth = a, len(anc) - i
                break
    dropped = [s for el, s, ok in blocks if not ok and any(a is best for a in el.parents)]
    if not dropped:
        return md, f"trafilatura kept every sentence inside {name(best)}"
    words = sum(len(s.split()) for s in dropped)
    return to_md(best), (f"trafilatura dropped {len(dropped)} sentences ({words} words) inside "
                         f"{name(best)}, so that element was converted whole")


def main():
    args = [a for a in sys.argv[1:] if a != "--raw"]
    if len(args) != 1:
        sys.exit(__doc__)
    url = args[0]
    r = requests.get(url, headers={"User-Agent": UA}, timeout=(10, 60))
    if r.status_code >= 400:
        sys.exit(f"fetch-doc: HTTP {r.status_code} for {url}; a bot wall may need a real browser")
    ctype = r.headers.get("content-type", "").split(";")[0].strip()
    if ctype == "application/pdf" or r.content[:5] == b"%PDF-":
        import pymupdf
        with pymupdf.open(stream=r.content, filetype="pdf") as doc:
            text, note = "\n\n".join(p.get_text() for p in doc), "PDF text via PyMuPDF"
    elif ctype and "html" not in ctype and not ctype.endswith("xml"):
        text, note = r.text, f"verbatim ({ctype})"
    else:
        html = r.content.decode(r.encoding or "utf-8", errors="replace") if "charset" in r.headers.get("content-type", "") else r.content.decode("utf-8", errors="replace")
        if "--raw" in sys.argv:
            soup = BeautifulSoup(html, "html.parser")
            for n in soup.select(NOISE):
                n.decompose()
            text, note = to_md(soup.body or soup), "whole page (--raw)"
        else:
            text, note = extract(html, r.url)
    sys.stdout.write(f"<!-- source: {r.url} -->\n\n{text}\n")
    print(f"fetch-doc: {len(text.split()):,} words; coverage: {note}", file=sys.stderr)


if __name__ == "__main__":
    main()

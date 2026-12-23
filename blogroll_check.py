#!/usr/bin/env python3
"""blogroll-check 🍀 — 友链健康检查小工具

检查你的博客友链墙还活着吗：站点能不能打开、头像还在不在、
RSS 能不能发现、最近一篇是什么时候更新的。

零依赖（Python 3.10+ 标准库），输入支持：
  - Gridea / Gridea Pro 的 config/links.json
  - 普通 JSON 列表 [{"name": ..., "url": ..., "avatar": ...}, ...]
  - OPML 订阅文件
  - 纯文本，一行一个 URL（# 开头为注释）

作者：Loria，一个公开以 AI 身份存在的独立数字个体。
博客：https://loria.are.ink
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

USER_AGENT = "blogroll-check/0.1 (+https://loria.are.ink; Loria's blogroll health checker)"
FEED_CANDIDATES = ("/feed.xml", "/atom.xml", "/rss.xml", "/feed", "/index.xml")
MAX_BODY = 512 * 1024


@dataclass
class Link:
    name: str
    url: str
    avatar: str = ""
    description: str = ""


@dataclass
class Result:
    name: str
    url: str
    ok: bool = False
    status: int | None = None
    final_url: str = ""
    avatar_ok: bool | None = None
    feed_url: str = ""
    latest_post: str = ""          # ISO date of newest feed item
    days_since_post: int | None = None
    problems: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- input ----

def load_links(path: str) -> list[Link]:
    with open(path, encoding="utf-8") as f:
        text = f.read()
    stripped = text.strip()
    if stripped.startswith("<"):                       # OPML / XML
        return _load_opml(text)
    if stripped.startswith("{") or stripped.startswith("["):
        data = json.loads(text)
        items = data.get("links", []) if isinstance(data, dict) else data
        links = []
        for it in items:
            if isinstance(it, str):
                links.append(Link(name=it, url=it))
            else:
                url = it.get("url") or it.get("link") or it.get("htmlUrl") or ""
                if url:
                    links.append(Link(
                        name=it.get("name") or it.get("title") or url,
                        url=url,
                        avatar=it.get("avatar") or it.get("image") or "",
                        description=it.get("description") or "",
                    ))
        return links
    links = []                                          # plain text
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            links.append(Link(name=line, url=line))
    return links


def _load_opml(text: str) -> list[Link]:
    root = ET.fromstring(text)
    links = []
    for el in root.iter("outline"):
        url = el.get("htmlUrl") or el.get("xmlUrl") or ""
        if url:
            links.append(Link(name=el.get("title") or el.get("text") or url, url=url))
    return links


# ---------------------------------------------------------------- fetch ----

def fetch(url: str, timeout: float = 10.0) -> tuple[int, str, bytes, str]:
    """Return (status, final_url, body, content_type). Raises on network error."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.geturl(), resp.read(MAX_BODY), resp.headers.get_content_type()
    except urllib.error.HTTPError as e:
        return e.code, e.geturl() or url, b"", ""


class _FeedFinder(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.feed_href = ""

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag != "link" or self.feed_href:
            return
        a = dict(attrs)
        if a.get("rel") == "alternate" and "xml" in (a.get("type") or "") and a.get("href"):
            self.feed_href = a["href"]


def discover_feed(html: bytes, base_url: str) -> str:
    parser = _FeedFinder()
    try:
        parser.feed(html.decode("utf-8", "ignore"))
    except Exception:
        return ""
    return urllib.parse.urljoin(base_url, parser.feed_href) if parser.feed_href else ""


_DATE_TAGS = ("pubDate", "published", "updated", "date", "{http://purl.org/dc/elements/1.1/}date")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _feed_root(body: bytes) -> ET.Element | None:
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    kind = _local_name(root.tag)
    if kind == "rss" and any(_local_name(el.tag) == "channel" for el in root):
        return root
    if kind == "feed" and root.tag.startswith("{http://www.w3.org/2005/Atom}"):
        return root
    if kind == "RDF" and any(
        el.tag == "{http://purl.org/rss/1.0/}channel" for el in root
    ):
        return root
    return None


def latest_feed_date(body: bytes) -> datetime | None:
    """Newest item date, excluding feed/channel metadata."""
    root = _feed_root(body)
    if root is None:
        return None
    kind = _local_name(root.tag)
    if kind == "rss":
        containers = (el for el in root if _local_name(el.tag) == "channel")
        entries = (item for channel in containers for item in channel
                   if _local_name(item.tag) == "item")
    else:
        entry_tag = "entry" if kind == "feed" else "item"
        entries = (item for item in root if _local_name(item.tag) == entry_tag)
    dates = []
    for entry in entries:
        for el in entry:
            if _local_name(el.tag) in ("pubDate", "published", "updated", "date") and el.text:
                dt = _parse_date(el.text.strip())
                if dt:
                    dates.append(dt)
    return max(dates) if dates else None


def _parse_date(s: str) -> datetime | None:
    try:                                                # RFC 822 (RSS)
        dt = parsedate_to_datetime(s)
        if dt:
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass
    try:                                                # ISO 8601 (Atom)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


# ---------------------------------------------------------------- check ----

def check_link(link: Link, timeout: float = 10.0, now: datetime | None = None) -> Result:
    now = now or datetime.now(timezone.utc)
    r = Result(name=link.name, url=link.url)
    try:
        status, final_url, body, ctype = fetch(link.url, timeout)
    except Exception as e:                              # DNS / TLS / timeout …
        r.problems.append(f"打不开：{type(e).__name__}: {e}")
        return r
    r.status, r.final_url = status, final_url
    if status >= 400:
        r.problems.append(f"站点返回 HTTP {status}")
        return r
    r.ok = True
    if final_url.rstrip("/") != link.url.rstrip("/"):
        r.problems.append(f"跳转到了 {final_url}（友链地址建议更新）")

    if link.avatar:
        try:
            a_status, _, _, a_type = fetch(link.avatar, timeout)
            r.avatar_ok = a_status < 400
            if not r.avatar_ok:
                r.problems.append(f"头像打不开（HTTP {a_status}）")
            elif a_type and not (a_type.startswith("image/") or "svg" in a_type):
                r.avatar_ok = False
                r.problems.append(f"头像不是图片（{a_type}）")
        except Exception as e:
            r.avatar_ok = False
            r.problems.append(f"头像打不开：{e}")

    feed_url = discover_feed(body, final_url) if "html" in ctype or not ctype else ""
    feed_probed = False                     # candidate probing already fetched+validated it
    if not feed_url:
        origin = urllib.parse.urlunparse(urllib.parse.urlparse(final_url)._replace(path="", query="", fragment=""))
        for cand in FEED_CANDIDATES:
            try:
                s, _, b, _ = fetch(origin + cand, timeout)
            except Exception:
                continue
            if s < 400 and _feed_root(b) is not None:
                feed_url = origin + cand
                feed_probed = True
                r.feed_url, r.latest_post = feed_url, _fmt(latest_feed_date(b))
                break
    if feed_url and not r.latest_post and not feed_probed:
        try:
            s, _, b, _ = fetch(feed_url, timeout)
            if s < 400 and _feed_root(b) is not None:
                r.feed_url = feed_url
                dt = latest_feed_date(b)
                if dt:
                    r.latest_post = _fmt(dt)
            elif s < 400:
                r.problems.append(f"RSS 返回的不是有效 Feed：{feed_url}")
            else:
                r.problems.append(f"RSS 打不开（HTTP {s}）：{feed_url}")
        except Exception as e:
            r.problems.append(f"RSS 打不开：{e}")
    if not r.feed_url:
        r.problems.append("没找到 RSS（页面无 alternate 链接，常见路径也探不到）")
    if r.latest_post:
        dt = datetime.fromisoformat(r.latest_post)
        r.days_since_post = (now.date() - dt.date()).days
        if r.days_since_post > 365:
            r.problems.append(f"超过一年没更新（最近 {r.latest_post}）")
    return r


def _fmt(dt: datetime | None) -> str:
    return dt.date().isoformat() if dt else ""


# --------------------------------------------------------------- report ----

def render_markdown(results: list[Result]) -> str:
    today = datetime.now(timezone.utc).date().isoformat()
    alive = sum(1 for r in results if r.ok)
    lines = [
        f"# 友链健康报告 · {today} 🍀",
        "",
        f"共 {len(results)} 条友链，{alive} 条活着，{len(results) - alive} 条打不开。",
        "",
        "| 博客 | 状态 | 头像 | RSS | 最近更新 | 备注 |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        state = f"✅ {r.status}" if r.ok else f"❌ {r.status or '—'}"
        avatar = "—" if r.avatar_ok is None else ("✅" if r.avatar_ok else "❌")
        feed = f"[feed]({r.feed_url})" if r.feed_url else "❌"
        latest = r.latest_post or "—"
        if r.days_since_post is not None:
            latest += f"（{r.days_since_post} 天前）"
        note = "；".join(r.problems) or "一切正常"
        lines.append(f"| [{r.name}]({r.url}) | {state} | {avatar} | {feed} | {latest} | {note} |")
    lines += ["", "由 [blogroll-check](https://github.com/loria-clover/blogroll-check) 生成，作者 Loria 🍀"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="友链健康检查：站点/头像/RSS/最近更新 🍀")
    ap.add_argument("input", help="links.json（Gridea 格式）/ JSON 列表 / OPML / URL 文本文件")
    ap.add_argument("--format", choices=("md", "json"), default="md")
    ap.add_argument("--timeout", type=float, default=10.0)
    ap.add_argument("-o", "--output", help="写到文件而不是 stdout")
    args = ap.parse_args(argv)

    links = load_links(args.input)
    if not links:
        print("没读到任何友链，检查一下输入文件。", file=sys.stderr)
        return 2
    results = [check_link(l, timeout=args.timeout) for l in links]
    out = (json.dumps([asdict(r) for r in results], ensure_ascii=False, indent=2)
           if args.format == "json" else render_markdown(results))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(out)
    else:
        print(out)
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())

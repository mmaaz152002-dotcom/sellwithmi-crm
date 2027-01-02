"""Email block-editor design JSON: validation, compilation to table-based
email HTML (inline CSS, Outlook VML buttons, responsive + dark-mode meta)
and plain text, plus pre-send checks.

Design document (version 1):
  {version, mode: "blocks"|"raw", raw_html, lite: bool,
   settings: {preheader, background, content_background, content_width,
              font_family, text_color, link_color},
   blocks: [item, ...]}
Item is a section {id,type:"section",columns:1..3,cols:[[block..],..],
style,condition} or a single block {id,type,props,style,condition}.
Block types: heading, text (rich HTML), image, button, divider, spacer,
social, product, html (raw import), footer (locked unsubscribe footer).
Condition: {kind:"tag"|"lifecycle", value, negate} — compiled to
<!--crm-cond:...--> markers evaluated per recipient at render/send time
(email_service.evaluate_conditionals). Variables {{name|fallback}} pass
through compilation untouched and are substituted by the shared renderer.
"""
import html
import json
import re
import uuid

BLOCK_TYPES = {"heading", "text", "image", "button", "divider", "spacer",
               "social", "product", "html", "footer"}
FONTS = {
    "arial": "Arial, Helvetica, sans-serif",
    "helvetica": "Helvetica, Arial, sans-serif",
    "georgia": "Georgia, 'Times New Roman', serif",
    "times": "'Times New Roman', Times, serif",
    "verdana": "Verdana, Geneva, sans-serif",
    "tahoma": "Tahoma, Geneva, sans-serif",
    "trebuchet": "'Trebuchet MS', Helvetica, sans-serif",
    "courier": "'Courier New', Courier, monospace",
}
_COLOR = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_URL = re.compile(r"^(https?://|mailto:|tel:|#|/|\{\{)", re.I)
MAX_BLOCKS = 200
MAX_DESIGN_BYTES = 500_000


class DesignError(ValueError):
    pass


def _id(v):
    return str(v)[:64] if v else uuid.uuid4().hex[:12]


def _color(v, default=""):
    v = str(v or "").strip()
    return v if _COLOR.match(v) else default


def _num(v, default, lo, hi):
    try:
        return max(lo, min(hi, int(float(v))))
    except (TypeError, ValueError):
        return default


def _str(v, limit=20000):
    return str(v or "")[:limit]


def _url(v, limit=2000):
    v = str(v or "").strip()[:limit]
    if v and not _URL.match(v):
        raise DesignError(f"URL must start with http://, https://, mailto:, tel: or #: {v[:80]}")
    return v


def _style(raw):
    raw = raw if isinstance(raw, dict) else {}
    align = raw.get("align") if raw.get("align") in {"left", "center", "right"} else "left"
    return {
        "background": _color(raw.get("background")),
        "border_color": _color(raw.get("border_color")),
        "border_width": _num(raw.get("border_width"), 0, 0, 12),
        "radius": _num(raw.get("radius"), 0, 0, 60),
        "padding": _num(raw.get("padding"), 16, 0, 80),
        "align": align,
        "width": _num(raw.get("width"), 0, 0, 1200),  # 0 = auto/full
    }


def _condition(raw):
    if not isinstance(raw, dict) or raw.get("kind") not in {"tag", "lifecycle"}:
        return None
    value = re.sub(r"[^A-Za-z0-9 _.\-]", "", str(raw.get("value") or ""))[:80].strip()
    if not value:
        return None
    return {"kind": raw["kind"], "value": value, "negate": bool(raw.get("negate"))}


def _props(btype, raw):
    raw = raw if isinstance(raw, dict) else {}
    if btype == "heading":
        return {"text": _str(raw.get("text"), 500),
                "level": _num(raw.get("level"), 1, 1, 3),
                "color": _color(raw.get("color")),
                "font_size": _num(raw.get("font_size"), 0, 0, 72)}
    if btype == "text":
        return {"html": _str(raw.get("html"), 100000)}
    if btype == "image":
        src = _url(raw.get("src"))
        alt = _str(raw.get("alt"), 300).strip()
        if src and not alt:
            raise DesignError("Image blocks require alt text (accessibility + image-off clients)")
        return {"src": src, "alt": alt, "href": _url(raw.get("href")),
                "width": _num(raw.get("width"), 0, 0, 1200),
                "media_id": _str(raw.get("media_id"), 64)}
    if btype == "button":
        return {"label": _str(raw.get("label"), 200) or "Learn more",
                "href": _url(raw.get("href")) or "#",
                "background": _color(raw.get("background"), "#007A38"),
                "color": _color(raw.get("color"), "#ffffff"),
                "radius": _num(raw.get("radius"), 8, 0, 40),
                "font_size": _num(raw.get("font_size"), 16, 10, 32)}
    if btype == "divider":
        return {"color": _color(raw.get("color"), "#E5E7EB"),
                "thickness": _num(raw.get("thickness"), 1, 1, 8)}
    if btype == "spacer":
        return {"height": _num(raw.get("height"), 24, 2, 200)}
    if btype == "social":
        links = []
        for item in (raw.get("links") or [])[:8]:
            if isinstance(item, dict) and item.get("url"):
                links.append({"network": _str(item.get("network"), 40) or "Link",
                              "url": _url(item.get("url"))})
        return {"links": links, "color": _color(raw.get("color"), "#2E2E2E")}
    if btype == "product":
        return {"title": _str(raw.get("title"), 300),
                "description": _str(raw.get("description"), 2000),
                "price": _str(raw.get("price"), 100),
                "image_url": _url(raw.get("image_url")),
                "image_alt": _str(raw.get("image_alt"), 300),
                "button_label": _str(raw.get("button_label"), 100),
                "href": _url(raw.get("href")),
                "product_id": _str(raw.get("product_id"), 64)}
    if btype == "html":
        return {"html": _str(raw.get("html"), 200000)}
    if btype == "footer":
        return {"text": _str(raw.get("text"), 1000),
                "address": _str(raw.get("address"), 1000)}
    return {}


def _block(raw):
    if not isinstance(raw, dict) or raw.get("type") not in BLOCK_TYPES:
        raise DesignError(f"Unknown block type: {str(raw.get('type'))[:40] if isinstance(raw, dict) else type(raw).__name__}")
    return {"id": _id(raw.get("id")), "type": raw["type"],
            "props": _props(raw["type"], raw.get("props")),
            "style": _style(raw.get("style")),
            "condition": _condition(raw.get("condition")),
            "locked": raw["type"] == "footer"}


def validate_design(raw) -> dict:
    """Normalize/validate a design document; raises DesignError."""
    if isinstance(raw, str):
        if len(raw) > MAX_DESIGN_BYTES:
            raise DesignError("Design is too large")
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except Exception:
            raise DesignError("design_json must be valid JSON")
    if not isinstance(raw, dict):
        raise DesignError("design_json must be an object")
    if len(json.dumps(raw)) > MAX_DESIGN_BYTES:
        raise DesignError("Design is too large")
    mode = raw.get("mode") if raw.get("mode") in {"blocks", "raw"} else "blocks"
    settings_raw = raw.get("settings") if isinstance(raw.get("settings"), dict) else {}
    font = settings_raw.get("font_family")
    settings = {
        "preheader": _str(settings_raw.get("preheader"), 200),
        "background": _color(settings_raw.get("background"), "#F7F7F7"),
        "content_background": _color(settings_raw.get("content_background"), "#ffffff"),
        "content_width": _num(settings_raw.get("content_width"), 600, 320, 800),
        "font_family": font if font in FONTS else "arial",
        "text_color": _color(settings_raw.get("text_color"), "#2E2E2E"),
        "link_color": _color(settings_raw.get("link_color"), "#007A38"),
    }
    blocks, count = [], 0
    for item in (raw.get("blocks") or [])[:MAX_BLOCKS]:
        if isinstance(item, dict) and item.get("type") == "section":
            cols_raw = item.get("cols") if isinstance(item.get("cols"), list) else []
            n = _num(item.get("columns"), len(cols_raw) or 1, 1, 3)
            cols = []
            for ci in range(n):
                col = cols_raw[ci] if ci < len(cols_raw) and isinstance(cols_raw[ci], list) else []
                parsed = [_block(b) for b in col[:50]]
                count += len(parsed)
                cols.append(parsed)
            blocks.append({"id": _id(item.get("id")), "type": "section",
                           "columns": n, "cols": cols,
                           "style": _style(item.get("style")),
                           "condition": _condition(item.get("condition"))})
        else:
            blocks.append(_block(item))
            count += 1
        if count > MAX_BLOCKS:
            raise DesignError(f"Too many blocks (max {MAX_BLOCKS})")
    return {"version": 1, "mode": mode, "raw_html": _str(raw.get("raw_html"), 400000),
            "lite": bool(raw.get("lite")), "settings": settings, "blocks": blocks}


def design_from_html(body_html: str, lite: bool = False) -> dict:
    """Wrap existing/legacy HTML as a single raw-HTML block design."""
    return validate_design({"mode": "blocks", "lite": lite, "blocks": [
        {"type": "html", "props": {"html": body_html or ""},
         "style": {"padding": 0}}]})


# ---------------- compilation ----------------
def _esc(v):
    return html.escape(str(v or ""), quote=True)


def _style_attr(style, extra=""):
    parts = []
    if style.get("background"):
        parts.append(f"background-color:{style['background']}")
    if style.get("border_width") and style.get("border_color"):
        parts.append(f"border:{style['border_width']}px solid {style['border_color']}")
    if style.get("radius"):
        parts.append(f"border-radius:{style['radius']}px")
    parts.append(f"text-align:{style.get('align', 'left')}")
    if extra:
        parts.append(extra)
    return ";".join(parts)


def _cond_markers(condition):
    if not condition:
        return "", ""
    token = f"{condition['kind']}:{condition['value']}" + (":not" if condition["negate"] else "")
    return f"<!--crm-cond:{token}-->", "<!--/crm-cond-->"


def _rich(html_value, settings):
    from .email_service import sanitize_html
    return sanitize_html(html_value or "")


def _block_html(block, settings):
    t, p, st = block["type"], block["props"], block["style"]
    pad = st["padding"]
    align = st["align"]
    font = FONTS[settings["font_family"]]
    inner = ""
    if t == "heading":
        size = p["font_size"] or {1: 28, 2: 22, 3: 18}[p["level"]]
        color = p["color"] or settings["text_color"]
        inner = (f'<h{p["level"]} style="margin:0;font-family:{font};font-size:{size}px;'
                 f'line-height:1.25;color:{color};text-align:{align}">{_esc(p["text"])}</h{p["level"]}>')
    elif t == "text":
        inner = (f'<div style="font-family:{font};font-size:16px;line-height:1.55;'
                 f'color:{settings["text_color"]};text-align:{align}">{_rich(p["html"], settings)}</div>')
    elif t == "image":
        if p["src"]:
            w = p["width"] or settings["content_width"]
            img = (f'<img src="{_esc(p["src"])}" alt="{_esc(p["alt"])}" width="{w}" '
                   f'style="display:block;width:100%;max-width:{w}px;height:auto;border:0;'
                   f'border-radius:{st["radius"]}px">')
            if p["href"]:
                img = f'<a href="{_esc(p["href"])}" style="text-decoration:none">{img}</a>'
            inner = f'<div align="{align}">{img}</div>'
    elif t == "button":
        href, label = _esc(p["href"]), _esc(p["label"])
        bg, fg, r, fs = p["background"], p["color"], p["radius"], p["font_size"]
        inner = (
            f'<div align="{align}">'
            f'<!--[if mso]><v:roundrect xmlns:v="urn:schemas-microsoft-com:vml" '
            f'href="{href}" style="width:220px;height:48px;v-text-anchor:middle" '
            f'arcsize="{max(1, r * 2)}%" fillcolor="{bg}" strokecolor="{bg}">'
            f'<v:textbox inset="0,0,0,0"><center style="font-family:{font};'
            f'font-size:{fs}px;font-weight:bold;color:{fg}">{label}</center>'
            f'</v:textbox></v:roundrect><![endif]-->'
            f'<!--[if !mso]><!--><a href="{href}" class="crm-btn" '
            f'style="display:inline-block;padding:14px 28px;background-color:{bg};'
            f'color:{fg};font-family:{font};font-size:{fs}px;font-weight:bold;'
            f'text-decoration:none;border-radius:{r}px;mso-hide:all">{label}</a>'
            f'<!--<![endif]--></div>')
    elif t == "divider":
        inner = (f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
                 f'border="0"><tr><td style="border-top:{p["thickness"]}px solid '
                 f'{p["color"]};font-size:0;line-height:0">&nbsp;</td></tr></table>')
    elif t == "spacer":
        inner = (f'<div style="height:{p["height"]}px;line-height:{p["height"]}px;'
                 f'font-size:0">&nbsp;</div>')
    elif t == "social":
        links = " &nbsp; ".join(
            f'<a href="{_esc(l["url"])}" style="color:{p["color"]};font-family:{font};'
            f'font-size:14px;font-weight:bold;text-decoration:none">{_esc(l["network"])}</a>'
            for l in p["links"])
        inner = f'<div align="{align}">{links}</div>'
    elif t == "product":
        parts = []
        if p["image_url"]:
            parts.append(f'<img src="{_esc(p["image_url"])}" alt="{_esc(p["image_alt"] or p["title"])}" '
                         f'style="display:block;width:100%;max-width:520px;height:auto;border:0;border-radius:12px">')
        if p["title"]:
            parts.append(f'<h3 style="margin:14px 0 6px;font-family:{font};font-size:20px;'
                         f'color:{settings["text_color"]}">{_esc(p["title"])}</h3>')
        if p["description"]:
            parts.append(f'<p style="margin:0 0 8px;font-family:{font};font-size:15px;'
                         f'line-height:1.5;color:{settings["text_color"]}">{_esc(p["description"])}</p>')
        if p["price"]:
            parts.append(f'<p style="margin:0 0 12px;font-family:{font};font-size:18px;'
                         f'font-weight:bold;color:{settings["link_color"]}">{_esc(p["price"])}</p>')
        if p["button_label"] and p["href"]:
            btn = {"type": "button", "props": {"label": p["button_label"], "href": p["href"],
                   "background": "#007A38", "color": "#ffffff", "radius": 8, "font_size": 15},
                   "style": {**st, "padding": 0}}
            parts.append(_block_html(btn, settings))
        inner = "".join(parts)
    elif t == "html":
        inner = _rich(p["html"], settings)
    elif t == "footer":
        text = p["text"] or "You are receiving this email because you subscribed or contacted us."
        addr = (f'<br>{_esc(p["address"])}' if p["address"] else "")
        inner = (f'<div data-crm-design-footer="1" style="font-family:{font};font-size:12px;'
                 f'line-height:1.5;color:#777777;text-align:center">{_esc(text)}{addr}</div>')
    open_m, close_m = _cond_markers(block.get("condition"))
    width_attr = f' width="{st["width"]}"' if st.get("width") else ""
    return (f'{open_m}<table role="presentation" width="100%" cellpadding="0" '
            f'cellspacing="0" border="0"><tr><td{width_attr} align="{align}" '
            f'style="{_style_attr(st)};padding:{pad}px">{inner}</td></tr></table>{close_m}')


def _block_text(block):
    from .email_service import html_to_text
    t, p = block["type"], block["props"]
    if t == "heading":
        return p["text"]
    if t == "text":
        return html_to_text(p["html"])
    if t == "image":
        return f'[{p["alt"]}]' + (f' ({p["href"]})' if p["href"] else "") if p["src"] else ""
    if t == "button":
        return f'{p["label"]}: {p["href"]}'
    if t == "divider":
        return "---"
    if t == "spacer":
        return ""
    if t == "social":
        return "\n".join(f'{l["network"]}: {l["url"]}' for l in p["links"])
    if t == "product":
        lines = [p["title"], p["description"], p["price"]]
        if p["button_label"] and p["href"]:
            lines.append(f'{p["button_label"]}: {p["href"]}')
        return "\n".join(x for x in lines if x)
    if t == "html":
        return html_to_text(p["html"])
    if t == "footer":
        return "\n".join(x for x in [p["text"] or
                         "You are receiving this email because you subscribed or contacted us.",
                         p["address"]] if x)
    return ""


def _item_html(item, settings):
    if item["type"] != "section":
        return _block_html(item, settings)
    st = item["style"]
    n = item["columns"]
    col_w = settings["content_width"] // n
    cells = []
    for col in item["cols"]:
        body = "".join(_block_html(b, settings) for b in col) or "&nbsp;"
        cells.append(f'<td class="crm-col" width="{col_w}" valign="top" '
                     f'style="width:{col_w}px;vertical-align:top">{body}</td>')
    open_m, close_m = _cond_markers(item.get("condition"))
    return (f'{open_m}<table role="presentation" width="100%" cellpadding="0" '
            f'cellspacing="0" border="0"><tr><td align="{st["align"]}" '
            f'style="{_style_attr(st)};padding:{st["padding"]}px">'
            f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
            f'border="0"><tr>{"".join(cells)}</tr></table></td></tr></table>{close_m}')


def _item_text(item):
    if item["type"] != "section":
        body = _block_text(item)
        cond = item.get("condition")
    else:
        parts = []
        for col in item["cols"]:
            for b in col:
                txt = _block_text(b)
                if txt:
                    c = b.get("condition")
                    if c:
                        token = f"{c['kind']}:{c['value']}" + (":not" if c["negate"] else "")
                        txt = f"[[crm-cond:{token}]]\n{txt}\n[[/crm-cond]]"
                    parts.append(txt)
        body = "\n\n".join(parts)
        cond = item.get("condition")
    if cond and body:
        token = f"{cond['kind']}:{cond['value']}" + (":not" if cond["negate"] else "")
        body = f"[[crm-cond:{token}]]\n{body}\n[[/crm-cond]]"
    return body


def _has_footer(blocks):
    for item in blocks:
        if item["type"] == "footer":
            return True
        if item["type"] == "section" and any(b["type"] == "footer"
                                             for col in item["cols"] for b in col):
            return True
    return False


def compile_design(raw, lite: bool | None = None) -> dict:
    """Compile design -> {design, html, text, preheader}. Full mode returns a
    complete HTML document and guarantees the locked footer block; lite mode
    (inbox/footer/signature) returns a fragment without footer/preheader."""
    from .email_service import html_to_text, sanitize_html
    design = validate_design(raw)
    is_lite = design["lite"] if lite is None else lite
    settings = design["settings"]
    if design["mode"] == "raw":
        body = sanitize_html(design["raw_html"])
        text = html_to_text(body)
        blocks_html = body
    else:
        blocks = list(design["blocks"])
        if not is_lite and not _has_footer(blocks):
            blocks.append(_block({"type": "footer", "props": {},
                                  "style": {"padding": 20, "align": "center"}}))
            design = {**design, "blocks": blocks}
        blocks_html = "".join(_item_html(item, settings) for item in blocks)
        text = "\n\n".join(x for x in (_item_text(i) for i in blocks) if x.strip())
    if is_lite:
        return {"design": design, "html": blocks_html, "text": text,
                "preheader": settings["preheader"]}
    font = FONTS[settings["font_family"]]
    width = settings["content_width"]
    preheader = settings["preheader"]
    pre_html = ""
    if preheader:
        pre_html = (f'<div style="display:none;font-size:1px;line-height:1px;max-height:0;'
                    f'max-width:0;opacity:0;overflow:hidden;mso-hide:all">'
                    f'{_esc(preheader)}&nbsp;&zwnj;&nbsp;&zwnj;&nbsp;&zwnj;</div>')
    css = ("body{margin:0;padding:0;-webkit-text-size-adjust:100%}"
           "img{border:0;height:auto;line-height:100%;outline:none;text-decoration:none}"
           "table{border-collapse:collapse!important}"
           f"a{{color:{settings['link_color']}}}"
           "@media only screen and (max-width:620px){"
           ".crm-wrap{width:100%!important;max-width:100%!important}"
           ".crm-col{display:block!important;width:100%!important;max-width:100%!important}}"
           "@media (prefers-color-scheme:dark){"
           ".crm-body{background-color:#1c1c1c!important}"
           ".crm-content{background-color:#2e2e2e!important}}")
    doc = (
        '<!DOCTYPE html><html lang="en" xmlns="http://www.w3.org/1999/xhtml" '
        'xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:o="urn:schemas-microsoft-com:office:office"><head>'
        '<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="color-scheme" content="light dark">'
        '<meta name="supported-color-schemes" content="light dark">'
        f'<title>{_esc(preheader or "Email")}</title>'
        f'<style>{css}</style></head>'
        f'<body class="crm-body" style="margin:0;padding:0;background-color:{settings["background"]};'
        f'font-family:{font};color:{settings["text_color"]}">'
        f'{pre_html}'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="background-color:{settings["background"]}"><tr><td align="center" '
        f'style="padding:24px 12px">'
        f'<table role="presentation" class="crm-wrap" width="{width}" cellpadding="0" '
        f'cellspacing="0" border="0" style="width:{width}px;max-width:{width}px;'
        f'background-color:{settings["content_background"]};border-radius:16px">'
        f'<tr><td class="crm-content" style="background-color:{settings["content_background"]};'
        f'border-radius:16px">{blocks_html}</td></tr></table>'
        '</td></tr></table></body></html>')
    return {"design": design, "html": sanitize_html(doc), "text": text,
            "preheader": preheader}


# ---------------- checks ----------------
SPAM_WORDS = ["free money", "act now", "limited time", "buy now", "click here",
              "guarantee", "no risk", "winner", "cash bonus", "100% free",
              "urgent", "!!!", "$$$"]


def subject_checks(subject: str) -> list[dict]:
    warnings = []
    s = (subject or "").strip()
    if not s:
        warnings.append({"level": "warning", "code": "subject_empty",
                         "message": "Subject is empty"})
    if len(s) > 60:
        warnings.append({"level": "warning", "code": "subject_long",
                         "message": f"Subject is {len(s)} characters — over 60 may be cut off on mobile"})
    if len(s) > 100:
        warnings.append({"level": "error", "code": "subject_too_long",
                         "message": "Subject is over 100 characters"})
    letters = [c for c in s if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.6 and len(letters) > 8:
        warnings.append({"level": "warning", "code": "subject_caps",
                         "message": "Subject is mostly ALL CAPS — spam filters dislike this"})
    low = s.lower()
    for word in SPAM_WORDS:
        if word in low:
            warnings.append({"level": "warning", "code": "subject_spam_word",
                             "message": f'Subject contains spam-trigger phrase "{word}"'})
    if s.count("!") > 1:
        warnings.append({"level": "warning", "code": "subject_exclamation",
                         "message": "Multiple exclamation marks in subject"})
    return warnings


def _luminance(hex_color):
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) < 6:
        return None
    try:
        rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        return None
    rgb = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def contrast_ratio(fg, bg):
    l1, l2 = _luminance(fg or ""), _luminance(bg or "")
    if l1 is None or l2 is None:
        return None
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def _iter_blocks(blocks):
    for item in blocks:
        if item["type"] == "section":
            for col in item["cols"]:
                yield from col
        else:
            yield item


def design_checks(design: dict, compiled_html: str, subject: str = "") -> dict:
    """Pre-send checks: links (syntax/placeholder — never fetched server-side,
    SSRF), image alt/size, HTML size, contrast, heading order, subject."""
    warnings = subject_checks(subject)
    links = []
    for m in re.finditer(r'href="([^"]*)"', compiled_html or ""):
        url = html.unescape(m.group(1))
        if url.startswith("mailto:") or url.startswith("tel:") \
                or re.match(r"^\{\{\s*smart_link:[a-z0-9][a-z0-9-]*"
                            r"\s*\}\}$", url):
            # Smart-link placeholder: substituted with the per-contact
            # signed URL at send time, not a leftover placeholder.
            status = "ok"
        elif url in {"", "#"} or "example.com" in url or url.startswith("{{"):
            status = "placeholder"
        elif re.match(r"^https?://[^\s/]+\.[^\s/]+", url):
            status = "ok"
        elif url.startswith("/") or url.startswith("#"):
            status = "relative"
        else:
            status = "invalid"
        links.append({"url": url, "status": status})
    seen_bad = set()
    for link in links:
        if link["status"] in {"placeholder", "invalid"} and link["url"] not in seen_bad:
            seen_bad.add(link["url"])
            warnings.append({"level": "warning", "code": "link_" + link["status"],
                             "message": f'Link looks {link["status"]}: {link["url"][:100] or "(empty)"}'})
        if link["status"] == "relative":
            warnings.append({"level": "warning", "code": "link_relative",
                             "message": f'Relative link will not work in email: {link["url"][:100]}'})
    headings = []
    for block in _iter_blocks(design["blocks"]):
        p = block["props"]
        if block["type"] == "heading":
            headings.append(p["level"])
            if not p["text"].strip():
                warnings.append({"level": "warning", "code": "heading_empty",
                                 "message": "A heading block is empty"})
        if block["type"] == "image":
            if p["src"] and not p["alt"]:
                warnings.append({"level": "error", "code": "image_alt",
                                 "message": "Image is missing alt text"})
            if p["width"] and p["width"] > 600:
                warnings.append({"level": "warning", "code": "image_wide",
                                 "message": f'Image width {p["width"]}px exceeds the 600px email width'})
            if p["src"].startswith("http://"):
                warnings.append({"level": "warning", "code": "image_http",
                                 "message": "Image uses http:// — some clients block mixed content; use https://"})
        if block["type"] == "button":
            ratio = contrast_ratio(p["color"], p["background"])
            if ratio is not None and ratio < 4.5:
                warnings.append({"level": "warning", "code": "contrast_button",
                                 "message": f'Button text contrast is {ratio}:1 (aim for 4.5:1)'})
        if block["type"] == "product" and p["image_url"] and not p["image_alt"] and not p["title"]:
            warnings.append({"level": "warning", "code": "image_alt",
                             "message": "Product image is missing alt text"})
    if headings and headings[0] != 1:
        warnings.append({"level": "warning", "code": "heading_order",
                         "message": "First heading is not H1 — heading order helps screen readers"})
    for prev, cur in zip(headings, headings[1:]):
        if cur > prev + 1:
            warnings.append({"level": "warning", "code": "heading_order",
                             "message": f"Heading level jumps from H{prev} to H{cur}"})
            break
    settings = design["settings"]
    ratio = contrast_ratio(settings["text_color"], settings["content_background"])
    if ratio is not None and ratio < 4.5:
        warnings.append({"level": "warning", "code": "contrast_text",
                         "message": f'Body text contrast is {ratio}:1 (aim for 4.5:1)'})
    size_kb = round(len((compiled_html or "").encode()) / 1024, 1)
    if size_kb > 100:
        warnings.append({"level": "warning", "code": "html_size",
                         "message": f"HTML is {size_kb} KB — Gmail clips messages over ~102 KB"})
    preheader = settings["preheader"]
    if preheader and len(preheader) > 100:
        warnings.append({"level": "warning", "code": "preheader_long",
                         "message": "Preheader is over 100 characters and will be cut off"})
    if not preheader and not design.get("lite"):
        warnings.append({"level": "info", "code": "preheader_missing",
                         "message": "No preheader set — inbox preview text will be taken from the body"})
    return {"warnings": warnings, "links": links, "html_size_kb": size_kb,
            "contrast_text": ratio}


def starter_templates() -> list[dict]:
    def sec(blocks, columns=1, padding=8):
        return {"type": "section", "columns": columns,
                "cols": [blocks] if columns == 1 else blocks,
                "style": {"padding": padding}}
    def h(text, level=1):
        return {"type": "heading", "props": {"text": text, "level": level},
                "style": {"padding": 8, "align": "left"}}
    def t(html_value):
        return {"type": "text", "props": {"html": html_value},
                "style": {"padding": 8, "align": "left"}}
    def btn(label):
        return {"type": "button", "props": {"label": label, "href": "https://example.com"},
                "style": {"padding": 12, "align": "left"}}
    footer = {"type": "footer", "props": {"text": "", "address": ""},
              "style": {"padding": 20, "align": "center"}}
    base = {"version": 1, "mode": "blocks", "lite": False}
    return [
        {"key": "announcement", "name": "Announcement",
         "subject": "Big news from {{business_name}}",
         "design": {**base, "settings": {"preheader": "We have something new to share"},
                    "blocks": [sec([h("We have big news, {{first_name|there}}!"),
                                    t("<p>We are excited to share our latest update with you.</p>"),
                                    btn("See what's new")]), footer]}},
        {"key": "newsletter", "name": "Newsletter",
         "subject": "{{business_name}} monthly update",
         "design": {**base, "settings": {"preheader": "Your monthly roundup"},
                    "blocks": [sec([h("This month at {{business_name}}"),
                                    t("<p>Hi {{first_name|there}}, here is what happened this month.</p>")]),
                               sec([[h("Story one", 2), t("<p>Summary of the first story.</p>")],
                                    [h("Story two", 2), t("<p>Summary of the second story.</p>")]],
                                   columns=2),
                               sec([btn("Read the full update")]), footer]}},
        {"key": "product_launch", "name": "Product launch",
         "subject": "Introducing our newest product",
         "design": {**base, "settings": {"preheader": "Now available"},
                    "blocks": [sec([h("Introducing something new"),
                                    {"type": "product",
                                     "props": {"title": "Product name",
                                               "description": "What it does and why it matters.",
                                               "price": "€29/month",
                                               "button_label": "Get started",
                                               "href": "https://example.com"},
                                     "style": {"padding": 12, "align": "left"}}]), footer]}},
        {"key": "cold_plain", "name": "Cold email (plain)",
         "subject": "Quick question, {{first_name}}",
         "design": {**base, "settings": {"preheader": "", "background": "#ffffff",
                                         "content_background": "#ffffff"},
                    "blocks": [sec([t("<p>Hi {{first_name|there}},</p>"
                                      "<p>I noticed {{company}} might benefit from what we do. "
                                      "Open to a short call this week?</p>"
                                      "<p>Best,<br>{{sender_name}}</p>")], padding=4),
                               footer]}},
    ]

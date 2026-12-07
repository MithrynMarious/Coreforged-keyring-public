"""The progress page every product shares: one local HTML file, in the look of EOM's page, built from a model of sections,
steps and what waits on the owner.

A product keeps its own content: its sections and steps, where the buyer stands, and its words. This module holds the look
(STYLE and the marks), the page itself (render) and what the phased products (Digital Analytics Manager, Paid Media Manager)
share: a model made from their phases, the status line that names the page, and the first opening of it. The page is a file
on the buyer's computer: no script, nothing fetched, every value escaped, and it shows none of the buyer's answers.
"""
from __future__ import annotations

import html
import importlib.util
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

PAGE_NAME = "progress.html"  # the page's name, beside the product's journey file
STATUSES = ("done", "partly done", "skipped", "next", "not started")

# Each status's label and what it means. "Later" is a section not started yet.
LABELS = {"done": ("Done", "Finished, with its proof recorded."),
          "partly done": ("Partly done", "Some of it ran. What's left is listed."),
          "skipped": ("Skipped", "Left out on purpose. You can come back to it."),
          "next": ("Next", "The section to do next."), "not started": ("Later", "Not started.")}

# The page's look: a parchment ground, a navy frame and gold for what's done, in a light and a dark scheme. The CSP allows no
# font, image or script, so every mark is inline SVG or a CSS shape. Only transform and opacity ever animate, and only for a
# reader who hasn't asked for less motion.
STYLE = """
:root{color-scheme:light dark;
--ground:#efe4c6;--paper:#fcf6e4;--paper-2:#f4ead0;--ink:#1d2536;--muted:#4b5366;--dim:#5f6572;--line:#c4b389;--ring:#56617c;
--frame:#1a3260;--on-frame:#fcf6e4;--gold:#d9a421;--done-ink:#14274f;--badge:#1a3260;--on-badge:#fcf6e4;
--bar:#1a3260;--on-bar:#fcf6e4;--glow:rgba(217,164,33,.55);--focus:#1a3260;--shadow:rgba(26,50,96,.3);
--serif:"Iowan Old Style","Palatino Linotype",Palatino,"Book Antiqua",Georgia,serif;
--sans:system-ui,-apple-system,"Segoe UI",sans-serif;
--t-sm:clamp(.875rem,.82rem + .25vw,1rem);--t-base:clamp(1rem,.95rem + .3vw,1.125rem);
--t-xl:clamp(1.5rem,1.1rem + 1.6vw,2.125rem);--t-hero:clamp(1.875rem,1.1rem + 3.4vw,3rem);
--pad:clamp(1.25rem,4vw,2.25rem);--r:.5rem;--ease:cubic-bezier(.16,1,.3,1)}
@media (prefers-color-scheme:dark){:root{
--ground:#0e1526;--paper:#17213a;--paper-2:#1e2a48;--ink:#efe6cf;--muted:#b7bfcf;--dim:#a0a8ba;--line:#3a4a74;--ring:#8d9ac0;
--frame:#d9a421;--on-frame:#0e1526;--gold:#e0b03a;--done-ink:#0e1526;--badge:#0e1526;--on-badge:#f1d083;
--bar:#070c18;--on-bar:#efe6cf;--glow:rgba(224,176,58,.5);--focus:#f1d083;--shadow:rgba(2,6,16,.75)}}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background-color:var(--ground);background-image:radial-gradient(60rem 24rem at 50% 0,var(--paper-2),transparent 70%);
background-repeat:no-repeat;color:var(--ink);font:var(--t-base)/1.55 var(--sans);overflow-wrap:break-word}
h2,h3,p,ol,ul{margin-top:0}
a:focus-visible,.scroll:focus-visible{outline:3px solid var(--focus);outline-offset:3px}
.sr{position:absolute;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
.score{display:flex;justify-content:space-between;gap:1rem;padding:.55rem 1rem;background:var(--bar);color:var(--on-bar);
border-bottom:3px solid var(--gold);font:600 var(--t-sm)/1.3 var(--sans);letter-spacing:.06em;font-variant-numeric:tabular-nums}
.score span{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.score .site{margin-left:auto}
.page{max-width:50rem;margin:0 auto;padding:clamp(1.25rem,4vw,2.5rem) 1rem 4rem}
.window{padding:6px;border:4px solid var(--frame);border-radius:1rem;background:var(--paper);
box-shadow:0 1.5rem 2.5rem -1.25rem var(--shadow),0 .25rem .75rem -.25rem var(--shadow)}
.frame{border:2px solid var(--frame);border-radius:.6rem;overflow:hidden}
.bar{display:flex;align-items:center;justify-content:center;gap:.75rem;padding:.6rem 1rem;background:var(--frame);color:var(--on-frame)}
.bar h1{margin:0;font:700 var(--t-base)/1.2 var(--serif);letter-spacing:.05em}
.bar svg{flex:none;width:.9rem;height:.9rem;fill:currentColor}
.inner{padding:var(--pad)}
.welcome{margin:0 0 .5rem;text-align:center;font:700 var(--t-xl)/1.15 var(--serif);letter-spacing:-.01em}
.dateline p{margin:0 0 1.25rem;text-align:center;color:var(--muted);font-size:var(--t-sm)}
.emblem{position:relative;isolation:isolate;width:7.5rem;margin:0 auto .75rem}
.emblem::before{content:"";position:absolute;z-index:-1;inset:-1.75rem -2.5rem;background:radial-gradient(closest-side,var(--glow),transparent)}
.medal{display:block;width:100%;height:auto}
.medal .rb{fill:var(--frame)}
.medal .md{fill:var(--gold);stroke:var(--frame);stroke-width:4}
.medal .mr{fill:none;stroke:var(--frame);stroke-width:2;stroke-dasharray:2 4;stroke-linecap:round}
.medal .mk{fill:none;stroke:var(--done-ink);stroke-width:7;stroke-linecap:round;stroke-linejoin:round}
.medal.soon .md{fill:var(--paper-2);stroke-dasharray:6 5}
.medal .st{fill:var(--frame)}
.spark{position:absolute;width:1.25rem;height:1.25rem;fill:var(--gold);stroke:var(--frame);stroke-width:1.5}
.sp1{top:-.1rem;left:-1.1rem}
.sp2{top:1.2rem;right:-1.6rem;width:.9rem;height:.9rem}
.sp3{bottom:1.6rem;left:-1.8rem;width:.8rem;height:.8rem}
.headline{margin:0 0 .35rem;text-align:center;font:700 var(--t-hero)/1.08 var(--serif);letter-spacing:-.02em;text-wrap:balance}
.latest,.thanks,.proofline,.notice{max-width:34rem;margin-inline:auto;text-align:center}
.latest{margin-bottom:.75rem;color:var(--muted);font-size:var(--t-sm);font-weight:600}
.thanks{margin-bottom:1rem;font:italic var(--t-base)/1.5 var(--serif)}
.proofline{margin-bottom:0;padding:.6rem 0;border-block:1px solid var(--line);font-size:var(--t-sm)}
.notice{margin-bottom:0;font-size:var(--t-base)}
.stand{display:grid;gap:1.25rem 2rem;grid-template-columns:repeat(auto-fit,minmax(14rem,1fr));margin:1.75rem calc(var(--pad)*-1) calc(var(--pad)*-1);
padding:1.25rem var(--pad) 1.5rem;background:var(--paper-2);border-top:2px solid var(--frame)}
.stand h2{margin:0 0 .25rem;font:700 .8125rem/1.2 var(--sans);letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.stand p{margin:0;font:600 var(--t-base)/1.45 var(--serif)}
h2{margin:3rem 0 1rem;font:700 var(--t-xl)/1.15 var(--serif);letter-spacing:-.01em}
h2::after{content:"";display:block;width:4rem;height:5px;margin-top:.5rem;border-block:1px solid var(--frame)}
.headline::after,.stand h2::after,.about h2::after{display:none}
.eyebrow{margin:0 0 .75rem;font:700 .8125rem/1.2 var(--sans);letter-spacing:.14em;text-transform:uppercase;color:var(--muted)}
.trail{margin-top:2.25rem;text-align:center}
.trail ol{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:1rem .25rem;margin:0;padding:0;list-style:none}
.stone a{display:block;color:inherit;text-decoration:none;border-radius:var(--r)}
.disc{position:relative;display:grid;place-items:center;width:min(2.75rem,100%);aspect-ratio:1;margin:0 auto;border:2px solid var(--ring);
border-radius:50%;background:var(--paper);color:var(--muted);font:700 1rem/1 var(--serif)}
.badge{position:absolute;top:-.45rem;right:-.45rem;width:1.3rem;height:1.3rem;padding:.17rem;border-radius:50%;background:var(--badge);color:var(--on-badge)}
.badge path,.node path{fill:none;stroke:currentColor;stroke-width:4;stroke-linecap:round;stroke-linejoin:round}
.badge circle{fill:none;stroke:currentColor;stroke-width:3}
.badge .half{fill:currentColor;stroke:none}
.cap{display:block;margin-top:.35rem;font:600 .75rem/1.15 var(--sans);color:var(--muted)}
.stone.done .disc{background:var(--gold);border-color:var(--frame);color:var(--done-ink)}
.stone.partly-done .disc{border-color:var(--frame);color:var(--ink)}
.stone.skipped .disc{border-style:dashed;color:var(--dim)}
.stone.is-next .disc{border:3px solid var(--frame);box-shadow:0 0 0 .3rem var(--glow);color:var(--ink)}
.stone a:hover .disc{border-color:var(--ink)}
.legend{display:grid;gap:.5rem .75rem;grid-template-columns:repeat(auto-fit,minmax(17rem,1fr));margin:0 0 1.5rem;padding:0;list-style:none;font-size:var(--t-sm)}
.legend li{display:flex;align-items:center;gap:.6rem;padding:.2rem 0}
.legend li::before{content:"";flex:none;width:1.1rem;height:1.1rem;border:2px solid var(--ring);border-radius:50%}
.legend li:nth-child(1)::before{background:var(--gold);border-color:var(--frame)}
.legend li:nth-child(2)::before{background:linear-gradient(90deg,var(--gold) 50%,transparent 50%);border-color:var(--frame)}
.legend li:nth-child(3)::before{border-style:dashed}
.legend li:nth-child(4)::before{border-color:var(--frame);box-shadow:0 0 0 .15rem var(--glow)}
.part{margin:0 0 1rem;padding:1rem 1.1rem 1.1rem;border:1px solid var(--line);border-left:6px solid var(--ring);border-radius:var(--r);background:var(--paper)}
.part.done,.part.partly-done{border-left-color:var(--gold)}
.part.skipped{border-left-style:dashed;color:var(--dim)}
.part.is-next{border-color:var(--frame);border-left-color:var(--frame);box-shadow:0 0 0 .25rem var(--glow)}
.part h3{display:flex;align-items:flex-start;gap:.6rem;margin:0 0 .5rem;font:700 1.1875rem/1.3 var(--serif)}
.i{flex:none;width:1.4rem;height:1.4rem;margin-top:.1rem}
.i .r{fill:none;stroke:var(--ring);stroke-width:2}
.part.is-next .i .r,.part.partly-done .i .r{stroke:var(--frame)}
.i .d{fill:var(--gold);stroke:var(--frame);stroke-width:2}
.i .m{fill:none;stroke:var(--done-ink);stroke-width:3;stroke-linecap:round;stroke-linejoin:round}
.i .f{fill:var(--gold)}
.i .c{fill:var(--frame)}
.i .dash{stroke-dasharray:3 3;stroke:var(--dim)}
.i .m2{fill:none;stroke:var(--dim);stroke-width:2.5;stroke-linecap:round}
.part>p{margin:.25rem 0;font-size:var(--t-sm)}
.part ol{display:grid;gap:.4rem;margin:.6rem 0 0;padding:0;list-style:none}
.part li{display:grid;grid-template-columns:1.6rem 1fr;gap:.6rem;align-items:start;font-size:var(--t-sm)}
.part li::before{content:attr(value);display:grid;place-items:center;width:1.5rem;height:1.5rem;border:2px solid var(--ring);border-radius:50%;
font:700 .75rem/1 var(--sans);color:var(--muted)}
.part li.done::before{background:var(--gold);border-color:var(--frame);color:var(--done-ink)}
.part li.partly-done::before{border:3px solid var(--gold);box-shadow:0 0 0 1px var(--frame);color:var(--ink)}
.part li.skipped::before{border-style:dashed;color:var(--dim)}
.setup .count{margin-bottom:.25rem;font-weight:700}
.setup .note{margin-bottom:0;color:var(--muted);font-size:var(--t-sm)}
.track{display:grid;gap:1.25rem;margin:1.25rem 0 0;padding:0;list-style:none}
.track li{position:relative;display:grid;align-content:start;grid-template-columns:2.25rem 1fr;gap:.75rem}
.track li:not(:last-child)::after{content:"";position:absolute;left:1.0625rem;top:2.25rem;bottom:-1.25rem;width:2px;background:var(--line)}
.node{display:grid;place-items:center;width:2.25rem;height:2.25rem;border:2px solid var(--ring);border-radius:50%;background:var(--paper);
color:var(--muted);font:700 1rem/1 var(--serif)}
.node svg{width:1.1rem;height:1.1rem}
.track li.done .node{background:var(--gold);border-color:var(--frame);color:var(--done-ink)}
.what{display:block;font-weight:600}
.tag{display:inline-block;margin-top:.25rem;padding:.05rem .6rem;border:1px solid var(--frame);border-radius:999px;font:700 .75rem/1.5 var(--sans);
letter-spacing:.04em}
.proof{display:block;margin-top:.25rem;color:var(--muted);font-size:var(--t-sm)}
.waiting ul{display:grid;gap:.5rem;margin:0;padding:0;list-style:none}
.waiting li{padding:.7rem 1rem;border:2px solid var(--frame);border-left-width:8px;border-radius:var(--r);background:var(--paper-2)}
.changes h3{margin:1.5rem 0 .5rem;font:700 1.1875rem/1.3 var(--serif)}
.changes>p{margin:0;padding:1rem;border:1px dashed var(--ring);border-radius:var(--r);background:var(--paper);color:var(--muted)}
.scroll{overflow-x:auto;border:1px solid var(--line);border-radius:var(--r);background:var(--paper)}
table{width:100%;border-collapse:collapse;font-size:var(--t-sm)}
th,td{padding:.5rem;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{background:var(--frame);color:var(--on-frame);font:700 .8125rem/1.3 var(--serif);white-space:nowrap;overflow-wrap:normal}
td{border-top:1px solid var(--line)}
tr:nth-child(even) td{background:var(--paper-2)}
.about{margin-top:3rem;padding-top:1rem;border-top:4px double var(--line);color:var(--muted);font-size:var(--t-sm)}
.about h2{margin:0 0 .5rem;font-size:var(--t-base)}
.about p{max-width:40rem;margin:0}
@media (min-width:44rem){
th,td{padding:.6rem .8rem}
th{font-size:var(--t-sm);letter-spacing:.04em}
.trail ol{display:flex;flex-wrap:wrap;justify-content:center;gap:1rem .35rem}
.stone{width:3.3rem}
.track{grid-template-columns:repeat(4,1fr);gap:1.25rem}
.track li{grid-template-columns:1fr;gap:.6rem}
.track li:not(:last-child)::after{left:2.75rem;right:-1.25rem;top:1.0625rem;bottom:auto;width:auto;height:2px}}
@media (prefers-reduced-motion:no-preference){
@keyframes ping{0%{transform:scale(1);opacity:.8}100%{transform:scale(1.5);opacity:0}}
@keyframes twinkle{0%,100%{opacity:.3;transform:scale(.7)}50%{opacity:1;transform:scale(1.15)}}
.is-next .disc::after{content:"";position:absolute;inset:-.4rem;border:2px solid var(--gold);border-radius:50%;animation:ping 2s var(--ease) infinite}
.spark{animation:twinkle 2.6s cubic-bezier(.65,0,.35,1) infinite}
.sp2{animation-delay:.9s}
.sp3{animation-delay:1.7s}
html{scroll-behavior:smooth}}
"""

STAR_PATH = "M12 1c1 7 4 10 11 11-7 1-10 4-11 11-1-7-4-10-11-11 7-1 10-4 11-11z"
STAR = f'<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="{STAR_PATH}"/></svg>'
SPARKS = "".join(f'<svg class="spark sp{n}" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="{STAR_PATH}"/></svg>'
                 for n in (1, 2, 3))
CHECK = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M6 12.5l4 4L18 8"/></svg>'
BADGE = CHECK.replace("<svg ", '<svg class="badge" ')
BADGE_HALF = ('<svg class="badge" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><circle cx="12" cy="12" r="8"/>'
              '<path class="half" d="M12 4a8 8 0 0 1 0 16z"/></svg>')
MEDAL = ('<svg class="medal" viewBox="0 0 96 116" aria-hidden="true" focusable="false">'
         '<path class="rb" d="M30 66 14 108l17-9 10 13 9-42z"/><path class="rb" d="M66 66 82 108l-17-9-10 13-9-42z"/>'
         '<circle class="md" cx="48" cy="42" r="36"/><circle class="mr" cx="48" cy="42" r="28"/>'
         '<path class="mk" d="M33 43l10 10 20-23"/></svg>')
MEDAL_SOON = ('<svg class="medal soon" viewBox="0 0 96 116" aria-hidden="true" focusable="false">'
              '<circle class="md" cx="48" cy="42" r="36"/>'
              '<path class="st" d="M48 20l6.5 13.2 14.5 2.1-10.5 10.3 2.5 14.5L48 53.2 35 60.1l2.5-14.5L27 35.3l14.5-2.1z"/></svg>')
# One small mark for each status, drawn in the section's heading.
ICONS = {status: f'<svg class="i" viewBox="0 0 24 24" aria-hidden="true" focusable="false">{shapes}</svg>' for status, shapes in {
    "done": '<circle class="d" cx="12" cy="12" r="10"/><path class="m" d="M7 12.5l3.5 3.5L17 8.5"/>',
    "partly done": '<circle class="r" cx="12" cy="12" r="10"/><path class="f" d="M12 2a10 10 0 0 1 0 20z"/>',
    "skipped": '<circle class="r dash" cx="12" cy="12" r="10"/><path class="m2" d="M8 12h8"/>',
    "next": '<circle class="r" cx="12" cy="12" r="10"/><circle class="c" cx="12" cy="12" r="4"/>',
    "not started": '<circle class="r" cx="12" cy="12" r="10"/>'}.items()}


def render(m: dict, words: dict, labels: dict = LABELS) -> str:
    """One static page: no scripts, nothing loaded from anywhere, and every value escaped. `words` is the product's own
    text (every key EOM's page words have); a product with no proof lines or no change log leaves those words empty, and the
    page leaves those parts out."""
    e = lambda value: html.escape(str(value), quote=True)
    cls = lambda status: e(status.replace(" ", "-"))
    sections = m["sections"]
    total = len(sections)
    done = sum(s["status"] == "done" for s in sections)
    skipped = sum(s["status"] == "skipped" for s in sections)
    site = m.get("site") or ""
    unread = bool(m.get("unreadable")) or not sections  # no section could be read, so the counts would read "0 of 0"
    upcoming = None if unread else next((s for s in sections if s["id"] == m["next"]), None)
    end = words.get("end") or {}  # a product's send-off: its words, written into the page once the model says the walk is complete
    send_off = bool(end) and bool(m.get("complete")) and not unread
    out = ["<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
           "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">",
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<meta name="color-scheme" content="light dark">', f"<title>{e(words['title'])}</title>",
           f"<style>{STYLE}{extra_css(m, words)}{identity_css(m)}</style>", f"</head>{body_tag(m)}"]
    if site or not unread or m.get("identity"):  # the running score on the left, the product's identity, the site on the right
        out.append('<header class="score">' + ("" if unread else f"<span>{e(words['score'].format(done=done, total=total))}</span>")
                   + identity_chip(m) + (f'<span class="site">{e(site)}</span>' if site else "") + "</header>")
    out += ['<main class="page">', '<article class="window"><div class="frame">',
            f'<div class="bar">{STAR}<h1>{e(words["title"])}</h1>{STAR}</div>', '<div class="inner">']
    if unread:
        out.append(f'<p class="notice">{e(words["unreadable"])}</p>')
    else:
        summary = words["summary"].format(done=done, total=total, updated=m.get("updated", ""))
        # The newest finished section has the latest "at" among the done ones. On a tie, or with none recorded, the later one.
        newest = max(((str(s.get("at") or ""), i) for i, s in enumerate(sections) if s["status"] == "done"), default=None)
        latest = sections[newest[1]] if newest else None
        moment = ("cheer_all" if done == total else "cheer_first" if done == 1 else
                  "cheer_half" if done == (total + 1) // 2 else "cheer")
        if not latest and words.get("welcome"):  # nothing finished yet: a welcome at the top of the card, above the count
            out.append(f'<p class="welcome">{e(words["welcome"])}</p>')
        refresh = f'<p>{e(words["refresh"])}</p>' if words.get("refresh") else ""  # a product may say how to see the page's latest
        out += [f'<div class="dateline"><p>{e((site + ". " if site else "") + summary)}</p>{refresh}</div>',
                '<div class="emblem">' + (MEDAL if latest else MEDAL_SOON) + SPARKS + "</div>"]
        if latest:
            out += [f'<h2 class="headline">{e(end["headline"] if send_off else words[moment])}</h2>',
                    f'<p class="latest">{e(words["latest"].format(**latest))}</p>', f'<p class="thanks">{e(words["thanks"])}</p>']
            if words["proof"]:
                out.append(f'<p class="proofline">{e(words["proof"])} {e(latest.get("proof") or words["no_proof"])}</p>')
        else:  # nothing finished yet: a welcome in place of a cheer
            out += [f'<h2 class="headline">{e(words["start"])}</h2>', f'<p class="thanks">{e(words["start_text"])}</p>']
        standing = words["standing"].format(done=done, total=total, skipped=skipped)
        out += ['<div class="stand">', f"<div><h2>{e(words['where'])}</h2><p>{e(standing)}</p></div>"]
        if upcoming:  # once every section is done or skipped, nothing is next
            out.append(f"<div><h2>{e(words['next'])}</h2><p>{e(words['next_text'].format(**upcoming))}</p></div>")
        out.append("</div>")
    out.append("</div></div></article>")
    if send_off:
        out += send_off_html(m, end)

    def stone(section):  # one stone of the trail: its number, its status, and a link to its section below
        status, is_next = section["status"], section["id"] == m["next"]
        label = labels[status][0] + (f", {labels['next'][0]}" if is_next and status != "next" else "")
        caption = labels["next"][0] if is_next else labels[status][0] if status in ("skipped", "partly done") else ""
        return (f'<li class="stone {cls(status)}{" is-next" if is_next else ""}"><a href="#section-{e(section["id"])}">'
                f'<span class="sr">{e(words["stone"].format(id=section["id"], label=label))}</span>'
                f'<span class="disc" aria-hidden="true">{e(section["id"])}{BADGE if status == "done" else BADGE_HALF if status == "partly done" else ""}</span>'
                + (f'<span class="cap" aria-hidden="true">{e(caption)}</span>' if caption else "") + "</a></li>")

    def line(s):  # one step: its title and label, and, for a product that gives them, its day, a mark where the walk stands and its question
        text = (e(s["title"]) + ("" if s["status"] == "not started" else f" — {e(labels.get(s['status'], labels['not started'])[0])}")
                + (f", {e(s['date'])}" if s.get("date") else "") + (f" ({e(s['proof'])})" if s.get("proof") else "")
                + (f' <span class="here">{e(words["here"])}</span>' if s.get("current") and words.get("here") else "")
                + (f'<span class="ask">{e(words["asks"])} {e(s["question"])}</span>' if s.get("question") and words.get("asks") else ""))
        if s.get("current") or s.get("question") or s.get("date"):  # the item is a grid: what a step adds goes in the one cell with its text
            text = f"<span>{text}</span>"
        return (f'<li value="{e(s["id"])}" class="{cls(s["status"])}{" is-current" if s.get("current") else ""}"'
                + (' aria-current="step"' if s.get("current") else "") + f">{text}</li>")

    def listed(steps):  # each step keeps the guide's own number, and a label only once it has its own mark
        items = [line(s) for s in steps]
        return ["<ol>", *items, "</ol>"] if items else []

    if not unread:
        out += ['<nav class="trail" aria-labelledby="trail-label">', f'<p class="eyebrow" id="trail-label">{e(words["trail"])}</p>',
                "<ol>", *[stone(s) for s in sections], "</ol></nav>", '<section class="guide">', f"<h2>{e(words['guide'])}</h2>",
                '<ul class="legend">', *[f"<li>{e(label)}: {e(meaning)}</li>" for label, meaning in labels.values()], "</ul>"]
        for section in sections:
            status = section["status"]
            out += [f'<section id="section-{e(section["id"])}" class="part {cls(status)}'
                    f'{" is-next" if section["id"] == m["next"] else ""}">',
                    f"<h3>{ICONS[status]}"
                    f"{e(words['headed'].format(id=section['id'], title=section['title'], label=labels[status][0]))}</h3>"]
            if status in ("done", "partly done") and words["proof"]:
                out.append(f"<p>{e(words['proof'])} {e(section.get('proof') or words['no_proof'])}</p>")
            if status == "partly done":  # what ran, then what's left
                out += listed([s for s in section["steps"] if s["status"] == "done"])
                out.append(f"<p>{e(words['still_to_do'])}</p>")
                out += listed([s for s in section["steps"] if s["status"] != "done"])
            else:
                out += listed(section["steps"])
            out.append("</section>")
        out.append("</section>")
    tracker = m.get("tracker") or []
    if tracker:  # the four setup steps, which are only the start of the guide
        finished = sum(bool(t["done"]) for t in tracker)
        out += ['<section class="setup" id="setup">', f"<h2>{e(words['setup'])}</h2>",
                f'<p class="count">{e(words["setup_count"].format(done=finished, total=len(tracker)))}</p>',
                f'<p class="note">{e(words["setup_note"])}</p>', '<ol class="track">']
        for t in tracker:
            out.append(f'<li class="{"done" if t["done"] else "todo"}"><span class="node" aria-hidden="true">'
                       f'{CHECK if t["done"] else e(t["id"])}</span><span><span class="what">{e(t["what"])}</span>'
                       + (f'<span class="tag">{e(labels["done"][0])}</span>' if t["done"] else "")
                       + (f'<span class="proof">{e(words["proof"])} {e(t["proof"])}</span>' if t["done"] and t.get("proof") else "")
                       + "</span></li>")
        out.append("</ol></section>")
    if m.get("waiting"):  # shown only while something waits on the owner
        out += ['<section class="waiting">', f"<h2>{e(words['waiting'])}</h2>", "<ul>",
                *[f"<li>{e(item)}</li>" for item in m["waiting"]], "</ul></section>"]
    if words["changes"]:  # a product with no change log leaves the section out
        out += ['<section class="changes">', f"<h2>{e(words['changes'])}</h2>"]

    def table(log, label):  # one site's change log, or its empty state
        if not log:
            return [f"<p>{e(words['no_changes'])}</p>"]
        rows = [f'<div class="scroll" tabindex="0" role="region" aria-label="{e(label)}">',
                "<table><tr>" + "".join(f"<th>{e(column)}</th>" for column in words["columns"]) + "</tr>"]
        for c in log:
            cells = (c.get("at"), c.get("what"), c.get("tool") or c.get("product"), c.get("owner_yes"))
            rows.append("<tr>" + "".join(f"<td>{e(cell or '')}</td>" for cell in cells) + "</tr>")
        return rows + ["</table></div>"]

    if words["changes"] and m.get("site_logs"):  # one section for each site that setup recorded
        for name, log in m["site_logs"]:
            out += [f"<h3>{e(name)}</h3>", *table(log, name)]
    elif words["changes"]:
        out += table(m["changes"], words["changes"])
    if words["changes"]:
        out.append("</section>")
    if end and not unread and not send_off:  # the help is on the page all through the set-up, and in the send-off once it ends
        out += help_html(end)
    out += ['<footer class="about">', f"<h2>{e(words['about'])}</h2>", f"<p>{e(words['about_text'])}</p>", "</footer>",
            "</main>", "</body></html>"]
    return "\n".join(out) + "\n"


# The page's added parts, in the page's own colour variables, so they follow its dark scheme and a product's colour too. A page carries
# these rules only when it uses the parts they style, so a page that never did stays as it was.
STEPS_CSS = (
    ".part li.waiting::before{border:3px solid var(--frame);color:var(--ink)}\n"
    ".part li.is-current{padding:.4rem .6rem;border:2px solid var(--frame);border-radius:var(--r);background:var(--paper-2)}\n"
    ".here{display:inline-block;margin-left:.4rem;padding:0 .55rem;border-radius:999px;background:var(--frame);color:var(--on-frame);"
    "font:700 .75rem/1.6 var(--sans);letter-spacing:.04em;white-space:nowrap}\n"
    ".ask{display:block;margin-top:.35rem;padding:.5rem .75rem;border:2px solid var(--frame);border-left-width:8px;border-radius:var(--r);"
    "background:var(--paper);font-weight:600}\n")
SEND_OFF_CSS = (
    ".sendoff{margin:2rem 0 0}\n"
    ".sendoff section,.helpblock{margin:0 0 1.5rem}\n"
    ".sendoff ul,.helpblock ul{display:grid;gap:.5rem;margin:0;padding:0;list-style:none}\n"
    ".sendoff li,.helpblock li{padding:.7rem 1rem;border:1px solid var(--line);border-left:6px solid var(--frame);border-radius:var(--r);"
    "background:var(--paper)}\n"
    ".say{margin:1rem 0 0;padding:.8rem 1rem;border:2px solid var(--frame);border-radius:var(--r);background:var(--paper-2);"
    "font:700 var(--t-base)/1.4 var(--serif)}\n"
    ".offer{margin:1.25rem 0 0;padding:1rem 1.1rem;border:2px solid var(--frame);border-radius:var(--r);background:var(--paper-2)}\n"
    ".offer h3{margin:0 0 .5rem;font:700 1.1875rem/1.3 var(--serif)}\n"
    ".offer p{margin:0 0 .6rem;font-size:var(--t-sm)}\n"
    ".offer .price{font:700 var(--t-base)/1.4 var(--serif)}\n"
    ".button{display:inline-block;padding:.6rem 1.25rem;border:2px solid var(--frame);border-radius:var(--r);background:var(--frame);"
    "color:var(--on-frame);font:700 var(--t-base)/1.2 var(--sans);text-decoration:none}\n"
    ".button:hover{background:var(--ink);border-color:var(--ink);color:var(--paper)}\n")


def extra_css(m: dict, words: dict) -> str:
    """The rules for what a page uses beyond EOM's own: marks on its steps, and its send-off. Nothing for a page that uses neither."""
    steps = [step for section in m.get("sections") or [] for step in section.get("steps") or []]
    marked = any(step.get("date") or step.get("question") or step.get("current") for step in steps)
    return (STEPS_CSS if marked else "") + (SEND_OFF_CSS if words.get("end") else "")


def offer_html(offer) -> list[str]:
    """A product's offer in its send-off: a title, its lines, its price and one button. The link is a constant in the product's own code, so
    nothing in the buyer's journey can change it, and it must be https. It opens in a new tab with no opener and no referrer. It is the one
    link the page has."""
    e = lambda value: html.escape(str(value), quote=True)
    if not isinstance(offer, dict) or not str(offer.get("url") or "").startswith("https://"):
        return []
    return ['<div class="offer">', f'<h3>{e(offer["title"])}</h3>', *[f"<p>{e(line)}</p>" for line in offer.get("lines", [])],
            f'<p class="price">{e(offer["price"])}</p>',
            f'<p><a class="button" href="{e(offer["url"])}" target="_blank" rel="noopener noreferrer">{e(offer["button"])}</a></p>', "</div>"]


def help_html(end: dict) -> list[str]:
    """The help block of a product's send-off: where to get help, and the one sentence to say to any AI. It is on the page all through the
    set-up, so the sentence works at any step."""
    e = lambda value: html.escape(str(value), quote=True)
    if not end.get("help_title"):
        return []
    out = ['<section class="helpblock" id="help">', f'<h2>{e(end["help_title"])}</h2>', "<ul>",
           *[f"<li>{e(line)}</li>" for line in end.get("help", [])], "</ul>"]
    if end.get("say"):
        out.append(f'<p class="say">{e(end.get("say_lead", ""))} <q>{e(end["say"])}</q></p>')
    return out + ["</section>"]


def send_off_html(m: dict, end: dict) -> list[str]:
    """The send-off: what the buyer just gained, what happens next and how to get help. It is written into the page once the walk is
    complete, and not before."""
    e = lambda value: html.escape(str(value), quote=True)
    later = m.get("next_lines") or end.get("next") or []
    return (['<div class="sendoff" id="sendoff">', f'<section id="gained"><h2>{e(end["gained_title"])}</h2><ul>',
             *[f"<li>{e(line)}</li>" for line in end.get("gained", [])], "</ul></section>",
             f'<section id="next-steps"><h2>{e(end["next_title"])}</h2><ul>', *[f"<li>{e(line)}</li>" for line in later], "</ul>", *offer_html(m.get("offer")), "</section>"]
            + help_html(end) + ["</div>"])


def send_off_words_draft(product: str, gained: list, next_lines: list, help_lines: list, say: str) -> dict:
    """The words of a product's send-off, the same for every product (his yes on the third 2026-12-06 sheet covers them): its headline, the
    titles of its three parts, and the lines the product gives for each. The headline is the owner's own wording."""
    # the send-off's words, the same for every product
    return {"headline": f"Congratulations, the CoreForged {product} is now installed and running for your AI!",
            "gained_title": "What you just gained", "gained": list(gained), "next_title": "What happens next...", "next": list(next_lines),
            # his yes on the 2026-12-05 sheet and the second 2026-12-06 sheet covers the help title, as the other products' send-offs say it
            "help_title": "How to get help",
            # the help part's lead
            "help": list(help_lines), "say_lead": "Say this to any AI assistant:", "say": say}


send_off_words_draft.features = ("send_off",)  # and of the send-off's words


def product_owned(plugin: str):
    """Whether a product is the buyer's already: installed on this machine, by the product list the CoreForged menu shows
    (cfmcp_gateway.menu_products), or claimed here with a licence (cfmcp_identity.claimed_plugins). False only when both say no; None when it
    can't be told, and a product's page then makes no offer of it. It is asked here, in the gateway's own code, because a product's code may
    not use the gateway's docking and identity code. It reads those two modules only where a gateway has loaded them: outside one, importing
    cfmcp_gateway docks the KeyRing and signs control files on a first run, so there it can't tell."""
    gateway = sys.modules.get("coreforged_mcp.cfmcp_gateway")
    identity = sys.modules.get("coreforged_mcp.cfmcp_identity")
    if gateway is None or identity is None:
        return None
    try:
        row = next((item for item in gateway.menu_products() if item.get("name") == plugin), None)
        if row is None:
            return None
        if row.get("status") != "not_installed":
            return True
        claimed = identity.claimed_plugins()
        return None if claimed is None else plugin in claimed
    except Exception:
        return None


def write_page(page: str, target) -> str:
    """Write the page whole (a temporary file, then a replace) and give back its path. A page that can't be written leaves
    the last good one as it was."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(page)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return str(target)


def page_line(path) -> str:
    """The line that links the owner's progress page, as an address their computer can open."""
    return f"Progress page: {Path(path).resolve().as_uri()}"


def open_page(path) -> bool:
    """Open the page in the owner's browser, unless cfmcp_window_guard says no window may open: COREFORGED_NO_BROWSER
    (the
    one switch every page honours, with the older CFMCP_NO_BROWSER and EOM's EOM_NO_BROWSER), a test run, or a home
    folder
    that isn't the account's own. Building the page never opens it."""
    import webbrowser
    from coreforged_mcp import cfmcp_window_guard
    if cfmcp_window_guard.why_not("open_page", strict_modules=sys.modules):
        return False
    return bool(webbrowser.open(Path(path).resolve().as_uri()))


def phase_words_draft(product: str) -> dict:
    """The words of a phased product's page (his yes on the third 2026-12-06 sheet covers them). Same keys as EOM's WORDS. It has
    no proof lines and no change log: the page shows the phases and their steps, and none of the buyer's own words."""
    # the words of a phased product's page
    return {
        "title": f"Your {product} progress", "summary": "{done} of {total} phases done. Updated {updated}.",
        "where": "Where you stand", "standing": "{done} of {total} phases done, {skipped} skipped.",
        "next": "What's next",
        "next_text": "Phase {id}: {title}. To go on, tell your AI assistant: Go on with the next step.",
        "guide": "Your set\u2011up, phase by phase", "proof": "", "no_proof": "",
        # his yes on the second 2026-12-06 sheet covers this label, as Financial Foundation's page says it
        "still_to_do": "Still to do:",
        # the rest of the page's words
        "waiting": "Waiting on you", "changes": "", "columns": (), "no_changes": "",
        "about": "About this page",
        "about_text": "This page is a file on your computer. Your AI assistant updates it as you go. It doesn't send any data, but is "
                      "stored locally. Your answers to each step are not shown, but progress is tracked.",
        "unreadable": f"{product} couldn't read your progress, so it can't say how many phases are done.",
        "score": "Phases: {done} of {total}", "headed": "Phase {id}: {title} — {label}",
        "welcome": "Welcome", "start": "Your set\u2011up starts here.",
        "start_text": f"Thank you for choosing {product}. Your first phase is ready when you are.",
        "cheer": "Another phase is done.", "cheer_first": "Your first phase is done.", "cheer_half": "Halfway there.",
        "cheer_all": "Every phase is done.", "latest": "Most recent: Phase {id}, {title}.",
        "thanks": "Thank you for taking the time to do this properly.", "trail": "Your trail through the set\u2011up",
        "stone": "Phase {id}, {label}", "setup": "", "setup_count": "", "setup_note": ""}


# what each status means on a phased product's page, which shows no proof lines (his yes on the third 2026-12-06 sheet covers it).
PHASE_LABELS_DRAFT = {"done": ("Done", "Finished."), "partly done": ("Partly done", "Some of it ran. What's left is listed."),
                      "skipped": ("Skipped", "Left out for the path you chose. You can come back to it."),
                      "next": ("Next", "The phase to do next."), "not started": ("Later", "Not started.")}


def _excluded(namespace: dict, step_id: str, state: dict) -> bool:
    """Whether the buyer's path leaves the step out. A product that can't say leaves nothing out."""
    check = namespace.get("_step_excluded")
    try:
        return bool(check(step_id, state)) if callable(check) else False
    except Exception:
        return False


def _step_note(namespace: dict, step_id: str, state: dict, mark: str, status: dict) -> dict:
    """What a product adds to one step on its page: the day it was done (date), the question it waits on the owner for (question, with
    waiting) and whether the walk stands there (current). A product that gives no notes adds nothing, and so does one whose notes fail."""
    notes = namespace.get("_step_notes")
    try:
        found = notes(step_id, state, mark, status) if callable(notes) else {}
    except Exception:
        return {}
    return found if isinstance(found, dict) else {}


def phase_sections(namespace: dict, state: dict, status: dict) -> list[dict]:
    """The sections of a phased product: one for each of its phases, numbered in order, each with its steps. What is done,
    in progress and next comes from the status the journey is about to give, so the page and the status can't disagree."""
    done, partly = set(status.get("done_list") or []), set(status.get("in_progress_list") or [])
    labels = namespace.get("STEP_LABELS") or {}
    sections = []
    for number, phase in enumerate(namespace["PHASES"], 1):
        steps, marks = [], []
        for place, step_id in enumerate(phase["steps"], 1):  # numbered by place in the phase; the title carries the step's own id
            mark = ("skipped" if _excluded(namespace, step_id, state) else "done" if step_id in done else
                    "partly done" if step_id in partly else "not started")
            note = _step_note(namespace, step_id, state, mark, status)
            marks.append(mark)  # the section's own mark is made from these: a step that waits on the owner still counts as the step it is
            if note.get("waiting") and mark not in ("done", "skipped"):  # the walk waits on the owner at this step
                mark = "waiting"
            steps.append({"id": str(place), "step": step_id, "title": f"{labels.get(step_id, step_id)} (step {step_id})",
                          "status": mark, "proof": None, **{key: note[key] for key in ("date", "question", "current") if note.get(key)}})
        live = [kind for kind in marks if kind != "skipped"]
        mark = ("skipped" if not live else "done" if all(s == "done" for s in live) else
                "partly done" if any(s in ("done", "partly done") for s in live) else "not started")
        sections.append({"id": str(number), "title": str(phase["title"]), "status": mark, "proof": None, "at": None,
                         "steps": steps})
    return sections


def phase_model(namespace: dict, state: dict, status: dict, plugin: str | None = None) -> dict:
    """What a phased product's page shows. The next section holds the status's current step; with none, it is the first
    one neither done nor skipped."""
    sections = phase_sections(namespace, state, status)
    current = status.get("current_step")
    complete = bool(status.get("started")) and current is None  # no step is left to do: every one is done or off the path
    upcoming = next((s for s in sections if any(t["step"] == current for t in s["steps"])), None) if current else None
    if upcoming is None and current is None and status.get("started"):
        pass  # every step is done: nothing is next
    elif upcoming is None:
        upcoming = next((s for s in sections if s["status"] not in ("done", "skipped")), None)
    if upcoming and upcoming["status"] == "not started":
        upcoming["status"] = "next"
    waiting = []
    if status.get("waiting_line"):  # the product's own line, and the step it is about
        label = (namespace.get("STEP_LABELS") or {}).get(current)
        waiting = [f"Step {current}: {label}" if label else str(status["waiting_line"])]
        if label:
            waiting.append(str(status["waiting_line"]))
    return {"sections": sections, "next": upcoming["id"] if upcoming else None, "tracker": [], "changes": [], "site": "",
            "updated": date.today().isoformat(), "waiting": waiting, "site_logs": [], "unreadable": False,
            "identity": identity_of(plugin) if plugin else None, "complete": complete}


def build_phase_page(namespace: dict, state: dict, status: dict, words: dict, plugin: str | None = None, *,
                     labels: dict = PHASE_LABELS_DRAFT, open_first: bool = True, extra: dict | None = None) -> str:
    """Write a phased product's page beside its journey file, and give back its path. By default the first time it makes the page it
    opens it in the owner's browser (open_page says when it won't); a product that leaves the opening to the owner and their AI passes
    open_first=False. `extra` is what the product adds to the page's model: its send-off's lines, a fuller time."""
    target = Path(namespace["JOURNEY_PATH"]).parent / PAGE_NAME
    first = not target.exists()
    write_page(render({**phase_model(namespace, state, status, plugin), **(extra or {})}, words, labels), target)
    if first and open_first:
        try:
            open_page(target)
        except Exception:
            pass  # the page is made either way
    return str(target)


build_phase_page.features = ("labels", "open_first", "extra")  # what a product's page can ask of the builder: a kit asks this, and never reads the signature


def with_page(namespace: dict, state: dict, status: dict) -> dict:
    """The journey's status, with the path of the product's progress page in it, made from the same state the status was.
    `namespace` holds the names the journey hands over (__file__, JOURNEY_PATH, PHASES, STEP_LABELS and _step_excluded); the
    page's content is the progress_page.py beside it. A page that
    can't be built gives no path, and never changes the status."""
    problem = None
    try:
        spec = importlib.util.spec_from_file_location("_cf_kit_progress_page", Path(namespace["__file__"]).with_name("progress_page.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        path = module.build(namespace, state, status)
    except Exception as error:
        path, problem = None, type(error).__name__
    reply = {**status, "progress_page": path}
    lines = namespace.get("_page_lines")  # a product that says how to open its page, and what happened when it couldn't be written
    if callable(lines):
        try:
            reply.update(lines(path, problem, status))
        except Exception:
            pass
    return reply


# --- the product's identity: its colour and mark, through the page and in its header ---
# DRAFT. The identity itself (name, shades, mark) is the gateway's
# cfmcp_product_identity; a page without that module, or for a name it doesn't know, keeps the neutral look.
IDENTITY_LINE_DRAFT = "{name}"  # the product's name, written out beside its mark: the name and the mark are the cues, not the colour
# The product's colour runs through the page's frame, title bar, header band and accents (the medal, the done stones on the trail
# and the section rails) in place of the shared gold, in the light scheme and the dark one. These rules point the page's own colour
# variables at the product's shade (--product, which the identity module gives for each scheme) and at the colour for letters on
# it (--on-product); every rule of the page that used the frame or the gold then follows. The page's paper, ink and ground stay.
IDENTITY_VARS_DRAFT = ("--frame:var(--product);--on-frame:var(--on-product);--gold:var(--product);--done-ink:var(--on-product);"
                       "--bar:var(--product);--on-bar:var(--on-product);--focus:var(--product);")
IDENTITY_CSS_DRAFT = (".score{flex-wrap:wrap;row-gap:.25rem;border-bottom:0}\n"
                      ".score .who{display:inline-flex;align-items:center;gap:.6rem;white-space:normal}\n"
                      ".score .product-mark{background:var(--on-product);color:var(--product)}\n"
                      ".medal .md{stroke:var(--paper)}\n"
                      ".medal .mr{stroke:var(--on-product)}\n"
                      ".medal.soon .md{stroke:var(--product)}\n")


def _glow(shade) -> str | None:
    """rgba() of a #rrggbb shade, for the glow round the next stone and the medal, or None for anything else."""
    if isinstance(shade, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", shade):
        return "rgba({},{},{},.45)".format(*(int(shade[i:i + 2], 16) for i in (1, 3, 5)))
    return None


def identity_of(plugin) -> dict | None:
    """The product's identity for the page's model: its plugin name, name and mark, the stylesheet that gives the page this product's
    shades for a light and a dark scheme, and the glow of each shade. None when the identity module isn't there (a gateway without
    it, or a page loaded with no gateway on the path), or doesn't know the plugin: the page then has no colour and no mark."""
    try:
        from coreforged_mcp import cfmcp_product_identity as module
        found = module.identity_for(plugin)
        if found is None:
            return None
        card = {"plugin": found.plugin, "name": found.name, "mark": found.mark, "css": module.css_for(plugin)}
        glows = {"glow_light": _glow(getattr(found, "light", None)), "glow_dark": _glow(getattr(found, "dark", None))}
    except Exception:
        return None
    if not all(isinstance(value, str) and value for value in card.values()) or "<" in card["css"]:
        return None
    return {**card, **glows}


def identity_css(m: dict) -> str:
    """The product's own rules for the page's one stylesheet: its shades and badge from the identity module, then the rules that
    carry its colour through the page. Nothing for a product with no identity, and no other product's name."""
    card = m.get("identity")
    if not card:
        return ""
    light = f"--glow:{card['glow_light']};" if card.get("glow_light") else ""
    dark = f"--glow:{card['glow_dark']};" if card.get("glow_dark") else ""
    return (f"{card['css']}body[data-product]{{{IDENTITY_VARS_DRAFT}{light}}}\n"
            f"@media (prefers-color-scheme:dark){{body[data-product]{{--on-badge:var(--ink);{dark}}}}}\n{IDENTITY_CSS_DRAFT}")


def body_tag(m: dict) -> str:
    """The body, carrying the product's name for the stylesheet (data-product gives every element --product)."""
    card = m.get("identity")
    return f'<body data-product="{html.escape(card["plugin"], quote=True)}">' if card else "<body>"


def identity_chip(m: dict) -> str:
    """The header's mark and the product's name, escaped, with no colour word; nothing for a product with no identity."""
    card = m.get("identity")
    if not card:
        return ""
    e = lambda value: html.escape(str(value), quote=True)
    return (f'<span class="who"><span class="product-mark" data-product="{e(card["plugin"])}" aria-hidden="true">{e(card["mark"])}</span>'
            f'{e(IDENTITY_LINE_DRAFT.format(name=card["name"]))}</span>')
